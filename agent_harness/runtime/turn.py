import asyncio
import hashlib
import json
import re
import time
from contextlib import closing
from uuid import uuid4
from .compaction import WorkingContext, available_output_tokens, estimated_prompt_tokens, limit_error
from .change_receipts import observed_file_writes, unconfirmed_file_claim, workspace_export_targets
from .context import parse_json_reply, repair_incomplete, skill_catalog, skill_input_evidence, skill_prompt_inputs, system_prompt
from .model import ModelClient
from .read_recovery import ReadRecovery, browser_read_reply
from .task_outcome import INSTRUCTIONS as OUTCOME_INSTRUCTIONS, PROPERTIES as OUTCOME_PROPERTIES
from .task_outcome import TOOL as OUTCOME_TOOL, TaskOutcome, unverified_inability
from .task_recovery import (ASK_USER, TaskRecovery, answer_chain, continuation_content, direct_question, missing_input_question,
                            question_from_calls, replaces_task, requested_input, short_replies, task_context)
from ..agent_tools import AgentCreationTurn
from ..browser_controls import BROWSER_TOOL_IDS, BROWSER_TOOL_NAMES
from ..errors import HarnessError
from ..operational_browser import _validate_url
from ..product_feedback import TOOL as FEEDBACK_TOOL, load_draft
from ..request_audits import observed_audit, report_url
from ..skill_import_routes import run_worker


class RunSteered(Exception):
    """The user queued a correction before this action could start."""


def writer_outcome(writer, store, run_id):
    parts = [writer.reply()]
    targets = workspace_export_targets(writer.wording)
    if targets:
        written = observed_file_writes(store, run_id)
        for path in sorted(targets):
            status = "saved" if path in written else "not saved"
            parts.append(f"Workspace file {status}: `{path}`")
    return "\n\n".join(parts)


async def deliver_writer_outcome(writer, messages, store, run_id, session_id, emit):
    content = writer_outcome(writer, store, run_id)
    urls = [record["download_url"] for record in writer.saved.values()]
    receipt = {"role": "assistant", "content": content, "_request_downloads": urls}
    if messages[-1] == receipt:
        return
    messages[:] = repair_incomplete(messages)
    messages.append(receipt)
    store.save_messages(session_id, messages)
    await emit("assistant", {"content": content, "request_downloads": urls})


async def run_turn(run_id, session_id, messages, config, tools, skills, execution,
                   store, emit, approve, model_factory=ModelClient, execution_allowed=None, *, profile=None,
                   claim_step=None, prompt_root=None, requested_skill=None, selected_skills=(), authoring_request=None,
                   goal_context=None, seen_calls=None, check_current=None, history_start=0, issue_reference=None,
                   task_failures=None):
    check_current = check_current or (lambda **_: None)
    seen = set() if seen_calls is None else seen_calls
    if config.tool_mode == "native" and not config.supports_native_tools():
        config = config.model_copy(update={"tool_mode": "disabled"})
    # A factory may keep state across tool steps. Give it a private configuration for per-request limits.
    request_config = config.model_copy(update={"auto_output": False, "max_tokens": config.output_ceiling()})
    client = model_factory(request_config)
    http_dispatch = isinstance(client, ModelClient) and config.provider != "fake"
    schemas = [] if config.tool_mode == "disabled" else tools.schemas()
    tool_names = [schema["function"]["name"] for schema in schemas]
    profile = profile or getattr(tools, "profile", None)
    limit = min(execution.max_steps, (profile or {}).get("max_turns") or execution.max_steps)
    skills = getattr(tools, "skills", skills)
    preloaded, explicit = skill_prompt_inputs(skills, requested_skill, selected_skills)
    def tool_instruction(names):
        return system_prompt(skills, config.tool_mode, profile, tool_names=names,
                             hub_status=tools.hub_status, prompt_root=prompt_root, requested_skill=requested_skill,
                             selected_skills=selected_skills)

    def read_routes():
        names = {BROWSER_TOOL_IDS.get(name, name) for name in tool_names}
        if any(schema["function"]["name"] == "web_search" and
               "alternate" in schema["function"]["parameters"].get("properties", {}) for schema in schemas):
            names.add("web_search_alternate")
        return names

    def browser_location(expected=""):
        browser = current_browser() if current_browser else getattr(tools, "operational_browser", None)
        actual = getattr(browser, "target_url", getattr(browser, "url", ""))
        if expected and getattr(browser, "entry_url", "") == expected and actual == getattr(browser, "entry_landing_url", ""):
            return expected
        return actual or ""

    context = WorkingContext(store, session_id, messages[history_start:], config, execution, client, prompt_root)
    writer = getattr(tools, "writer", None)
    file_correction = ""
    user_message = next((message for message in reversed(messages) if message["role"] == "user"), {})
    user_prompt = user_message.get("content", "")
    task_user, updates = task_context(messages)
    answering = task_user.get("_input_answer") if not replaces_task(task_user.get("content", "")) else None
    objective = (answering["objective"] if answering else task_user.get("content", user_prompt)).split("\n\n[Workspace context]\n", 1)[0]
    chain = answer_chain(messages, task_user) if answering else []
    previous_runs = [item["_input_answer"]["run_id"] for item in chain]
    file_updates = [objective]
    for item in chain:
        file_updates.extend(item["_input_answer"].get("updates", []))
        file_updates.append(item["content"])
    file_updates.extend(updates)

    def unverified_saves(text):
        return unconfirmed_file_claim(user_prompt, text, store, run_id, updates=file_updates, previous_runs=previous_runs)

    supplement_to = user_message.get("_supplement_to")
    if authoring_request == "skill" and requested_skill:
        skill_id = requested_skill["id"]
        spelling = "|".join(re.escape(value) for value in (skill_id, json.dumps(skill_id, ensure_ascii=False)))
        user_prompt = re.sub(r"^/(?:skill[ \t]+)?(?:" + spelling + r")(?=\s|$)\s*", "",
                             user_prompt.lstrip(), count=1, flags=re.I)
    refresh_browser = getattr(tools, "refresh_operational_browser", None)
    current_browser = getattr(tools, "current_operational_browser", None)
    app_urls = getattr(tools, "entries", {}).get("computer_open", {}).get("browser_app_urls", {})
    recovery = ReadRecovery.for_request(user_prompt, read_routes(), browser_location(),
                                        issue_reference=issue_reference, app_urls=app_urls)
    teaching = authoring_request == "teaching"
    creating = authoring_request == "authoring" or (requested_skill and requested_skill["id"] == "create-agent")
    creation = (AgentCreationTurn() if (creating and "create_agent" in tool_names)
                or (teaching and "save_agent" in tool_names) else None)
    # Specialized workflows have their own verifiers and completion receipts.
    ordinary = not (writer or authoring_request not in (None, "skill") or goal_context or getattr(tools, "browser_test", None)
                    or getattr(tools, "audit_handoff", None) or FEEDBACK_TOOL in tool_names)
    allow_ask = ordinary and config.tool_mode != "disabled"
    outcome = TaskOutcome(task_user.get("_task_outcome") or (answering or {}).get("task_outcome"), updates)

    def report_outcome(**values):
        problem = ""
        if failures.uncertain or failures.requires_named_source():
            problem = failures.problem
        if recovery and not recovery.confirmed:
            problem = recovery.failure(config.tool_mode)
        return outcome.report(completion_problem=problem, **values)

    if allow_ask:
        tools.add_runtime_tool(OUTCOME_TOOL, "Share the user's expected result, observed evidence or an outstanding "
                               "blocker with the harness. This does not grant any operational permission.",
                               OUTCOME_PROPERTIES, ["status"], report_outcome)
        schemas = [*tools.schemas(), ASK_USER]
        tool_names = [schema["function"]["name"] for schema in schemas]
    base_instruction = tool_instruction(tool_names)
    if ordinary and not replaces_task(user_prompt):
        resumed = None
        if answering:
            anchor = max(i for i, message in enumerate(messages) if message is task_user)
            resumed = ReadRecovery.resume_after_input(messages[:anchor + 1], read_routes(), browser_location())
        if updates or supplement_to:
            recovery = resumed or ReadRecovery.for_request(objective, read_routes(), browser_location(),
                                                           issue_reference=issue_reference, app_urls=app_urls)
            for update in updates:
                changed = recovery and recovery.corrected_target(update, read_routes(), browser_location())
                if changed:
                    recovery = changed
                else:
                    requested = ReadRecovery.for_request(update, read_routes(), browser_location(),
                                                         issue_reference=issue_reference, app_urls=app_urls)
                    if requested and (recovery is None or requested.reference or requested.app):
                        recovery = requested
        elif resumed and (recovery is None or not recovery.reference or recovery.reference == resumed.reference):
            recovery = resumed
        if resumed and recovery and recovery.reference != messages[anchor - 1].get("_pending_read", {}).get(
                "expected_url", recovery.reference):
            outcome.receipts.clear()
    failures = task_failures or TaskRecovery()
    failures.wording = "\n".join([objective, *updates])
    if ordinary and answering and not updates:
        failures.resume_source(answering.get("source"), task_user["content"])
    if ordinary and updates and (source := failures.pending_source()):
        failures.resume_source(source, updates[-1])
    choice_question, choice_details = "", {}
    if writer and writer.clarification:
        check_current(final=True)
        messages.append(writer.clarification)
        store.save_messages(session_id, messages)
        await emit("assistant", {"content": writer.clarification["content"]})
        return

    async def prepare(offered, **retry):
        request_config.max_tokens = context.output_limit
        goal = goal_context() if callable(goal_context) else goal_context
        instruction = base_instruction + ("\n\n" + goal if goal else "")
        if ordinary:
            instruction += ("\n\nResolve uncertainties using the conversation and relevant authorized tools. "
                            "Try a distinct viable route after a failure. If a missing fact or choice changes the "
                            "outcome and only the user can supply it, ask one specific question and wait before "
                            "taking any action that depends on that answer. "
                            "Use the user's answer or correction to continue. Use normal action approvals for operations.")
            if allow_ask:
                instruction += " Call ask_user alone for required input. Supply options when the choices are known."
                instruction += "\n\n" + OUTCOME_INSTRUCTIONS
                if guidance := outcome.guidance(failures.wording):
                    instruction += "\n\n" + guidance
            if config.tool_mode == "json":
                instruction += (' When useful, return {"action":"final","content":"your answer",'
                                '"suggestions":["a related question the user could ask"]}. '
                                'Use up to four short, relevant prompts.')
        if config.tool_mode == "json" and offered:
            instruction += "\nTools:\n" + json.dumps(offered)
        if file_correction:
            instruction += "\n\n" + file_correction
        if ordinary and failures.problem:
            instruction += "\n\n" + failures.guidance()
        if recovery:
            instruction += "\n\n" + recovery.guidance()
            if recovery.correction and not recovery.confirmed:
                instruction += "\n\n" + recovery.correction
        if writer and writer.correction:
            instruction += "\n\n" + writer.correction
        if creation and creation.correction and not creation.attempted:
            instruction += "\n\n" + creation.correction
        wire_input = messages[history_start:]
        if ordinary and answering:
            # The user's clarification and original goal must survive compaction on a resumed run.
            user_index = max(i for i, message in enumerate(wire_input) if message is task_user)
            content = continuation_content(messages, task_user, execution.max_context_chars)
            wire_input[user_index] = {**task_user, "content": content}
        if writer and writer.form_context:
            user_index = max(i for i, message in enumerate(wire_input) if message["role"] == "user")
            user = wire_input[user_index]
            wire_input[user_index] = {**user, "content": user["content"] + writer.form_context}
        return await context.prepare(wire_input, instruction, offered, emit, **retry)

    async def pause_for_input(question, content, *, deferred=(), team_question=None, browser_read=None):
        check_current(final=True)
        pending = {"run_id": run_id, "objective": objective, "question": question}
        if updates:
            pending["updates"] = updates
        if checkpoint := outcome.checkpoint():
            pending["task_outcome"] = checkpoint
        if team_question:
            pending["team_question"] = team_question
            pending["options"] = team_question["options"]
        if browser_read:
            pending["browser_read"] = browser_read
        if choice_question == question:
            pending.update(choice_details)
        if content != question and unverified_saves(content):
            content = question
        if failures.problem:
            if failures.problem not in content:
                content = failures.problem + "\n\n" + content
            if failures.source_check:
                content = failures.source_check + "\n\n" + content
            if source := failures.pending_source():
                pending["source"] = source
                if question == failures.source_question() and 0 < len(failures.candidates) <= 4:
                    pending.setdefault("options", short_replies(failures.candidates))
        if answering:
            pending["parent_run_id"] = answering["run_id"]
        if profile and profile.get("id"):
            pending["role_id"] = profile["id"]
        if explicit:
            pending["skill_ids"] = [item["id"] for item in explicit]
        message = {"role": "assistant", "content": content, "_pending_input": pending}
        if recovery and not recovery.confirmed:
            message["_pending_read"] = recovery.pending_request()
        messages.append(message)
        store.save_messages(session_id, messages)
        if recovery:
            await emit("read_evidence", {"request_kind": recovery.kind, "confirmed": recovery.confirmed,
                                         "observed": recovery.observed})
        await emit("assistant", {"content": content, "pending_input": pending})
        await emit("input_requested", {**pending, "deferred_tools": list(deferred)})
        if failures.problem or (recovery and not recovery.confirmed):
            await emit("task_recovery_blocked", {"status": "needs_input", "message": content})
        raise HarnessError("task_input_required", content, "task_recovery")

    def requested_browser_url():
        return recovery.expected_url if recovery and recovery.kind.startswith("browser") else ""

    async def pause_browser_read(action, *, url="", browser=None, previous_tab=False, deferred=()):
        url = url or browser.entry_url
        if action == "sign_in":
            state = browser.status()
            reason = state.get("reason")
            if reason:
                await browser.watch_sign_in()
            if state.get("work_edge"):
                lead = "Finish any sign-in and open the requested page in your work Edge window"
            else:
                lead = "Finish the required step in the open Edge tab"
            question = f"{lead}, then reply 'proceed' or select Return to Agent. I’ll continue the original task here."
        else:
            prefix = "The previous Edge window is no longer available. " if previous_tab else ""
            question = f"{prefix}Open the requested page in Edge?"
        await pause_for_input(question, question, deferred=deferred,
                              browser_read={"action": action, "url": url})

    def browser_proposal(question, url=""):
        if "computer_open" not in read_routes():
            return ""
        if not url and re.search(r"\bbrowser use\b|\b(?:use|open.*in) (?:the )?(?:managed )?edge\b", question, re.I):
            url = requested_browser_url() if ("?" in question or "？" in question) else ""
        if not url:
            return ""
        try:
            _validate_url(url)
            if recovery:
                recovery.validate_target("computer_open", {"url": url}, browser_location(), app_urls)
        except HarnessError:
            return ""
        return url

    consented_url = ""
    browser_continuation = False
    if ordinary and "computer_open" in read_routes():
        url = requested_browser_url()
        browser = current_browser() if current_browser else None
        action = (answering or {}).get("browser_read") or {}
        action_url = action.get("url", "")
        accepted = bool(action_url and (not url or recovery.matches_browser(action_url))
                        and browser_read_reply(task_user.get("content", "")))
        same_task = browser and ((url and recovery.matches_browser(browser.entry_url)) or
                                 (accepted and browser.entry_url == action_url))
        if accepted and action["action"] == "sign_in":
            if not same_task:
                await pause_browser_read("open", url=action_url, previous_tab=True)
            if browser.status()["state"] == "manual":
                try:
                    await browser.resume()
                except HarnessError:
                    state = browser.status()
                    if state["state"] == "closed":
                        await pause_browser_read("open", url=action_url, previous_tab=True)
                    if state["state"] != "manual" or not state.get("reason"):
                        raise
                    await pause_browser_read("sign_in", browser=browser)
            browser_continuation = True
        elif accepted and action["action"] == "open":
            consented_url = action_url
            browser_continuation = True
        if same_task and browser.status()["state"] == "manual":
            await pause_browser_read("sign_in", browser=browser)

    async def usage(view, budget):
        await emit("context_usage", {"model": config.model, "model_context_window": context.context_window,
                   "characters": view.characters, "character_limit": execution.max_context_chars,
                   "output_parameter": config.output_parameter() if config.provider != "fake" else None,
                   "estimated_prompt_tokens": estimated_prompt_tokens(view.characters), "reserved_output_tokens": budget})

    def budget_for(view):
        return available_output_tokens(view.characters, context.context_window, context.output_limit)

    async def retry_view(exc, view, budget, offered):
        if exc.code == "output_limit_rejected":
            limit = exc.details.get("enforced_output_limit")
            if type(limit) is not int or not 0 < limit < budget:
                raise exc
            context.output_limit = limit
            adjusted, scope = limit, "turn"
        else:
            window = exc.details.get("model_context_window")
            if window:
                context.context_window = min(window, context.context_window or window)
            remaining = exc.details.get("remaining_output_tokens")
            adjusted = budget_for(view)
            if remaining is not None:
                adjusted = min(remaining, adjusted)
            if not 0 < adjusted < budget:
                view = await prepare(offered, rejection=exc, rejected_chars=view.characters)
                adjusted = min(budget, budget_for(view))
            scope = "request"
        if adjusted < 1:
            raise limit_error() from exc
        if adjusted != budget:
            await emit("output_budget_adjusted", {"scope": scope, "reason": exc.code, "previous_output_tokens": budget,
                                                 "output_tokens": adjusted})
        return view, adjusted

    async def next_model_reply(step, offered):
        view = await prepare(offered)
        budget = budget_for(view)
        if step == 0:
            catalog = skill_catalog(skills, tool_names)
            if catalog:
                await emit("skill_catalog", {"count": len(catalog),
                    "ids": [item["id"] for item in catalog] if len(json.dumps(catalog)) <= 12000 else []})
            await emit("context_prepared", {
                "system_prompt_sha256": hashlib.sha256(view.wire[0]["content"].encode("utf-8")).hexdigest(),
                "role_id": (profile or {}).get("id"), "tool_mode": config.tool_mode,
                "tool_names": tool_names, "tool_count": len(tool_names), "history_message_count": len(view.wire) - 1,
                "preloaded_skill_ids": [item["id"] for item in getattr(skills, "preloaded", ())],
                "requested_skill_id": requested_skill["id"] if requested_skill else None,
            })
        await usage(view, budget)
        await emit("step", {"number":step+1, "limit":limit})
        started = time.monotonic()
        outcome = "failed"
        await emit("model_wait_started", {"step":step+1, "started_at":time.time()})
        try:
            for context_attempt in range(2):
                try:
                    request_config.max_tokens = budget

                    async def record_dispatch(provider_attempt=None):
                        check_current()
                        skill_inputs = skill_input_evidence(view.history, preloaded, explicit)
                        if skill_inputs:
                            await emit("skill_model_input", {"step": step + 1, "attempt": context_attempt + 1,
                                "provider_attempt": provider_attempt, "skills": skill_inputs})
                        for message in view.history:
                            message_id = message.get("_steering_id")
                            if message_id and store.apply_run_message(run_id, message_id):
                                await emit("run_message_applied", {"message_id": message_id, "content": message["content"],
                                                                   "delivery": "supplement" if "_supplement_to" in message else "steer",
                                                                   "step": step + 1})

                    async def model_event(kind, data):
                        if http_dispatch and kind == "model_request":
                            await record_dispatch(data["attempt"])
                        await emit(kind, data)

                    check_current()
                    if not http_dispatch:
                        await record_dispatch()
                    reply = await client.complete(view.wire, offered, model_event, tools=bool(offered))
                    break
                except HarnessError as exc:
                    if exc.code not in {"model_context_overflow", "output_limit_rejected"}:
                        raise
                    if context_attempt:
                        if exc.code == "model_context_overflow":
                            raise limit_error() from exc
                        raise
                    view, budget = await retry_view(exc, view, budget, offered)
                    await usage(view, budget)
            outcome = "received"
        except HarnessError:
            if writer and (writer.saved or writer.failed):
                await deliver_writer_outcome(writer, messages, store, run_id, session_id, emit)
            raise
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            elapsed_ms = max(0, round((time.monotonic()-started)*1000))
            await emit("model_wait_finished", {"step":step+1, "elapsed_ms":elapsed_ms, "outcome":outcome})
        return reply, elapsed_ms

    relay_answer = bool(ordinary and not updates and answering and answering.get("team_question")
                        and "answer_team_question" in tool_names)
    # An accepted answer belongs to the recorded assignment. Dispatch through the same approval and tool path.
    for step in range(-1 if relay_answer else 0, limit):
        forwarding_answer = step == -1
        check_current()
        if not forwarding_answer and claim_step is not None:
            claim_step()
        if config.tool_mode != "disabled" and refresh_browser and refresh_browser():
            schemas = tools.schemas()
            if allow_ask:
                schemas = [*schemas, ASK_USER]
            tool_names = [schema["function"]["name"] for schema in schemas]
            base_instruction = tool_instruction(tool_names)
            await emit("tool_catalog_changed", {"tool_names": tool_names, "tool_mode": config.tool_mode})
        if recovery is not None:
            recovery.refresh(read_routes(), browser_location(recovery.expected_url))
        offered = schemas
        if writer and writer.correction and writer.fields and not writer.saved:
            offered = [s for s in tools.schemas() if s["function"]["name"] == "save_request_checklist"]
        if creation and creation.correction and not creation.attempted and config.tool_mode == "native":
            offered = [s for s in schemas if s["function"]["name"] in {"create_agent", "preview_agent", "save_agent",
                                                                     "read_file", "list_knowledge", "search_knowledge"}]
        browser_call = None
        if browser_continuation and not forwarding_answer:
            if consented_url:
                browser_call = ("computer_open", {"url": consented_url})
            elif (not outcome.goal and recovery and not recovery.confirmed and not recovery.blocked
                  and "computer_observe" in recovery.routes and "computer_observe" not in recovery.observed):
                browser_call = ("computer_observe", {"heading": recovery.heading} if recovery.heading else {})
        if forwarding_answer or browser_call:
            name, arguments = browser_call or ("answer_team_question", {})
            reply = {"role": "assistant", "content": None, "tool_calls": [{
                "id": uuid4().hex, "type": "function",
                "function": {"name": BROWSER_TOOL_NAMES.get(name, name), "arguments": json.dumps(arguments)},
            }]}
            elapsed_ms = None
        else:
            reply, elapsed_ms = await next_model_reply(step, offered)
        check_current()
        if reply.get("_usage"):
            await emit("token_usage", {"model":config.model, "model_context_window":context.context_window, **reply["_usage"]})
        reasoning = reply.get("_reasoning")
        if not forwarding_answer and not browser_call:
            await emit("reasoning", {"content":reasoning, "available":bool(reasoning)})
        calls = reply.get("tool_calls", [])
        text = reply.get("content")
        suggestions = reply.pop("_suggestions", None)
        if config.tool_mode == "json" and not forwarding_answer and not browser_call:
            try:
                text, calls, suggestions = parse_json_reply(reply)
            except HarnessError as exc:
                if recovery is None or (recovery.confirmed and recovery.issue_source is None) or exc.code != "invalid_tool_protocol":
                    raise
                text, calls = None, []
            reply = {"role":"assistant","content":text, "_reasoning":reasoning}
            if calls:
                reply["tool_calls"] = calls
        if config.tool_mode == "disabled" and calls:
            raise HarnessError("tools_disabled", "Provider returned tools while chat-only mode is enabled.", "model")
        browser_repair = getattr(tools, "entries", {}).get("computer_open", {}).get("runtime_recovery")
        if (browser_repair and browser_repair.pending and recovery and recovery.expected_url
                and not recovery.matches_browser(browser_repair.url)):
            browser_repair = None
        question, details = question_from_calls(calls) if allow_ask else ("", {})
        if question:
            choice_question = question
            choice_details = {key: value for key, value in details.items() if key != "browser_url"}
            identifiers = [call["id"] for call in calls]
            if len(set(identifiers)) != len(identifiers) or seen.intersection(identifiers):
                raise HarnessError("duplicate_tool_call", "Provider reused a tool call id.", "model")
            # A missing decision can affect its sibling actions regardless of ordering in the batch.
            deferred = [call["function"]["name"] for call in calls if call["function"]["name"] != "ask_user"]
            diagnostic = None if outcome.goal else failures.take_diagnostic(getattr(tools, "entries", {}))
            browser_diagnostic = browser_repair and browser_repair.next_attempt([])
            read_alternative = not outcome.goal and recovery and failures.problem and recovery.read_fallback()
            if not (diagnostic or browser_diagnostic or read_alternative) or step + 1 >= limit:
                content = (text or "").strip().removeprefix(question).lstrip()
                if question not in content:
                    content = (content + "\n\n" + question).strip()
                if not consented_url and (url := browser_proposal(question, details.get("browser_url", ""))):
                    await pause_browser_read("open", url=url, deferred=deferred)
                await pause_for_input(question, content, deferred=deferred)
            # A specific local diagnostic can answer this question. Use the normal recovery path first.
            failures.question = question
            calls = []
            text = question
            reply = {"role": "assistant", "content": question}
        unresolved = ""
        terminal = ""
        pending_question = ""
        repair_args = browser_repair.next_attempt(calls) if ordinary and browser_repair and not forwarding_answer else None
        if repair_args and step + 1 < limit and not (recovery and recovery.blocked):
            calls = [{"id": uuid4().hex, "type": "function", "function": {
                "name": BROWSER_TOOL_NAMES["computer_open"], "arguments": json.dumps(repair_args)}}]
            reply.update(content=None, tool_calls=calls)
            text = None
        if allow_ask and not calls and outcome.goal and not outcome.completed:
            question = direct_question(text) or missing_input_question(text)
            if question and not (recovery and recovery.blocked):
                await pause_for_input(question, question)
            gap = (outcome.blocker or (recovery.failure(config.tool_mode) if recovery and not recovery.confirmed else "")
                   or failures.problem or "The requested result has not been verified.")
            if step + 1 < limit and not (recovery and recovery.blocked) and outcome.reconsider(gap):
                await emit("task_outcome_review", {"message": gap, "goal": outcome.goal})
                continue
            terminal = "task_blocked"
            text = reply["content"] = gap
        elif (allow_ask and not calls and not outcome.goal and not recovery and not failures.problem
              and not outcome.receipts and unverified_inability(text) and not (direct_question(text) or missing_input_question(text))):
            gap = "No operation has established that the requested result is unavailable."
            if step + 1 < limit and outcome.reconsider(gap):
                await emit("task_outcome_review", {"message": gap})
                continue
            terminal = "task_blocked"
            text = reply["content"] = gap + " The task could not be completed in this run."
        elif not calls and outcome.completed and (not text or unverified_inability(text)):
            text = reply["content"] = outcome.observed_answer()
        if not terminal and recovery and not recovery.confirmed and not calls:
            if not consented_url and not recovery.observed and (url := browser_proposal(direct_question(text))):
                await pause_browser_read("open", url=url)
            can_continue = step + 1 < limit
            # A known alternate route can supply the requested evidence even if the model asks too early.
            fallback = recovery.read_fallback() if can_continue else None
            followup = recovery.followup() if can_continue and not fallback and not (
                failures.problem and (requested_input(text) or failures.question)) else ""
            if fallback:
                name, arguments = fallback
                calls = [{"id": uuid4().hex, "type": "function", "function": {
                    "name": BROWSER_TOOL_NAMES.get(name, name), "arguments": json.dumps(arguments),
                }}]
                reply.update(content=None, tool_calls=calls)
                text = None
                await emit("read_recovery", {"request_kind": recovery.kind, "tool": name,
                                             "message": f"Continuing the verified lookup with {name}."})
            elif followup:
                recovery.correction = followup
                await emit("read_recovery", {"request_kind": recovery.kind, "message": followup})
                continue
            else:
                unresolved = recovery.failure(config.tool_mode)
        elif not terminal and recovery and recovery.confirmed and not calls:
            text = reply["content"] = recovery.answer_with_source(text)
        elif not terminal and failures.problem and not calls and not outcome.completed and (
                ordinary or (goal_context and requested_input(text))):
            unresolved = failures.problem
        if unresolved:
            question = (requested_input(text) or failures.question) if ordinary or goal_context else ""
            if ordinary and not question:
                question = missing_input_question(text)
            diagnostic = None
            if ordinary and step + 1 < limit and not (recovery and recovery.blocked):
                diagnostic = failures.take_diagnostic(tools.entries)
            if diagnostic:
                failures.question = question
                name, arguments = diagnostic
                calls = [{"id": uuid4().hex, "type": "function", "function": {
                    "name": BROWSER_TOOL_NAMES.get(name, name), "arguments": json.dumps(arguments),
                }}]
                reply.update(content=None, tool_calls=calls)
                text = None
            elif question and not (recovery and recovery.blocked):
                terminal = "task_input_required"
                pending_question = question
                text = reply["content"] = unresolved if question in unresolved else unresolved + "\n\n" + question
            elif (ordinary and failures.problem and step + 1 < limit and not failures.reconsidered
                  and not (recovery and recovery.blocked)):
                failures.reconsidered = True
                continue
            else:
                text = reply["content"] = unresolved
                if ordinary:
                    terminal = ("task_input_required" if requested_input(unresolved) and not (recovery and recovery.blocked)
                                else "task_blocked")
        if ordinary and not calls:
            if terminal == "task_input_required":
                await pause_for_input(pending_question or requested_input(text) or text, text)
            if not terminal and (not recovery or recovery.confirmed):
                question = direct_question(text) or missing_input_question(text)
                if question:
                    content = text.strip() if text and text.strip().endswith(question) else question
                    await pause_for_input(question, content)
        if creation and not calls:
            if not creation.attempted and not creation.correction and step + 1 < limit:
                creation.correction = ("No agent save has been observed. For an authorized request to create a role, "
                                       "call create_agent or save an existing preview ticket. Use the smallest grants "
                                       "for the job. If a required policy is missing or ambiguous, ask the user to select "
                                       "it. Respect preview-only requests and ask only about material decisions.")
                if teaching:
                    creation.correction = ("No reusable correction has been saved. If the request clearly changes future "
                                           "behavior, preview and save the pinned agent definition. If the requested "
                                           "scope is unclear, ask the user to confirm it.")
                continue
            text = reply["content"] = creation.reply(text)
        selected_edit = writer and writer.patch_keys is not None and not writer.saved and not writer.correction
        if writer and not calls and (selected_edit or writer.unsupported_claim(text) or writer.redundant_confirmation(text)):
            if not writer.correction and step + 1 < limit and "save_request_checklist" in tool_names:
                if not writer.fields and writer.redundant_confirmation(text):
                    record = next(iter(writer.snapshots.values()))
                    if writer.open_read_record(record):
                        writer.offer_form(tools.entries["save_request_checklist"])
                writer.correction = ("No save receipt exists for this turn. The proposed completion was not delivered. "
                                     "For an explicitly requested edit to the selected ticket, call save_request_checklist "
                                     "with the user's changed answers now. Use the displayed A-fields when present. "
                                     "Respect explicit requests to preview or wait. If the target is still ambiguous, ask which one.")
                continue
            writer.last_error = writer.last_error or "Agent Lab received no successful save result for this turn."
        if writer and calls and text:
            # Progress and write outcomes are visible through actual tool events.
            text = reply["content"] = None
        if writer and not calls and (writer.saved or writer.failed or writer.last_error):
            text = reply["content"] = writer_outcome(writer, store, run_id)
            reply["_request_downloads"] = [record["download_url"] for record in writer.saved.values()]
        browser = getattr(tools, "browser_test", None)
        if browser and not calls:
            text, route = browser.receipt(run_id)
            reply.update(content=text, _request_downloads=[route])
        if getattr(tools, "audit_handoff", None) and not calls:
            with closing(store.connect()) as db:
                status, record = observed_audit(db, run_id)
            if record:
                route = report_url(run_id)
                text = (f"Independent audit recorded for draft revision {record['revision']} · {status.replace('_', ' ')}."
                        f"\n\n[Download audit report]({route})")
                reply["_request_downloads"] = [route]
            elif status == "superseded":
                text = "The draft, guide or prior audit changed. This audit result was not recorded."
            else:
                text = "No independent audit was recorded. Review this turn's tool results for details."
            reply["content"] = text
        if FEEDBACK_TOOL in tool_names and not calls:
            text = ("Product feedback draft saved in this chat." if load_draft(store, run_id) else
                    "\n\n".join(part for part in (text, "No feedback draft was saved in this turn.") if part))
            reply["content"] = text
        unconfirmed = unverified_saves(text) if not writer else []
        if unconfirmed:
            if calls:
                text = reply["content"] = None
            elif not file_correction and step + 1 < limit and "write_file" in tool_names:
                file_correction = ("No workspace save was recorded for " + ", ".join(unconfirmed) +
                                   ". For an authorized write, use the appropriate tool. Otherwise describe what remains.")
                continue
            else:
                notice = "Agent Lab could not verify that this turn saved " + ", ".join(unconfirmed) + "."
                messages.append({"role": "assistant", "content": notice})
                store.save_messages(session_id, messages)
                await emit("assistant", {"content": notice})
                raise HarnessError("file_save_unconfirmed", notice)
        if not calls:
            check_current(final=True)
            if recovery:
                await emit("read_evidence", {"request_kind": recovery.kind, "confirmed": recovery.confirmed,
                                             "observed": recovery.observed})
        # Local display metadata; wire_messages removes it from subsequent requests.
        if terminal == "task_input_required" and recovery and not recovery.confirmed:
            reply["_pending_read"] = recovery.pending_request()
        if ordinary and not calls and not terminal and text:
            if prompts := short_replies(suggestions):
                reply["_suggestions"] = prompts
        if elapsed_ms is not None:
            reply["_model_elapsed_ms"] = elapsed_ms
        for call in calls:
            if call["id"] in seen:
                raise HarnessError("duplicate_tool_call", "Provider reused a tool call id; execution stopped to avoid replay.", "model")
            seen.add(call["id"])
        messages.append(reply)
        store.save_messages(session_id, messages)
        if text:
            event = {"content":text}
            if "_suggestions" in reply:
                event["suggestions"] = reply["_suggestions"]
            if reply.get("_request_downloads"):
                event["request_downloads"] = reply["_request_downloads"]
            await emit("assistant", event)
        if not calls:
            if terminal:
                await emit("task_recovery_blocked", {"status": "blocked", "message": text})
                raise HarnessError(terminal, text, "task_recovery")
            return
        for call in calls:
            requested_name = call["function"]["name"]
            name = BROWSER_TOOL_IDS.get(requested_name, requested_name)
            raw = call["function"]["arguments"]
            args = None
            kind = None
            dispatched = False
            try:
                check_current()
                try:
                    args = json.loads(raw)
                except (ValueError, TypeError) as exc:
                    raise HarnessError("invalid_tool_arguments", "Tool arguments are not valid JSON.", "tool") from exc
                jira_observation = (name == "computer_observe" and isinstance(args, dict) and recovery
                                    and recovery.kind == "browser Jira issue")
                if jira_observation and (not outcome.goal or "jira_fields" not in args):
                    args["jira_fields"] = list(recovery.jira_fields)
                entry = tools.validate(name, args)
                if jira_observation and outcome.goal:
                    recovery.jira_fields = tuple(args["jira_fields"])
                kind = entry["kind"]
                if ordinary:
                    failures.check_retry(name, args, kind)
                if recovery:
                    recovery.validate_target(name, args, browser_location(recovery.expected_url), app_urls)
                await emit("tool_requested", {"call_id":call["id"],"name":name,"arguments":args,
                                              **({"requested_as": requested_name} if requested_name != name else {})})
                needs = kind in {"deployment", "mcp_write", "git_write", "browser_action"} or (
                    execution.approval_mode == "all" and kind != "read"
                )
                if execution.approval_mode == "execution" and kind in {"execute", "preauthorized_deployment"}:
                    needs = not (execution_allowed and execution_allowed())
                if name == "computer_open" and consented_url and args == {"url": consented_url}:
                    consented_url = ""
                    needs = False
                    await emit("browser_open_consent", {"url": args["url"], "question_run_id": answering["run_id"]})
                if needs and not await approve(call["id"], name, args):
                    raise HarnessError("approval_denied", "The user declined this operation. Do not retry it without new authorization.", "tool")
                check_current()
                if kind == "preauthorized_deployment" and not needs:
                    await run_worker(entry["authorize_preconfigured"], args, run_id, call["id"])
                # Persist the start event before touching the filesystem/process.
                await emit("tool_started", {"call_id":call["id"],"name":name})
                dispatched = True
                if ordinary and failures.problem and failures.failure_step != step:
                    failed_tool = BROWSER_TOOL_NAMES.get(failures.failed_tool, failures.failed_tool)
                    next_tool = BROWSER_TOOL_NAMES.get(name, name)
                    await emit("task_recovery", {"call_id": call["id"], "failed_tool": failed_tool, "tool": next_tool,
                                                 "message": f"Trying {next_tool} after {failed_tool} failed."})
                result = await tools.call(name, args, check_current=check_current)
                output = {"ok":True,"result":result}
            except RunSteered:
                output = {"ok": False, "error": HarnessError("run_steered", "Skipped after a user correction.", "tool").as_dict()}
            except HarnessError as exc:
                output = {"ok":False,"error":exc.as_dict()}
            except (OSError, ValueError, TypeError):
                output = {"ok":False,"error":{"code":"tool_failed","stage":"tool",
                    "message":"Local operation failed. Check paths, permissions and arguments.","retryable":False}}
            if allow_ask and dispatched and name != OUTCOME_TOOL:
                diagnostic = failures.diagnostic and failures.signature(*failures.diagnostic) == failures.signature(name, args)
                receipt = outcome.observe(BROWSER_TOOL_NAMES.get(name, name), args, output,
                                          progress_only=name == "computer_open" or bool(diagnostic),
                                          changes_state=kind != "read")
                if outcome.goal:
                    output["receipt"] = receipt
            if checkpoint := outcome.checkpoint():
                task_user["_task_outcome"] = checkpoint
            messages.append({"role":"tool","tool_call_id":call["id"],
                             "content":json.dumps(output, ensure_ascii=False)})
            store.save_messages(session_id, messages)
            await emit("tool_result", {"call_id":call["id"],"name":name,**output})
            if name == OUTCOME_TOOL and output["ok"]:
                await emit("task_outcome", output["result"])
            read_was_unresolved = recovery and not recovery.confirmed and (failures.problem or recovery.problem)
            if recovery:
                recovery.record(name, output, args, browser_url=browser_location(recovery.expected_url))
            if (ordinary or goal_context) and name != OUTCOME_TOOL:
                receipt = failures.record(name, args, kind, output, step=step)
                if read_was_unresolved and output["ok"] and name in recovery.observed:
                    observed = recovery.observed[name]
                    prompt_name = BROWSER_TOOL_NAMES.get(name, name)
                    if observed == "confirmed" and recovery.confirmed:
                        receipt = "recovered", f"{prompt_name} returned matching {recovery.kind} evidence."
                    elif observed in {"ready", "performed", "no_matching_evidence"}:
                        receipt = "diagnostic", f"{prompt_name} returned {observed.replace('_', ' ')}. The requested {recovery.kind} still needs verification."
                if ordinary and dispatched and receipt:
                    status, message = receipt
                    if recovery and status == "recovered" and not recovery.confirmed:
                        status = "diagnostic"
                    await emit("task_recovery_result", {"call_id": call["id"], "tool": BROWSER_TOOL_NAMES.get(name, name),
                                                       "status": status, "message": message})
            if name in {"run_python_script", "run_notebook"} and isinstance(args, dict) and args.get("skill_id"):
                await emit("skill_execution", {"skill_id": args["skill_id"], "path": args.get("path"), "tool": name,
                                               "call_id": call["id"], "ok": output["ok"]})
            if creation:
                creation.observe(name, output)
            if writer and name == "save_request_checklist":
                writer.last_error = None if output["ok"] else output["error"]["message"]
            access_blockers = {"search_access_denied", "browser_access_denied", "browser_item_unavailable", "browser_item_not_found"}
            if ordinary and not output["ok"] and output["error"]["code"] in access_blockers | {
                    "approval_denied", "approval_timeout", "computer_use_stopped"}:
                await emit("task_recovery_blocked", {"call_id": call["id"], "status": "blocked",
                                                     "message": output["error"]["message"]})
                if output["error"]["code"] in access_blockers:
                    problem = output["error"]["message"]
                    messages.append({"role": "assistant", "content": problem})
                    store.save_messages(session_id, messages)
                    await emit("assistant", {"content": problem})
                    raise HarnessError("task_blocked", problem, "task_recovery")
            if not output["ok"] and output["error"]["code"] == "approval_denied":
                # A denial stops the run so the model cannot route around it using a different tool.
                raise HarnessError("approval_denied", "Operation declined; run stopped.", "approval")
            if not output["ok"] and output["error"]["code"] == "approval_timeout":
                raise HarnessError("approval_timeout", "Approval expired; run stopped.", "approval")
            if not output["ok"] and output["error"]["code"] == "computer_use_stopped":
                raise HarnessError("computer_use_stopped", output["error"]["message"], "browser")
            if not output["ok"] and output["error"]["code"] == "mcp_outcome_unknown":
                raise HarnessError("mcp_outcome_unknown", output["error"]["message"], "mcp")
            if not output["ok"] and output["error"]["code"] in {"hub_execution_unknown", "hub_output_not_saved"}:
                raise HarnessError(output["error"]["code"], output["error"]["message"], "jupyterhub")
            team_tools = getattr(tools, "team_tools", None)
            if ordinary and team_tools and team_tools.worker_question:
                question = team_tools.worker_question
                team_tools.worker_question = None
                deferred = calls[calls.index(call) + 1:]
                for sibling in deferred:
                    messages.append({"role": "tool", "tool_call_id": sibling["id"],
                                     "content": json.dumps({"ok": False, "error": {"code": "team_input_required",
                                         "message": "This call was deferred while the member waits for an answer."}})})
                content = f"{question['role_id']} asks (your reply goes to this member):\n\n{question['question']}"
                await pause_for_input(question["question"], content, team_question=question,
                                      deferred=[sibling["function"]["name"] for sibling in deferred])
            if dispatched and name.startswith("computer_") and refresh_browser:
                browser = tools.current_operational_browser()
                if browser is not None and browser.status()["state"] == "manual":
                    await emit("computer_state", {"call_id": call["id"], **browser.status()})
                    if ordinary:
                        deferred = calls[calls.index(call) + 1:]
                        for sibling in deferred:
                            messages.append({"role": "tool", "tool_call_id": sibling["id"],
                                             "content": json.dumps({"ok": False, "error": {
                                                 "code": "task_input_required", "message": "Waiting for the manual step in Edge."
                                             }})})
                        await pause_browser_read("sign_in", browser=browser,
                                                 deferred=[item["function"]["name"] for item in deferred])
                    state = await browser.wait_for_agent()
                    check_current()
                    await emit("computer_state", {"call_id": call["id"], **state})
        check_current()
        if writer and (writer.failed or (writer.patch_keys is not None and writer.saved)):
            check_current(final=True)
            # The final receipt or recoverable draft is already known for this operation.
            await deliver_writer_outcome(writer, messages, store, run_id, session_id, emit)
            return
    if writer and (writer.saved or writer.failed):
        await deliver_writer_outcome(writer, messages, store, run_id, session_id, emit)
    if ordinary and outcome.completed:
        check_current(final=True)
        text = outcome.observed_answer()
        if recovery and recovery.confirmed:
            text = recovery.answer_with_source(text)
        if not unverified_saves(text):
            messages.append({"role": "assistant", "content": text})
            store.save_messages(session_id, messages)
            await emit("assistant", {"content": text})
            return
    if ordinary and failures.problem and not (recovery and recovery.confirmed):
        check_current(final=True)
        problem = (recovery.problem if recovery else "") or failures.problem
        if failures.question and failures.question not in problem:
            problem += "\n\n" + failures.question
        status = "task_input_required" if requested_input(problem) and not (recovery and recovery.blocked) else "task_blocked"
        reply = {"role": "assistant", "content": problem}
        if status == "task_input_required":
            await pause_for_input(requested_input(problem), problem)
        messages.append(reply)
        store.save_messages(session_id, messages)
        await emit("assistant", {"content": problem})
        await emit("task_recovery_blocked", {"status": "blocked", "message": problem})
        if recovery:
            await emit("read_evidence", {"request_kind": recovery.kind, "confirmed": False, "observed": recovery.observed})
        raise HarnessError(status, problem, "task_recovery")
    if ordinary and outcome.goal and not outcome.completed:
        check_current(final=True)
        problem = outcome.blocker or "The run reached its step limit before verifying the requested result."
        messages.append({"role": "assistant", "content": problem})
        store.save_messages(session_id, messages)
        await emit("assistant", {"content": problem})
        await emit("task_outcome_review", {"message": problem, "goal": outcome.goal})
        raise HarnessError("task_blocked", problem, "task_recovery")
    raise HarnessError("step_limit", "Maximum model steps reached. Review results before continuing.", "runtime")

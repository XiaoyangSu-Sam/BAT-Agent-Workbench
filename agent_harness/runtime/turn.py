import asyncio
import hashlib
import json
import re
import time
from contextlib import closing
from uuid import uuid4
from .compaction import WorkingContext, available_output_tokens, estimated_prompt_tokens, limit_error
from .change_receipts import observed_file_writes, unconfirmed_file_claim, workspace_export_targets
from .context import json_action, repair_incomplete, skill_catalog, skill_input_evidence, skill_prompt_inputs, system_prompt
from .model import ModelClient
from .read_recovery import ReadRecovery
from .task_recovery import TaskRecovery, requested_input
from ..agent_tools import AgentCreationTurn
from ..errors import HarnessError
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
                   goal_context=None, seen_calls=None, check_current=None, history_start=0, issue_reference=None):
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
        names = set(tool_names)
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

    base_instruction = tool_instruction(tool_names)
    context = WorkingContext(store, session_id, messages[history_start:], config, execution, client, prompt_root)
    writer = getattr(tools, "writer", None)
    file_correction = ""
    user_prompt = next((message["content"] for message in reversed(messages) if message["role"] == "user"), "")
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
    if ordinary and recovery is None:
        recovery = ReadRecovery.resume_after_input(messages, read_routes(), browser_location())
    failures = TaskRecovery()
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
        if writer and writer.form_context:
            user_index = max(i for i, message in enumerate(wire_input) if message["role"] == "user")
            user = wire_input[user_index]
            wire_input[user_index] = {**user, "content": user["content"] + writer.form_context}
        return await context.prepare(wire_input, instruction, offered, emit, **retry)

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

    for step in range(limit):
        check_current()
        if claim_step is not None:
            claim_step()
        if config.tool_mode != "disabled" and refresh_browser and refresh_browser():
            schemas = tools.schemas()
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
        check_current()
        if reply.get("_usage"):
            await emit("token_usage", {"model":config.model, "model_context_window":context.context_window, **reply["_usage"]})
        reasoning = reply.get("_reasoning")
        await emit("reasoning", {"content":reasoning, "available":bool(reasoning)})
        calls = reply.get("tool_calls", [])
        text = reply.get("content")
        if config.tool_mode == "json":
            try:
                text, calls = json_action(reply)
            except HarnessError as exc:
                if recovery is None or (recovery.confirmed and recovery.issue_source is None) or exc.code != "invalid_tool_protocol":
                    raise
                text, calls = None, []
            reply = {"role":"assistant","content":text, "_reasoning":reasoning}
            if calls:
                reply["tool_calls"] = calls
        if config.tool_mode == "disabled" and calls:
            raise HarnessError("tools_disabled", "Provider returned tools while chat-only mode is enabled.", "model")
        unresolved = ""
        terminal = ""
        if recovery and not recovery.confirmed and not calls:
            can_continue = step + 1 < limit
            if failures.problem and (requested_input(text) or failures.question):
                can_continue = False
            fallback = recovery.read_fallback() if can_continue else None
            followup = recovery.followup() if can_continue and not fallback else ""
            if fallback:
                name, arguments = fallback
                calls = [{"id": uuid4().hex, "type": "function", "function": {
                    "name": name, "arguments": json.dumps(arguments),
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
        elif recovery and recovery.confirmed and not calls:
            text = reply["content"] = recovery.answer_with_source(text)
        elif failures.problem and not calls and (ordinary or (goal_context and requested_input(text))):
            unresolved = failures.problem
        if unresolved:
            question = (requested_input(text) or failures.question) if ordinary or goal_context else ""
            diagnostic = None
            if ordinary and step + 1 < limit and not (recovery and recovery.blocked):
                diagnostic = failures.take_diagnostic(tools.entries)
            if diagnostic:
                failures.question = question
                name, arguments = diagnostic
                calls = [{"id": uuid4().hex, "type": "function", "function": {
                    "name": name, "arguments": json.dumps(arguments),
                }}]
                reply.update(content=None, tool_calls=calls)
                text = None
                await emit("task_recovery", {"tool": name, "message": "Checking the failed operation's prerequisite."})
            elif question and not (recovery and recovery.blocked):
                terminal = "task_input_required"
                text = reply["content"] = unresolved if question in unresolved else unresolved + "\n\n" + question
            elif (ordinary and failures.problem and step + 1 < limit and not failures.reconsidered
                  and not (recovery and recovery.blocked)):
                failures.reconsidered = True
                await emit("task_recovery", {"message": failures.guidance()})
                continue
            else:
                text = reply["content"] = unresolved
                if ordinary:
                    terminal = ("task_input_required" if requested_input(unresolved) and not (recovery and recovery.blocked)
                                else "task_blocked")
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
        unconfirmed = unconfirmed_file_claim(user_prompt, text, store, run_id) if not writer else []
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
        reply["_model_elapsed_ms"] = elapsed_ms
        for call in calls:
            if call["id"] in seen:
                raise HarnessError("duplicate_tool_call", "Provider reused a tool call id; execution stopped to avoid replay.", "model")
            seen.add(call["id"])
        messages.append(reply)
        store.save_messages(session_id, messages)
        if text:
            event = {"content":text}
            if reply.get("_request_downloads"):
                event["request_downloads"] = reply["_request_downloads"]
            await emit("assistant", event)
        if not calls:
            if terminal:
                raise HarnessError(terminal, text, "task_recovery")
            return
        for call in calls:
            name = call["function"]["name"]
            raw = call["function"]["arguments"]
            args = None
            kind = None
            try:
                check_current()
                try:
                    args = json.loads(raw)
                except (ValueError, TypeError) as exc:
                    raise HarnessError("invalid_tool_arguments", "Tool arguments are not valid JSON.", "tool") from exc
                entry = tools.validate(name, args)
                kind = entry["kind"]
                if ordinary:
                    failures.check_retry(name, args, kind)
                if recovery:
                    recovery.validate_target(name, args, browser_location(recovery.expected_url), app_urls)
                await emit("tool_requested", {"call_id":call["id"],"name":name,"arguments":args})
                needs = kind in {"deployment", "mcp_write", "git_write", "browser_action"} or (
                    execution.approval_mode == "all" and kind != "read"
                )
                if execution.approval_mode == "execution" and kind in {"execute", "preauthorized_deployment"}:
                    needs = not (execution_allowed and execution_allowed())
                if needs and not await approve(call["id"], name, args):
                    raise HarnessError("approval_denied", "The user declined this operation. Do not retry it without new authorization.", "tool")
                check_current()
                if kind == "preauthorized_deployment" and not needs:
                    await run_worker(entry["authorize_preconfigured"], args, run_id, call["id"])
                # Persist the start event before touching the filesystem/process.
                await emit("tool_started", {"call_id":call["id"],"name":name})
                result = await tools.call(name, args, check_current=check_current)
                output = {"ok":True,"result":result}
            except RunSteered:
                output = {"ok": False, "error": HarnessError("run_steered", "Skipped after a user correction.", "tool").as_dict()}
            except HarnessError as exc:
                output = {"ok":False,"error":exc.as_dict()}
            except (OSError, ValueError, TypeError):
                output = {"ok":False,"error":{"code":"tool_failed","stage":"tool",
                    "message":"Local operation failed. Check paths, permissions and arguments.","retryable":False}}
            messages.append({"role":"tool","tool_call_id":call["id"],
                             "content":json.dumps(output, ensure_ascii=False)})
            store.save_messages(session_id, messages)
            await emit("tool_result", {"call_id":call["id"],"name":name,**output})
            if ordinary or goal_context:
                failures.record(name, args, kind, output, step=step)
            if recovery:
                recovery.record(name, output, args, browser_url=browser_location(recovery.expected_url))
            if name in {"run_python_script", "run_notebook"} and isinstance(args, dict) and args.get("skill_id"):
                await emit("skill_execution", {"skill_id": args["skill_id"], "path": args.get("path"), "tool": name,
                                               "call_id": call["id"], "ok": output["ok"]})
            if creation:
                creation.observe(name, output)
            if writer and name == "save_request_checklist":
                writer.last_error = None if output["ok"] else output["error"]["message"]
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
            if name.startswith("computer_") and refresh_browser:
                browser = tools.current_operational_browser()
                if browser is not None and browser.status()["state"] == "manual":
                    await emit("computer_state", {"call_id": call["id"], **browser.status()})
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
    if ordinary and failures.problem and not (recovery and recovery.confirmed):
        check_current(final=True)
        problem = (recovery.problem if recovery else "") or failures.problem
        if failures.question and failures.question not in problem:
            problem += "\n\n" + failures.question
        status = "task_input_required" if requested_input(problem) and not (recovery and recovery.blocked) else "task_blocked"
        reply = {"role": "assistant", "content": problem}
        if status == "task_input_required" and recovery:
            reply["_pending_read"] = recovery.pending_request()
        messages.append(reply)
        store.save_messages(session_id, messages)
        await emit("assistant", {"content": problem})
        if recovery:
            await emit("read_evidence", {"request_kind": recovery.kind, "confirmed": False, "observed": recovery.observed})
        raise HarnessError(status, problem, "task_recovery")
    raise HarnessError("step_limit", "Maximum model steps reached. Review results before continuing.", "runtime")

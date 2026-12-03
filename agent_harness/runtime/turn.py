import asyncio
import hashlib
import json
import time
from .compaction import WorkingContext, limit_error
from .change_receipts import unconfirmed_file_claim
from .context import system_prompt, json_action
from .model import ModelClient
from ..agent_tools import AgentCreationTurn
from ..errors import HarnessError
from ..skill_import_routes import run_worker

async def run_turn(run_id, session_id, messages, config, tools, skills, execution,
                   store, emit, approve, model_factory=ModelClient, execution_allowed=None, *, profile=None,
                   claim_step=None, prompt_root=None, requested_skill=None, goal_context=None, seen_calls=None):
    seen = set() if seen_calls is None else seen_calls
    client = model_factory(config)
    schemas = [] if config.tool_mode == "disabled" else tools.schemas()
    tool_names = [schema["function"]["name"] for schema in schemas]
    profile = profile or getattr(tools, "profile", None)
    limit = min(execution.max_steps, (profile or {}).get("max_turns") or execution.max_steps)
    skills = getattr(tools, "skills", skills)
    base_instruction = system_prompt(skills, config.tool_mode, profile, tool_names=tool_names,
                                     hub_status=tools.hub_status, prompt_root=prompt_root, requested_skill=requested_skill)
    schema_prompt = "\nTools:\n" + json.dumps(schemas) if config.tool_mode == "json" and schemas else ""
    context = WorkingContext(store, session_id, messages, config, execution, schemas, client, prompt_root)
    writer = getattr(tools, "writer", None)
    file_correction = ""
    user_prompt = next((message["content"] for message in reversed(messages) if message["role"] == "user"), "")
    creation = (AgentCreationTurn() if requested_skill and requested_skill["id"] == "create-agent"
                and "create_agent" in tool_names else None)
    if writer and writer.clarification:
        messages.append(writer.clarification)
        store.save_messages(session_id, messages)
        await emit("assistant", {"content": writer.clarification["content"]})
        return

    async def deliver_writer_outcome():
        result = writer.reply()
        urls = [record["download_url"] for record in writer.saved.values()]
        messages.append({"role": "assistant", "content": result, "_request_downloads": urls})
        store.save_messages(session_id, messages)
        await emit("assistant", {"content": result, "request_downloads": urls})

    async def prepare(**retry):
        goal = goal_context() if callable(goal_context) else goal_context
        instruction = base_instruction + ("\n\n" + goal if goal else "") + schema_prompt
        if file_correction:
            instruction += "\n\n" + file_correction
        if writer and writer.correction:
            instruction += "\n\n" + writer.correction
        if creation and creation.correction and not creation.attempted:
            instruction += "\n\n" + creation.correction
        wire_input = messages
        if writer and writer.form_context:
            user_index = max(i for i, message in enumerate(messages) if message["role"] == "user")
            wire_input = list(messages)
            wire_input[user_index] = {**messages[user_index], "content": messages[user_index]["content"] + writer.form_context}
        return await context.prepare(wire_input, instruction, emit, **retry)

    async def usage(view):
        await emit("context_usage", {"model": config.model, "model_context_window": config.context_window,
                   "characters": view.characters, "character_limit": execution.max_context_chars,
                   "estimated_prompt_tokens": (view.characters + 2) // 3 + 16, "reserved_output_tokens": config.max_tokens})

    for step in range(limit):
        if claim_step is not None:
            claim_step()
        view = await prepare()
        if step == 0:
            await emit("context_prepared", {
                "system_prompt_sha256": hashlib.sha256(view.wire[0]["content"].encode("utf-8")).hexdigest(),
                "role_id": (profile or {}).get("id"), "tool_mode": config.tool_mode,
                "tool_names": tool_names, "tool_count": len(tool_names), "history_message_count": len(view.wire) - 1,
                "preloaded_skill_ids": [item["id"] for item in getattr(skills, "preloaded", ())],
                "requested_skill_id": requested_skill["id"] if requested_skill else None,
            })
        await usage(view)
        await emit("step", {"number":step+1, "limit":limit})
        started = time.monotonic()
        outcome = "failed"
        await emit("model_wait_started", {"step":step+1, "started_at":time.time()})
        try:
            for context_attempt in range(2):
                try:
                    offered = schemas
                    if writer and writer.correction and writer.fields and not writer.saved:
                        offered = [s for s in tools.schemas() if s["function"]["name"] == "save_request_checklist"]
                    if creation and creation.correction and not creation.attempted and config.tool_mode == "native":
                        offered = [s for s in schemas if s["function"]["name"] in {"create_agent", "preview_agent", "save_agent"}]
                    reply = await client.complete(view.wire, offered, emit, tools=bool(offered))
                    break
                except HarnessError as exc:
                    if exc.code != "model_context_overflow":
                        raise
                    if context_attempt:
                        raise limit_error() from exc
                    view = await prepare(rejection=exc, rejected_chars=view.characters)
                    await usage(view)
            outcome = "received"
        except HarnessError:
            if writer and (writer.saved or writer.failed):
                await deliver_writer_outcome()
            raise
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            elapsed_ms = max(0, round((time.monotonic()-started)*1000))
            await emit("model_wait_finished", {"step":step+1, "elapsed_ms":elapsed_ms, "outcome":outcome})
        if reply.get("_usage"):
            await emit("token_usage", {"model":config.model, "model_context_window":config.context_window, **reply["_usage"]})
        reasoning = reply.get("_reasoning")
        await emit("reasoning", {"content":reasoning, "available":bool(reasoning)})
        calls = reply.get("tool_calls", [])
        text = reply.get("content")
        if config.tool_mode == "json":
            text, calls = json_action(reply)
            reply = {"role":"assistant","content":text, "_reasoning":reasoning}
            if calls:
                reply["tool_calls"] = calls
        if config.tool_mode == "disabled" and calls:
            raise HarnessError("tools_disabled", "Provider returned tools while chat-only mode is enabled.", "model")
        if creation and not calls:
            if not creation.attempted and not creation.correction and step + 1 < limit:
                creation.correction = ("You are Agent Builder. The user selected /create agent. If they asked for a new "
                                       "role, return a create_agent call now with a name, description and reusable "
                                       "instructions. For an update, use its preview ticket. Omit tools for chat, and use "
                                       "Read when the job opens a workspace file. Inputs are supplied when the role is "
                                       "used. Follow explicit requests to preview or wait. Ask only about a decision "
                                       "needed to define the role itself.")
                continue
            text = reply["content"] = creation.reply(text)
        selected_edit = writer and writer.patch_keys is not None and not writer.saved and not writer.correction
        if writer and not calls and (selected_edit or writer.unsupported_claim(text) or writer.redundant_confirmation(text)):
            if not writer.correction and step + 1 < limit and "save_request_checklist" in tool_names:
                if not writer.fields and writer.redundant_confirmation(text):
                    record = next(iter(writer.snapshots.values()))
                    if writer.open_read_record(record):
                        writer.offer_form(tools.entries["save_request_checklist"])
                        if config.tool_mode == "json":
                            schema_prompt = "\nTools:\n" + json.dumps(tools.schemas())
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
            text = reply["content"] = writer.reply()
            reply["_request_downloads"] = [record["download_url"] for record in writer.saved.values()]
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
        # Local display metadata; wire_messages removes it from subsequent requests.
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
            return
        for call in calls:
            name = call["function"]["name"]
            raw = call["function"]["arguments"]
            args = None
            try:
                try:
                    args = json.loads(raw)
                except (ValueError, TypeError) as exc:
                    raise HarnessError("invalid_tool_arguments", "Tool arguments are not valid JSON.", "tool") from exc
                entry = tools.validate(name, args)
                await emit("tool_requested", {"call_id":call["id"],"name":name,"arguments":args})
                kind = entry["kind"]
                needs = kind in {"deployment", "mcp_write"} or (execution.approval_mode == "all" and kind != "read")
                if execution.approval_mode == "execution" and kind in {"execute", "preauthorized_deployment"}:
                    needs = not (execution_allowed and execution_allowed())
                if needs and not await approve(call["id"], name, args):
                    raise HarnessError("approval_denied", "The user declined this operation. Do not retry it without new authorization.", "tool")
                if kind == "preauthorized_deployment" and not needs:
                    await run_worker(entry["authorize_preconfigured"], args, run_id, call["id"])
                # Persist the start event before touching the filesystem/process.
                await emit("tool_started", {"call_id":call["id"],"name":name})
                result = await tools.call(name, args)
                output = {"ok":True,"result":result}
            except HarnessError as exc:
                output = {"ok":False,"error":exc.as_dict()}
            except (OSError, ValueError, TypeError):
                output = {"ok":False,"error":{"code":"tool_failed","stage":"tool",
                    "message":"Local operation failed. Check paths, permissions and arguments.","retryable":False}}
            messages.append({"role":"tool","tool_call_id":call["id"],
                             "content":json.dumps(output, ensure_ascii=False)})
            store.save_messages(session_id, messages)
            await emit("tool_result", {"call_id":call["id"],"name":name,**output})
            if creation:
                creation.observe(name, output)
            if writer and name == "save_request_checklist":
                writer.last_error = None if output["ok"] else output["error"]["message"]
            if not output["ok"] and output["error"]["code"] == "approval_denied":
                # A denial stops the run so the model cannot route around it using a different tool.
                raise HarnessError("approval_denied", "Operation declined; run stopped.", "approval")
            if not output["ok"] and output["error"]["code"] == "approval_timeout":
                raise HarnessError("approval_timeout", "Approval expired; run stopped.", "approval")
            if not output["ok"] and output["error"]["code"] == "mcp_outcome_unknown":
                raise HarnessError("mcp_outcome_unknown", output["error"]["message"], "mcp")
            if not output["ok"] and output["error"]["code"] in {"hub_execution_unknown", "hub_output_not_saved"}:
                raise HarnessError(output["error"]["code"], output["error"]["message"], "jupyterhub")
        if writer and (writer.failed or (writer.patch_keys is not None and writer.saved)):
            # The final receipt or recoverable draft is already known for this operation.
            await deliver_writer_outcome()
            return
    if writer and (writer.saved or writer.failed):
        await deliver_writer_outcome()
    raise HarnessError("step_limit", "Maximum model steps reached. Review results before continuing.", "runtime")

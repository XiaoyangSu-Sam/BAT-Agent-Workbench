import asyncio
import hashlib
import json
import time
from .compaction import WorkingContext, limit_error
from .context import system_prompt, json_action
from .model import ModelClient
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

    async def prepare(**retry):
        goal = goal_context() if callable(goal_context) else goal_context
        instruction = base_instruction + ("\n\n" + goal if goal else "") + schema_prompt
        return await context.prepare(messages, instruction, emit, **retry)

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
                    reply = await client.complete(view.wire, schemas, emit, tools=bool(schemas))
                    break
                except HarnessError as exc:
                    if exc.code != "model_context_overflow":
                        raise
                    if context_attempt:
                        raise limit_error() from exc
                    view = await prepare(rejection=exc, rejected_chars=view.characters)
                    await usage(view)
            outcome = "received"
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
        # Local display metadata; wire_messages removes it from subsequent requests.
        reply["_model_elapsed_ms"] = elapsed_ms
        for call in calls:
            if call["id"] in seen:
                raise HarnessError("duplicate_tool_call", "Provider reused a tool call id; execution stopped to avoid replay.", "model")
            seen.add(call["id"])
        messages.append(reply)
        store.save_messages(session_id, messages)
        if text:
            await emit("assistant", {"content":text})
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
            if not output["ok"] and output["error"]["code"] == "approval_denied":
                # A denial stops the run so the model cannot route around it using a different tool.
                raise HarnessError("approval_denied", "Operation declined; run stopped.", "approval")
            if not output["ok"] and output["error"]["code"] == "approval_timeout":
                raise HarnessError("approval_timeout", "Approval expired; run stopped.", "approval")
            if not output["ok"] and output["error"]["code"] == "mcp_outcome_unknown":
                raise HarnessError("mcp_outcome_unknown", output["error"]["message"], "mcp")
            if not output["ok"] and output["error"]["code"] in {"hub_execution_unknown", "hub_output_not_saved"}:
                raise HarnessError(output["error"]["code"], output["error"]["message"], "jupyterhub")
    raise HarnessError("step_limit", "Maximum model steps reached. Review results before continuing.", "runtime")

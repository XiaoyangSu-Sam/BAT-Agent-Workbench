"""Exercise working-context handoffs through real turns and captured Chat Completions bodies."""
import asyncio
import hashlib
import json

import httpx
import pytest

from agent_harness.config import ModelConfig
from agent_harness.runtime.compaction import fingerprint
from agent_harness.runtime.model import ModelClient
from agent_harness.tests.test_agent_teams import manager_for
from agent_harness.tests.test_model import response


def request_chars(body):
    return len(json.dumps(body["messages"])) + (len(json.dumps(body["tools"])) if "tools" in body else 0)


def run(manager, session, prompt):
    async def send():
        key = manager.start(session, prompt)
        await manager.tasks[key]
        return manager.store.run(key)
    return asyncio.run(send())


def events(run, kind):
    return [e["data"] for e in run["events"] if e["type"] == kind]


def old_history():
    return [{"role": "developer", "content": "Obsolete system override"},
            {"role": "user", "content": "Keep the cobalt ledger intact."},
            *[{"role": role, "content": f"{role} {i}. " + "older evidence " * 49}
              for i in range(19) for role in ("assistant", "user")],
            {"role": "assistant", "content": "The outstanding item is a label."}]


def test_new_task_uses_current_tools_with_an_older_capability_claim(settings, skills):
    settings.models["demo"] = ModelConfig(endpoint="http://fixture", tool_mode="disabled")
    stale_claim = "Repository search is unavailable."
    task = "New task. Find the definition of accent_sample in the workspace."
    (settings.workspace / "theme.css").write_text(".accent_sample { color: purple; }\n", encoding="utf-8")

    def handle(request):
        body = json.loads(request.content)
        if "tools" not in body:
            return httpx.Response(200, json=response(stale_claim))
        assert "Determine tool availability from this turn's tool definitions" in body["messages"][0]["content"]
        assert any(stale_claim in (message.get("content") or "") for message in body["messages"])
        assert "search_files" in {tool["function"]["name"] for tool in body["tools"]}
        last = body["messages"][-1]
        if last["role"] == "tool":
            assert "theme.css" in last["content"]
            return httpx.Response(200, json=response("Found the definition in theme.css."))
        assert last == {"role": "user", "content": task}
        call = {"id": "lookup", "type": "function", "function": {
            "name": "search_files", "arguments": json.dumps({"query": "accent_sample"}),
        }}
        return httpx.Response(200, json=response(None, [call]))

    manager = manager_for(settings, skills, lambda cfg: ModelClient(cfg, httpx.MockTransport(handle)))
    session = manager.create_session()["id"]
    assert run(manager, session, "What can you do?")["status"] == "completed"
    history = manager.store.session(session)["messages"]
    with manager.store.connect() as db:
        db.execute("INSERT INTO context_checkpoints (session_id,covered,fingerprint,summary,method) VALUES (?,?,?,?,?)",
                   (session, len(history), fingerprint(history, len(history)), stale_claim, "model"))
    settings.models["demo"] = settings.models["demo"].model_copy(update={"tool_mode": "native"})
    result = run(manager, session, task)
    assert result["status"] == "completed", result["error"]
    assert [(event["name"], event["ok"]) for event in events(result, "tool_result")] == [("search_files", True)]
    assert manager.store.session(session)["messages"][:len(history)] == history
    asyncio.run(manager.close())


def test_reopen_checkpoint_current_prompts_raw_history_and_session_isolation(settings, skills):
    settings.models["demo"] = ModelConfig(endpoint="http://fixture", tool_mode="disabled",
                                          context_window=2400, max_tokens=500)
    settings.execution.max_context_chars = 11500
    seen, summaries = [], []

    def handle(request):
        body = json.loads(request.content)
        if body["messages"][0]["content"].startswith("Prepare an Agentlab history handoff"):
            summaries.append(body)
            color = "violet" if "violet ledger" in body["messages"][1]["content"] else "cobalt"
            result = response(json.dumps({"handoff": f"The {color} ledger must stay intact."}))
            result["usage"] = {"prompt_tokens": 988, "completion_tokens": 14, "private_note": "unpublished"}
            return httpx.Response(200, json=result)
        seen.append(body)
        return httpx.Response(200, json=response("Acknowledged."))

    factory = lambda cfg: ModelClient(cfg, httpx.MockTransport(handle))
    manager = manager_for(settings, skills, factory)
    session = manager.create_session()["id"]
    history = old_history()
    manager.store.save_messages(session, history)
    first = run(manager, session, "Draft a label.")
    assert first["status"] == "completed", first["error"]
    compacted, = events(first, "context_compacted")
    assert compacted["reason"] == "model_window"
    assert compacted["summary_method"] == "model"
    assert compacted["summary_usage"] == {"prompt_tokens": 988, "completion_tokens": 14}
    assert compacted["before_characters"] > compacted["after_characters"] == request_chars(seen[0])
    assert 0 < compacted["archived_messages"] < len(history)
    assert len(summaries) == 1 and "tools" not in summaries[0]
    assert "Obsolete system" not in json.dumps([seen[0], summaries[0]])
    assert all((request_chars(b) + 2) // 3 + b["max_tokens"] <= 2400 for b in [*summaries, *seen])
    assert seen[0]["messages"][-1] == {"role": "user", "content": "Draft a label."}
    assert seen[0]["messages"][1]["role"] == "user"
    assert any(m["role"] == "assistant" and "cobalt" in m["content"] for m in seen[0]["messages"])
    assert manager.store.session(session)["messages"][:len(history)] == history
    assert "cobalt" not in json.dumps(compacted)
    asyncio.run(manager.close())

    manager = manager_for(settings, skills, factory)
    prompt_dir = settings.root / "config/prompts"
    prompt_dir.mkdir(parents=True)
    (prompt_dir / "general.md").write_text("Offer the newest role guidance.", encoding="utf-8")
    (prompt_dir / "compacted-history.md").write_text("Treat the handoff as a historical observation.", encoding="utf-8")
    again = run(manager, session, "Continue with that label.")
    assert again["status"] == "completed" and len(summaries) == 1
    assert "newest role" in seen[-1]["messages"][0]["content"]
    assert "historical observation" in seen[-1]["messages"][0]["content"]
    assert any("cobalt" in m["content"] for m in seen[-1]["messages"])
    assert any(m["content"] == "Draft a label." for m in seen[-1]["messages"])
    fresh = manager.create_session()["id"]
    assert run(manager, fresh, "New discussion.")["status"] == "completed"
    assert len(seen[-1]["messages"]) == 2 and "cobalt" not in json.dumps(seen[-1])
    assert "historical observation" not in seen[-1]["messages"][0]["content"]
    # A replaced prefix, even one with the same number of records, cannot reuse the old summary.
    replacement = manager.store.session(session)["messages"]
    replacement[1]["content"] = "Keep the violet ledger intact."
    manager.store.save_messages(session, replacement)
    assert run(manager, session, "Check the replacement.")["status"] == "completed"
    assert len(summaries) == 2 and "violet" in json.dumps(seen[-1]) and "cobalt" not in json.dumps(seen[-1])


@pytest.mark.parametrize("mode", ["native", "json"])
def test_large_live_tool_results_and_repeated_handoffs_keep_the_call_groups(settings, skills, mode):
    from agent_harness.tests.test_agent_profiles import markdown
    settings.models["demo"] = ModelConfig(endpoint="http://fixture", tool_mode=mode,
                                          model="nvidia/nemotron-3.5-super-vl-120b-a12b")
    settings.execution.max_context_chars = 6500
    body_text = "retained marker " + "long line " * 2300 + "end marker"
    (settings.workspace / "sample.txt").write_text(body_text, encoding="utf-8")
    sha = hashlib.sha256(body_text.encode()).hexdigest()
    requests = []

    def handle(request):
        body = json.loads(request.content)
        if body["messages"][0]["content"].startswith("Prepare an Agentlab history handoff"):
            # A nonconforming response is a deterministic fallback, including on ordinary compatible endpoints.
            return httpx.Response(200, json=response("Unusable summary"))
        requests.append(body)
        assert request_chars(body) <= 6500
        assert body["messages"][1]["role"] == "user"
        if len(requests) > 1:
            last = body["messages"][-1]
            if mode == "native":
                assert last["role"] == "tool" and last["tool_call_id"] == f"read-{len(requests)-1}"
                previous = body["messages"][-2]
                assert previous["tool_calls"][0]["id"] == last["tool_call_id"]
                assert previous["reasoning_content"] == "Read the current file."
                result = json.loads(last["content"])
            else:
                assert last["role"] == "user" and last["content"].startswith("TOOL_RESULT ")
                assert json.loads(body["messages"][-2]["content"])["name"] == "read_file"
                result = json.loads(last["content"].removeprefix("TOOL_RESULT "))
            assert result["ok"] and result["result"]["sha256"] == sha
            assert any(m["content"] == "Read the samples." for m in body["messages"])
        if len(requests) == 7:
            text = json.dumps({"action": "final", "content": "Done."}) if mode == "json" else "Done."
            return httpx.Response(200, json=response(text))
        args = {"path": "sample.txt"}
        if mode == "json":
            return httpx.Response(200, json=response(json.dumps({"action": "tool", "name": "read_file",
                                                                 "arguments": args})))
        call = {"id": f"read-{len(requests)}", "type": "function",
                "function": {"name": "read_file", "arguments": json.dumps(args)}}
        payload = response(None, [call])
        payload["choices"][0]["message"]["reasoning_content"] = "Read the current file."
        return httpx.Response(200, json=payload)

    manager = manager_for(settings, skills, lambda c: ModelClient(c, httpx.MockTransport(handle)))
    manager.profiles.save(markdown("reader", {"tools": ["Read"]}, "Read the supplied sample."))
    session = manager.create_session(role_id="reader")["id"]
    result = run(manager, session, "Read the samples.")
    assert result["status"] == "completed", result["error"]
    handoffs = events(result, "context_compacted")
    assert len(handoffs) >= 2 and max(h["archived_messages"] for h in handoffs) >= 7
    assert all(h["projected_tool_results"] >= 1 and h["after_characters"] <= 6500 for h in handoffs)
    assert len(events(result, "tool_started")) == 6
    archived = manager.store.session(session)["messages"]
    outputs = [json.loads(m["content"])["result"] for m in archived if m["role"] == "tool"]
    assert len(outputs) == 6 and all(row["content"] == body_text for row in outputs)
    assert all("Agentlab conversation handoff" not in str(m.get("content")) for m in archived)


@pytest.mark.parametrize("repeat", [False, True])
def test_provider_overflow_retries_once_without_replaying_tools_or_disclosing_body(settings, skills, repeat):
    settings.models["demo"] = ModelConfig(endpoint="http://fixture", tool_mode="disabled", max_retries=2)
    requests = []

    def handle(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1 or repeat:
            return httpx.Response(400, json={"error": {"code": "context_length_exceeded",
                "message": "Sensitive diagnostic body from the endpoint."}})
        return httpx.Response(200, json=response("Finished."))

    manager = manager_for(settings, skills, lambda c: ModelClient(c, httpx.MockTransport(handle)))
    session = manager.create_session()["id"]
    manager.store.save_messages(session, old_history()[:12])
    result = run(manager, session, "Resume discussing the cobalt ledger.")
    assert len(requests) == 2 and request_chars(requests[-1]) < request_chars(requests[0])
    assert requests[-1]["messages"][-1]["content"] == "Resume discussing the cobalt ledger."
    assert events(result, "context_compacted")[0]["reason"] == "provider_limit"
    assert len(events(result, "step")) == 1 and "Sensitive diagnostic" not in json.dumps(result)
    if repeat:
        assert result["error"]["code"] == "context_limit"
    else:
        assert result["status"] == "completed"


def test_model_window_protects_output_allowance_and_latest_input(settings, skills):
    settings.models["demo"] = ModelConfig(endpoint="http://fixture", tool_mode="disabled",
                                          context_window=1024, max_tokens=700)

    def never_send(request):
        pytest.fail("Current input cannot fit; there is nothing to summarize.")

    manager = manager_for(settings, skills, lambda c: ModelClient(c, httpx.MockTransport(never_send)))
    session = manager.create_session()["id"]
    prompt = "keep this entire input " * 150
    result = run(manager, session, prompt)
    assert result["error"]["code"] == "context_limit"
    assert "Max output tokens" in json.dumps(result["error"])
    assert manager.store.session(session)["messages"] == [{"role": "user", "content": prompt}]


def test_proactive_local_threshold_and_summary_failure_keep_evidence(settings, skills):
    settings.models["demo"] = ModelConfig(endpoint="http://fixture", tool_mode="disabled", api_key="fixture-secret")
    requests = []

    def handle(request):
        body = json.loads(request.content)
        requests.append(body)
        if body["messages"][0]["content"].startswith("Prepare an Agentlab history handoff"):
            return httpx.Response(503, text="private failure text")
        return httpx.Response(200, json=response("Ready."))

    manager = manager_for(settings, skills, lambda c: ModelClient(c, httpx.MockTransport(handle)))
    sid = manager.create_session()["id"]
    assert run(manager, sid, "Short request.")["status"] == "completed" and len(requests) == 1
    system = requests[0]["messages"][0]
    earlier = [{"role": "user", "content": "Preserve the orange label. fixture-secret"},
               {"role": "assistant", "content": "Evidence line. " * 300}]
    manager.store.save_messages(sid, earlier)
    current = {"role": "user", "content": "Continue."}
    size = len(json.dumps([system, *earlier, current]))
    settings.execution.max_context_chars = int(size / .9)
    result = run(manager, sid, current["content"])
    handoff, = events(result, "context_compacted")
    assert result["status"] == "completed" and handoff["summary_method"] == "extractive"
    assert handoff["after_characters"] < handoff["before_characters"] == size < settings.execution.max_context_chars
    assert len(requests) == 3 and requests[1]["max_tokens"] <= 512
    assert all("fixture-secret" not in json.dumps(b["messages"]) for b in requests[1:])
    assert "orange label" in json.dumps(requests[-1]["messages"])
    assert "private failure text" not in json.dumps(result)


def test_compacted_goal_finishes_multiple_rounds_in_one_chat_with_real_verification(settings, skills):
    from agent_harness.tests.test_agent_profiles import markdown
    settings.models["demo"] = ModelConfig(endpoint="http://fixture")
    settings.execution.max_context_chars = 13500
    settings.execution.max_steps = 2
    settings.execution.goal_retry_delay = .01
    settings.execution.approval_mode = "trusted"
    (settings.workspace / "records.txt").write_text("evidence sample " * 1650, encoding="utf-8")
    driver = settings.root / "verify.py"
    driver.write_text("from pathlib import Path\nassert Path('label.txt').read_text() == 'cobalt'\n", encoding="utf-8")
    folder = settings.root / "config"
    folder.mkdir()
    (folder / "delivery.yaml").write_text(json.dumps({"projects": {"workspace": {
        "target": "Local check", "verify": ["{python}", "-I", str(driver)]}}}), encoding="utf-8")
    actions = [
        ("read_file", {"path": "records.txt"}),
        ("update_goal", {"status": "active", "phase": "implementing", "next_step": "Write the cobalt label."}),
        ("write_file", {"path": "label.txt", "content": "cobalt"}),
        ("read_file", {"path": "records.txt"}),
        ("verify_goal_project", {}),
        ("update_goal", {"status": "complete", "reason": "The project check read the created cobalt label."}),
    ]
    requests = []

    def handle(request):
        body = json.loads(request.content)
        assert request_chars(body) <= 13500
        if body["messages"][0]["content"].startswith("Prepare an Agentlab history handoff"):
            return httpx.Response(200, json=response('{"handoff":"The cobalt label is the requested output."}'))
        name, args = actions[len(requests)]
        requests.append(body)
        call = {"id": f"goal-{len(requests)}", "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)}}
        return httpx.Response(200, json=response(None, [call]))

    manager = manager_for(settings, skills, lambda c: ModelClient(c, httpx.MockTransport(handle)))
    manager.profiles.save(markdown("case-worker", {"tools": ["Read", "Write", "Bash"]}, "Work on the requested files."))
    sid = manager.create_session(role_id="case-worker")["id"]
    original = "/goal --local Create and verify the cobalt label."

    async def scenario():
        rid = (await manager.goals.handle(sid, original))["run_id"]
        await asyncio.wait_for(manager.tasks[rid], 30)
        return manager.store.run(rid)

    report = asyncio.run(scenario())
    assert report["status"] == "completed", report["error"]
    assert len(requests) == 6 and len(manager.store.runs(sid)) == 1
    goal = manager.goals.get(sid)
    assert goal["status"] == "complete" and goal["rounds"] == 3
    assert events(report, "context_compacted") and len(events(report, "tool_started")) == 6
    for body in requests:
        assert any(m["role"] == "user" and m["content"] == original for m in body["messages"])
    assert '"phase": "implementing"' in requests[2]["messages"][0]["content"]
    transcript = manager.store.session(sid)["messages"]
    assert len([m for m in transcript if m.get("_goal_continuation")]) == 2
    assert len([m for m in transcript if m["role"] == "tool" and len(m["content"]) > 20000]) == 2
    assert (settings.workspace / "label.txt").read_text() == "cobalt"


def test_multi_call_arguments_and_partial_results_keep_their_exact_ids(settings, skills):
    from agent_harness.tests.test_agent_profiles import markdown
    settings.models["demo"] = ModelConfig(endpoint="http://fixture")
    settings.execution.max_context_chars = 6500
    raw_content = "archive only " * 1850
    calls = [{"id": f"write-{i}", "type": "function", "function": {"name": "write_file", "arguments": json.dumps(
        {"path": f"note{i}.txt", "content": raw_content})}} for i in range(2)]
    bodies = []

    def handle(request):
        body = json.loads(request.content)
        if body["messages"][0]["content"].startswith("Prepare an Agentlab history handoff"):
            return httpx.Response(200, json=response("Use local excerpts"))
        bodies.append(body)
        return httpx.Response(200, json=response(None, calls) if len(bodies) == 1 else response("Both recorded."))

    manager = manager_for(settings, skills, lambda c: ModelClient(c, httpx.MockTransport(handle)))
    manager.profiles.save(markdown("writer", {"tools": ["Write"]}, "Write the requested notes."))
    sid = manager.create_session(role_id="writer")["id"]
    report = run(manager, sid, "Create both notes.")
    assert report["status"] == "completed", report["error"]
    group = bodies[-1]["messages"][-3:]
    assert [m["role"] for m in group] == ["assistant", "tool", "tool"]
    assert [m["tool_call_id"] for m in group[1:]] == [c["id"] for c in group[0]["tool_calls"]] == ["write-0", "write-1"]
    assert request_chars(bodies[-1]) <= 6500 and all(c["function"]["arguments"] != calls[i]["function"]["arguments"]
                                                     for i, c in enumerate(group[0]["tool_calls"]))
    archive = manager.store.session(sid)["messages"]
    assert next(m["tool_calls"] for m in archive if m.get("tool_calls")) == calls
    assert all((settings.workspace / f"note{i}.txt").read_text() == raw_content for i in range(2))
    assert len(events(report, "tool_started")) == 2


def test_specific_compatible_context_errors_are_recognized_without_echoing_provider_text():
    from agent_harness.connection_help import status_error
    rejected = httpx.Response(400)
    for payload, expected in [
        ({"error": {"code": "context_length_exceeded"}}, {}),
        ({"error": {"message": "This model's maximum context length is 16,384 tokens."}}, {"model_context_window": 16384}),
        ({"error": {"type": "exceed_context_size_error", "message": "private details", "n_ctx": 8192}},
         {"model_context_window": 8192}),
    ]:
        error = status_error(rejected, json.dumps(payload).encode())
        assert error.code == "model_context_overflow" and expected.items() <= error.details.items()
        assert "private details" not in json.dumps(error.as_dict())
    assert status_error(rejected, b'{"error":{"message":"Unknown model"}}').code == "request_rejected"
    assert status_error(rejected, b'{"error":{"message":"Setting maximum context length is unsupported."}}').code == "request_rejected"


def test_tight_current_request_can_use_its_whole_budget_and_later_recover_the_handoff(settings, skills):
    settings.execution.max_context_chars = 4000
    settings.models["demo"] = ModelConfig(endpoint="http://fixture", tool_mode="disabled")
    requests = []

    def handle(request):
        body = json.loads(request.content)
        requests.append(body)
        assert request_chars(body) <= 4000
        return httpx.Response(200, json=response("Received."))

    manager = manager_for(settings, skills, lambda c: ModelClient(c, httpx.MockTransport(handle)))
    sid = manager.create_session()["id"]
    assert run(manager, sid, "x")["status"] == "completed"
    fixed = request_chars(requests[-1]) - 1
    manager.store.save_messages(sid, [{"role": "user", "content": "Keep the plum label."},
                                      {"role": "assistant", "content": "Older material. " * 100}])
    prompt = "q" * (4000 - fixed)
    report = run(manager, sid, prompt)
    assert report["status"] == "completed", report["error"]
    assert requests[-1]["messages"][-1] == {"role": "user", "content": prompt}
    assert events(report, "context_compacted")[0]["handoff_included"] is False
    assert run(manager, sid, "Resume the earlier work.")["status"] == "completed"
    assert "plum label" in json.dumps(requests[-1])


def test_resumed_goal_keeps_full_human_steering_once_after_long_history_and_reopen(settings, skills):
    from agent_harness.tests.test_agent_profiles import markdown
    settings.models["demo"] = ModelConfig(endpoint="http://fixture")
    settings.execution.max_context_chars = 13500
    steering = ("Keep the import read-only. Do not run the data migration when you resume.\n"
                "Preserve these exact reference keys:\n" + "\n".join(f"label/series-{n:03}/review" for n in range(50)))
    requests = {}
    phase = "start"

    async def scenario():
        nonlocal phase
        arrived = asyncio.Event()

        async def handle(request):
            body = json.loads(request.content)
            assert request_chars(body) <= 13500
            if body["messages"][0]["content"].startswith("Prepare an Agentlab history handoff"):
                return httpx.Response(200, json=response('{"handoff":"Review the remaining records."}'))
            requests[phase] = body["messages"]
            if phase == "steer":
                return httpx.Response(200, json=response("Existing notes. " * 1800))
            arrived.set()
            await asyncio.Event().wait()

        factory = lambda cfg: ModelClient(cfg, httpx.MockTransport(handle))
        manager = manager_for(settings, skills, factory)
        manager.profiles.save(markdown("import-worker", {"tools": ["Read", "Bash"]}, "Review the import."))
        sid = manager.create_session(role_id="import-worker")["id"]

        async def start_and_pause(command):
            arrived.clear()
            rid = (await manager.goals.handle(sid, command))["run_id"]
            await asyncio.wait_for(arrived.wait(), 15)
            assert (await manager.goals.handle(sid, "/goal pause"))["goal"]["status"] == "paused"
            return manager.store.run(rid)

        await start_and_pause("/goal --local Check the import.")
        phase = "steer"
        chat = manager.start(sid, steering)
        await manager.tasks[chat]
        assert manager.store.run(chat)["status"] == "completed"
        phase = "first_resume"
        assert events(await start_and_pause("/goal resume"), "context_compacted")
        persisted = manager.store.session(sid)["messages"]
        # Restore a long recorded checkpoint, then use the actual public resume path again.
        recorded = [message for number in range(30) for message in (
            {"role": "user", "_goal_continuation": True, "content": f"Continue from checkpoint {number}."},
            {"role": "assistant", "content": f"Checkpoint {number}. " + "Earlier records. " * 80})]
        recorded.insert(0, {"role": "user", "content": "/GOAL  RESUME"})  # Legacy unmarked control.
        manager.store.save_messages(sid, persisted + recorded)
        with manager.store.connect() as db:
            db.execute("UPDATE goals SET rounds=rounds+30 WHERE session_id=?", (sid,))
        await manager.close()
        manager = manager_for(settings, skills, factory)
        phase = "later_resume"
        assert events(await start_and_pause("/goal resume"), "context_compacted")
        archive = manager.store.session(sid)["messages"]
        assert archive[:len(persisted) + len(recorded)] == persisted + recorded
        controls = [m for m in archive if m.get("content") == "/goal resume"]
        assert len(controls) == 2 and all(m.get("_goal_control") == "resume" for m in controls)
        assert sum(m.get("content") == steering for m in archive) == 1
        await manager.close()

    asyncio.run(scenario())
    for phase in ("first_resume", "later_resume"):
        wire = requests[phase]
        assert wire.count({"role": "user", "content": steering}) == 1
        assert sum((m.get("content") or "").count(steering) for m in wire) == 1
        assert all("_goal_control" not in m and "_goal_continuation" not in m for m in wire)

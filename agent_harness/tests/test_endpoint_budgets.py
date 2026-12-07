"""Compare the request reservation shown by a real turn with its Chat Completions body."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json

import httpx
import pytest
from pydantic import ValidationError

from agent_harness.config import ModelConfig, Settings
from agent_harness.errors import HarnessError
from agent_harness.runtime.model import ModelClient, validate_reply
from agent_harness.tests.test_agent_teams import manager_for
from agent_harness.tests.test_context_compaction import events, request_chars, run
from agent_harness.tests.test_model import quiet, response


def connection(**changes):
    deployment = {
        "endpoint": "http://fixture/v1/chat/completions", "model": "fixture-model",
        "checked_at": "2026-12-04T00:00:00Z", "context_window": 32000, "max_output_tokens": 8000,
        "supported_parameters": ["max_completion_tokens"],
    }
    deployment.update(changes.pop("evidence", {}))
    return ModelConfig(endpoint="http://fixture", model="fixture-model", capabilities=deployment,
                       **{"auto_output": True, "tool_mode": "disabled", **changes})


def start_chat(settings, skills, config, handle):
    settings.models["demo"] = settings.bind_capabilities(config.model_copy(deep=True), config.capabilities)
    manager = manager_for(settings, skills, lambda c: ModelClient(c, httpx.MockTransport(handle)))
    return manager, manager.create_session()["id"]


@pytest.mark.parametrize(("changes", "expected"), [
    ({}, 8000),
    ({"auto_output": False, "max_tokens": 512}, 512),
    ({"auto_output": False, "max_tokens": 200000, "evidence": {"enforced_output_limit": 6000}}, 6000),
    ({"evidence": {"max_output_tokens": None}}, 4096),
    ({"evidence": {"context_window": None, "max_output_tokens": 240000}}, 240000),
])
def test_request_budget_and_deployment_length_parameter(settings, skills, changes, expected):
    config = connection(**changes)
    original = config.model_dump()
    bodies = []

    def handle(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=response("Ready."))

    manager, session = start_chat(settings, skills, config, handle)
    report = run(manager, session, "Write a response.")
    assert report["status"] == "completed", report["error"]
    body, = bodies
    observed, = events(report, "context_usage")
    assert observed["reserved_output_tokens"] == body["max_completion_tokens"] == expected
    assert observed.get("output_parameter") == "max_completion_tokens"
    assert observed["model_context_window"] == original["capabilities"]["context_window"]
    assert "max_tokens" not in body and "temperature" not in body
    assert config.model_dump() == original


def test_budget_fits_retained_history_and_native_schemas(settings, skills):
    config = connection(tool_mode="native", context_window=16000,
                        evidence={"max_output_tokens": 32000, "supported_parameters": ["max_tokens", "tools"]})
    received = []

    def handle(request):
        received.append(json.loads(request.content))
        return httpx.Response(200, json=response("Ready."))

    manager, session = start_chat(settings, skills, config, handle)
    # Size the history against the current native catalog, leaving about 1,000 output tokens.
    probe = run(manager, manager.create_session()["id"], "Continue.")
    assert probe["status"] == "completed", probe["error"]
    baseline = request_chars(received.pop())
    history = [{"role": "user", "content": "Keep the orchard name."},
               {"role": "assistant", "content": "An earlier observation. "}]
    history[1]["content"] += "x" * (45000 - baseline - len(json.dumps(history)))
    manager.store.save_messages(session, history)
    report = run(manager, session, "Continue.")
    assert report["status"] == "completed", report["error"]
    assert not events(report, "context_compacted")
    body, = received
    observed, = events(report, "context_usage")
    assert body["tools"] and history[1] in body["messages"]
    assert observed["characters"] == request_chars(body)
    assert observed["model_context_window"] == 16000
    assert 512 < body["max_tokens"] < 1100
    assert body["max_tokens"] == observed["reserved_output_tokens"] == 16000 - observed["estimated_prompt_tokens"]


def test_mismatched_model_or_route_ignores_old_limits_and_parameter_list():
    for config in (connection(evidence={"model": "previous"}), connection(endpoint_mode="exact")):
        sent = []

        def handle(request):
            sent.append(json.loads(request.content))
            return httpx.Response(200, json=response())

        asyncio.run(ModelClient(config, httpx.MockTransport(handle)).complete([], [], quiet))
        assert sent[0]["max_tokens"] == 4096 and "temperature" in sent[0]
        assert "max_completion_tokens" not in sent[0]


@pytest.mark.parametrize(("changed", "ready"), [
    ({"model": "new-model"}, True), ({"endpoint": "http://other"}, True), ({"endpoint": "unfinished"}, False),
])
def test_reopened_settings_hide_evidence_after_manual_yaml_edits(settings, changed, ready):
    folder = settings.root / "config"
    folder.mkdir()
    path = folder / "model.yaml"
    cfg = connection()
    saved = settings.bind_capabilities(cfg, cfg.capabilities).model_dump()
    path.write_text(json.dumps(saved), encoding="utf-8")
    settings.reload()
    assert settings.public()["models"][0]["capabilities"]["max_output_tokens"] == 8000
    path.write_text(json.dumps({**saved, **changed}), encoding="utf-8")
    settings.reload()
    entry, = settings.public()["models"]
    assert entry["capabilities"] is None
    assert entry["ready"] is ready


def test_saved_evidence_tracks_resolved_credential_on_rotation_and_restart(settings, monkeypatch):
    cfg = connection(api_key="$FIXTURE_CREDENTIAL")
    monkeypatch.setenv("FIXTURE_CREDENTIAL", "first-fixture")
    settings.bind_capabilities(cfg, cfg.capabilities)
    folder = settings.root / "config"
    folder.mkdir()
    stored = cfg.model_dump()
    path = folder / "model.yaml"
    path.write_text(json.dumps(stored), encoding="utf-8")
    tag = stored["capability_binding"]
    assert tag and "first-fixture" not in path.read_text(encoding="utf-8")
    assert hashlib.sha256(b"first-fixture").hexdigest() not in tag
    settings = Settings(settings.root)
    assert settings.model().output_ceiling() == 8000
    public = settings.public()["models"][0]
    assert public["capabilities"] and "capability_binding" not in public and tag not in json.dumps(public)
    monkeypatch.setenv("FIXTURE_CREDENTIAL", "second-fixture")
    assert settings.model().capabilities is None
    assert Settings(settings.root).public()["models"][0]["capabilities"] is None
    settings.bind_capabilities(cfg, cfg.capabilities)
    assert cfg.capability_binding != tag
    monkeypatch.delenv("FIXTURE_CREDENTIAL")
    assert Settings(settings.root).model().capabilities is None


def test_unbound_yaml_cannot_activate_tenant_evidence_or_create_key_on_read(settings):
    folder = settings.root / "config"
    folder.mkdir()
    (folder / "model.yaml").write_text(json.dumps(connection().model_dump()), encoding="utf-8")
    reopened = Settings(settings.root)
    assert reopened.model().capabilities is None
    assert reopened.public()["models"][0]["capabilities"] is None
    assert not reopened.state_dir.exists()


def test_concurrent_first_checks_share_one_key_and_copying_yaml_does_not_copy_trust(settings):
    def bind(_):
        candidate = connection()
        return settings.bind_capabilities(candidate, candidate.capabilities)

    with ThreadPoolExecutor(max_workers=4) as pool:
        bound = list(pool.map(bind, range(12)))
    assert len({candidate.capability_binding for candidate in bound}) == 1
    assert len(list(settings.state_dir.iterdir())) == 1
    folder = settings.root / "config"
    folder.mkdir()
    data = bound[0].model_dump()
    (folder / "model.yaml").write_text(json.dumps(data), encoding="utf-8")
    assert Settings(settings.root).model().capabilities is not None
    data["trust_env"] = False
    (folder / "model.yaml").write_text(json.dumps(data), encoding="utf-8")
    assert Settings(settings.root).model().capabilities is None
    other_root = settings.root / "another-installation"
    other_folder = other_root / "config"
    other_folder.mkdir(parents=True)
    (other_folder / "model.yaml").write_text(json.dumps(bound[0].model_dump()), encoding="utf-8")
    assert Settings(other_root).model().capabilities is None
    assert not (other_root / ".harness").exists()


def test_native_chat_with_explicitly_unsupported_tools_has_no_tool_surface_or_side_effect(settings, skills):
    cfg = connection(tool_mode="native", evidence={"supported_parameters": ["max_tokens"]})
    bodies = []
    call = {"type": "function", "id": "unoffered", "function": {"name": "write_file",
            "arguments": json.dumps({"path": "unsupported.txt", "content": "unoffered"})}}

    def handle(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=response(None, [call]))

    manager, session = start_chat(settings, skills, cfg, handle)
    manager.store.save_messages(session, [
        {"role": "user", "content": "Previous step"}, {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": call["id"], "content": "Earlier tool result."},
    ])
    report = run(manager, session, "Reply only.")
    body = bodies[0]
    assert "tools" not in body and "tool_choice" not in body
    assert all(m["role"] != "tool" and "tool_calls" not in m for m in body["messages"])
    assert events(report, "context_prepared")[0]["tool_count"] == 0
    assert report["error"]["code"] == "tools_disabled" and not events(report, "tool_started")
    assert not (settings.workspace / "unsupported.txt").exists()
    assert cfg.tool_mode == "native"


def test_explicit_json_tools_work_when_native_tools_are_unsupported(settings, skills):
    cfg = connection(tool_mode="json", evidence={"supported_parameters": ["max_tokens"]})
    (settings.workspace / "note.txt").write_text("Sample", encoding="utf-8")
    bodies = []

    def handle(request):
        body = json.loads(request.content)
        bodies.append(body)
        answer = ({"action": "tool", "name": "read_file", "arguments": {"path": "note.txt"}} if len(bodies) == 1
                  else {"action": "final", "content": "Read."})
        return httpx.Response(200, json=response(json.dumps(answer)))

    manager, session = start_chat(settings, skills, cfg, handle)
    report = run(manager, session, "Read note.txt")
    assert report["status"] == "completed"
    assert len(events(report, "tool_started")) == 1 and all("tools" not in body for body in bodies)
    assert bodies[-1]["messages"][-1]["content"].startswith("TOOL_RESULT ")


def test_native_diagnostic_cannot_claim_unsupported_tools_were_tested():
    cfg = connection(tool_mode="native", evidence={"supported_parameters": ["max_tokens"]})
    client = ModelClient(cfg, httpx.MockTransport(lambda request: pytest.fail("undeclared native tools sent")))
    from agent_harness.diagnostics import ECHO_PROBE
    with pytest.raises(HarnessError) as caught:
        asyncio.run(client.complete([], ECHO_PROBE, quiet))
    assert caught.value.code == "native_tools_unsupported"


def test_no_compatible_length_parameter_stops_a_bounded_request():
    cfg = connection(evidence={"supported_parameters": ["temperature"]})
    client = ModelClient(cfg, httpx.MockTransport(lambda _: pytest.fail("unbounded request sent")))
    with pytest.raises(HarnessError) as caught:
        asyncio.run(client.complete([], [], quiet))
    assert caught.value.code == "unsupported_output_parameter"


def test_ordinary_chat_reuses_partial_probe_evidence(settings, skills):
    cfg = connection(evidence={"supported_parameters": None,
                               "rejected_parameters": ["max_tokens", "temperature"],
                               "output_token_parameter": "max_completion_tokens"})
    bodies = []

    def handle(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=response())

    manager, session = start_chat(settings, skills, cfg, handle)
    assert run(manager, session, "Reply.")["status"] == "completed"
    assert bodies[0].get("max_completion_tokens") == 8000
    assert "max_tokens" not in bodies[0] and "temperature" not in bodies[0]


def test_summary_uses_operation_budget_and_effective_service_limit():
    bodies = []

    def handle(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=response())

    cfg = connection(evidence={"enforced_output_limit": 100})
    asyncio.run(ModelClient(cfg, httpx.MockTransport(handle)).summarize([], 512))
    assert bodies[0]["max_completion_tokens"] == 100 and "temperature" not in bodies[0]


def test_model_request_event_contains_actual_wire_allowance():
    sent, activity = [], []

    def handle(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=response())

    async def observe(kind, data):
        if kind == "model_request":
            activity.append(data)

    cfg = connection(context_window=1024)
    client = ModelClient(cfg, httpx.MockTransport(handle))
    asyncio.run(client.complete([{"role": "user", "content": "x" * 1200}], [], observe, output_budget=2000))
    assert 0 < sent[0]["max_completion_tokens"] < 1024
    assert activity[0].get("output_budget") == sent[0]["max_completion_tokens"]


@pytest.mark.parametrize("invalid", [True, 0, -2, 1.25, float("inf")])
def test_budgets_are_finite_positive_token_counts(invalid):
    with pytest.raises(ValidationError):
        ModelConfig(max_tokens=invalid)


def test_truncated_probe_exposes_only_reported_usage():
    data = response("Two words")
    data["choices"][0]["finish_reason"] = "length"
    data["usage"] = {"completion_tokens": 2}
    with pytest.raises(HarnessError) as caught:
        validate_reply(data)
    assert caught.value.details.get("generated_tokens") == 2


@pytest.mark.parametrize(("message", "limit", "next_step", "scope"), [
    ("max_tokens must be at most 192 for this prompt.", 192, 8000, "request"),
    ("max_tokens must be at most 4000.", 4000, 4000, "turn"),
])
def test_retry_scope_and_wire_reservation(settings, skills, message, limit, next_step, scope):
    from agent_harness.tests.test_agent_profiles import markdown

    cfg = connection(tool_mode="native", evidence={"context_window": None,
                                                   "supported_parameters": ["max_tokens", "tools"]})
    requests = []

    def handle(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            return httpx.Response(400, json={"error": {"message": message}})
        if len(requests) == 2:
            call = {"type": "function", "id": "read-once",
                    "function": {"name": "read_file", "arguments": '{"path":"note.txt"}'}}
            return httpx.Response(200, json=response(None, [call]))
        return httpx.Response(200, json=response("Finished."))

    manager, _ = start_chat(settings, skills, cfg, handle)
    manager.profiles.save(markdown("reader", {"tools": ["Read"]}, "Read the requested file."))
    session = manager.create_session(role_id="reader")["id"]
    (settings.workspace / "note.txt").write_text("Example", encoding="utf-8")
    report = run(manager, session, "Read note.txt.")
    assert report["status"] == "completed", report["error"]
    budgets = [body["max_tokens"] for body in requests]
    assert budgets == [8000, limit, next_step]
    assert [item["reserved_output_tokens"] for item in events(report, "context_usage")] == budgets
    adjusted, = events(report, "output_budget_adjusted")
    assert adjusted["scope"] == scope and adjusted["output_tokens"] == limit
    assert requests[0]["messages"] == requests[1]["messages"]
    assert len(events(report, "tool_started")) == 1
    assert cfg.capabilities.enforced_output_limit is None

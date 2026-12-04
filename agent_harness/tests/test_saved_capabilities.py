import pytest
from pydantic import ValidationError

from agent_harness.config import Settings
from agent_harness.errors import HarnessError
from agent_harness.model_settings import ModelInput, connection_config, save_model


def connection(**updates):
    fields = dict(id="test", endpoint="https://service.invalid/v1", model="test-model")
    return ModelInput(**(fields | updates))


def test_large_manual_budget_and_legacy_defaults(tmp_path):
    settings = Settings(tmp_path)
    save_model(settings, connection(max_tokens=262144))
    assert Settings(tmp_path).model("test").max_tokens == 262144
    assert Settings(tmp_path).model("test").auto_output is False
    assert connection(max_tokens="8192").max_tokens == 8192
    for bad in (0, -1, True, 1.5):
        with pytest.raises(ValidationError):
            connection(max_tokens=bad)


def test_report_saved_reopened_then_invalidated_by_different_target(tmp_path):
    from agent_harness.capabilities import EndpointCapabilities

    settings = Settings(tmp_path)
    target = connection(auto_output=True)
    evidence = EndpointCapabilities(endpoint=connection_config(target).url(), model=target.model,
                                    checked_at="2026-12-04T12:00:00Z", max_output_tokens=8192)
    save_model(settings, target, capabilities=evidence)
    settings = Settings(tmp_path)
    assert settings.model("test").auto_output
    assert settings.model("test").capabilities.max_output_tokens == 8192
    save_model(settings, connection(max_tokens=2048))
    assert settings.model("test").capabilities.max_output_tokens == 8192
    save_model(settings, connection(model="new-model"))
    assert Settings(tmp_path).model("test").capabilities is None


def test_saved_credential_bound_to_its_original_url(tmp_path):
    settings = Settings(tmp_path)
    save_model(settings, connection(auth_mode="session", session_api_key="fixture-token"))
    with pytest.raises(HarnessError):
        connection_config(connection(auth_mode="saved", endpoint="https://other.invalid/v1"), settings)


@pytest.mark.parametrize("visual,limit", [(False, 1024), (True, 2048)])
def test_synthetic_diagnostics_have_separate_output_budgets(visual, limit):
    import asyncio
    import json
    import httpx
    from agent_harness.config import ModelConfig
    from agent_harness.diagnostics import diagnose, diagnose_vision
    from agent_harness.runtime.model import ModelClient
    from agent_harness.capabilities import EndpointCapabilities

    cfg = ModelConfig(endpoint="https://fixture.invalid/v1", model="local", auto_output=True)
    cfg.capabilities = EndpointCapabilities(endpoint=cfg.url(), model="local", max_output_tokens=64000)
    budgets = []
    def respond(request):
        budgets.append(json.loads(request.content)["max_tokens"])
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "OK"}}]})
    check = diagnose_vision if visual else diagnose
    asyncio.run(check(cfg, lambda c: ModelClient(c, httpx.MockTransport(respond))))
    assert budgets and set(budgets) == {limit}
    assert cfg.auto_output and cfg.capabilities.max_output_tokens == 64000


@pytest.mark.parametrize(("message", "expected"), [
    ("max_tokens must be at most 2000.", 2000),
    ("max_tokens must be at most 2000 for this prompt.", None),
])
def test_chat_learning_survives_restart_only_for_deployment_limits(settings, skills, message, expected):
    import json
    import httpx
    from agent_harness.runtime.model import ModelClient
    from agent_harness.tests.test_agent_teams import manager_for
    from agent_harness.tests.test_context_compaction import run
    from agent_harness.tests.test_model import response

    budgets = []
    def handle(request):
        budgets.append(json.loads(request.content)["max_tokens"])
        if len(budgets) == 1:
            return httpx.Response(400, json={"error": {"message": message, "param": "max_tokens"}})
        return httpx.Response(200, json=response("Ready."))

    save_model(settings, connection(id="tested", auto_output=True, tool_mode="disabled"))
    save_model(settings, connection(id="other"))
    for instance in (settings, None):
        active = instance or Settings(settings.root)
        manager = manager_for(active, skills, lambda cfg: ModelClient(cfg, httpx.MockTransport(handle)))
        active.default_model = "tested"
        result = run(manager, manager.create_session()["id"], "Hello")
        assert result["status"] == "completed", result["error"]
    assert budgets == [4096, 2000, expected or 4096]
    restarted = Settings(settings.root)
    assert restarted.default_model == "other"
    evidence = restarted.model("tested").active_capabilities()
    assert (evidence.enforced_output_limit if evidence else None) == expected
    if expected:
        assert evidence.enforced_at


def test_old_receipt_cannot_overwrite_newer_chat_limit_or_cross_targets(tmp_path):
    from agent_harness.capabilities import EndpointCapabilities
    from agent_harness.model_settings import remember_enforced_output

    settings = Settings(tmp_path)
    target = connection(auto_output=True)
    old = EndpointCapabilities(endpoint=connection_config(target).url(), model=target.model)
    save_model(settings, target, capabilities=old)
    snapshot = settings.model()
    remember_enforced_output(settings, target.id, snapshot, 1500)
    save_model(settings, target, capabilities=old)
    assert Settings(tmp_path).model().active_capabilities().enforced_output_limit == 1500
    save_model(settings, connection(model="next"))
    remember_enforced_output(settings, target.id, snapshot, 500)
    assert Settings(tmp_path).model().active_capabilities() is None

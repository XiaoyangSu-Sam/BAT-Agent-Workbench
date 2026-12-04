import asyncio
import json

import httpx
import pytest

from agent_harness.connection_help import status_error
from agent_harness.runtime.model import ModelClient
from agent_harness.tests.test_workbench import client_for


DRAFT = {"id": "local", "endpoint": "https://fixture.invalid/tenant/v1", "model": "m",
         "auth_mode": "session", "session_api_key": "fixture-private-key"}
ROW = {"id": "m", "scope": "deployment", "context_length": 32000,
       "max_output_tokens": 16000, "supported_parameters": ["temperature", "max_completion_tokens"]}


def text_reply(tokens=2):
    return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}],
                                     "usage": {"completion_tokens": tokens}})


def service(handler):
    return lambda cfg: ModelClient(cfg, transport=httpx.MockTransport(handler))


def test_declared_fields_are_visible_even_if_service_has_no_bounded_chat_parameter(settings):
    def handle(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"data": [{**ROW, "supported_parameters": ["temperature"]}]})

    with client_for(settings.root, service(handle)) as client:
        response = client.post("/api/models/test", json=DRAFT)
        error = response.json()["error"]
        assert error["code"] == "unsupported_output_parameter"
        assert error["capabilities"]["supported_parameters"] == ["temperature"]
        assert error["capabilities"]["context_window"] == 32000
        assert error["capabilities"]["quick_probe"]["status"] == "unsupported"
        assert "fixture-private-key" not in response.text


def test_report_and_probe_use_same_route_and_bound_their_actual_allowances(settings):
    sent = []

    def handle(request):
        assert request.headers["authorization"] == "Bearer fixture-private-key"
        assert request.url.host == "fixture.invalid"
        if request.method == "GET":
            assert request.url.path == "/tenant/v1/models"
            return httpx.Response(200, json={"data": [{"id": "another", "max_output_tokens": 1}, ROW]})
        assert request.url.path == "/tenant/v1/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == "m" and "max_tokens" not in body and "tools" not in body
        assert body["messages"] == [{"role": "user", "content": "Reply with OK."}]
        sent.append(body["max_completion_tokens"])
        return text_reply()

    with client_for(settings.root, service(handle)) as client:
        checked = client.post("/api/models/test", json=DRAFT).json()
        cap = checked["capabilities"]
        assert cap["context_window"] == 32000 and cap["max_output_tokens"] == 16000
        assert cap["supported_parameters"] == ["temperature", "max_completion_tokens"]
        assert cap["quick_probe"]["generated"] == 2
        probe = client.post("/api/models/probe", json={"connection": DRAFT, "max_tokens": 8192,
                            "capability_check_id": checked["capability_check_id"]}).json()
        assert probe["probe"]["status"] == "accepted" and probe["probe"]["requested"] == 8192
        assert probe["probe"]["generated"] == 2 and probe["capabilities"]["enforced_output_limit"] is None
        assert probe["capabilities"]["max_output_tokens"] == 16000
        assert "fixture-private-key" not in json.dumps(probe)
        saved = client.post("/api/models", json={**DRAFT, "capability_check_id": probe["capability_check_id"]})
        assert saved.json()["models"][0]["capabilities"]["last_probe"]["generated"] == 2
    assert sent == [256, 8192]


@pytest.mark.parametrize("listing,expected", [
    ({"data": [{"id": "m"}]}, (None, None, None, None)),
    ({"data": [{"id": "m", "scope": "deployment", "max_output_tokens": True,
                "supported_parameters": ["max_tokens", "private metadata string"]}]}, (None, None, None, None)),
    ({"data": [{"id": "m", "context_length": 32000, "top_provider": {"max_completion_tokens": 16000},
                "supported_parameters": ["max_completion_tokens"]}]}, (None, None, 32000, 16000)),
    ({"data": [{"id": "m", "max_model_len": 200000}]}, (200000, None, None, None)),
    ({"data": [{"id": "m", "scope": "deployment", "max_output_tokens": 200000}]}, (None, 200000, None, None)),
    ({"data": [{"id": "other", "scope": "deployment", "max_output_tokens": 1234}]}, (None, None, None, None)),
    ({"data": [{**ROW, "route": "/other/chat/completions"}]}, (None, None, None, None)),
    ({"data": [ROW, ROW]}, (None, None, None, None)),
    ("invalid document", (None, None, None, None)),
])
def test_only_matching_unambiguous_deployment_declarations_constrain_chat(settings, listing, expected):
    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json=listing)
        return text_reply()
    with client_for(settings.root, service(handle)) as client:
        cap = client.post("/api/models/test", json=DRAFT).json()["capabilities"]
        assert tuple(cap[key] for key in ("context_window", "max_output_tokens", "catalog_context_window",
                                          "catalog_max_output_tokens")) == expected
        if expected[2]:
            assert cap["catalog_supported_parameters"] == ["max_completion_tokens"]
        assert cap["supported_parameters"] is None


def test_missing_listing_and_unavailable_custom_route_still_allow_short_chat(settings):
    calls = []

    def handle(request):
        calls.append((request.method, request.url.host))
        if request.method == "GET":
            return httpx.Response(302, headers={"location": "https://other.invalid/models"})
        return text_reply()
    with client_for(settings.root, service(handle)) as client:
        for draft in [DRAFT, {**DRAFT, "endpoint": "https://custom.invalid/request", "endpoint_mode": "exact"}]:
            cap = client.post("/api/models/test", json=draft).json()["capabilities"]
            assert cap["max_output_tokens"] is None and cap["supported_parameters"] is None
            assert cap["quick_probe"]["requested"] == 256
    assert calls == [("GET", "fixture.invalid"), ("POST", "fixture.invalid"), ("POST", "custom.invalid")]


@pytest.mark.parametrize("message,expected,limit", [
    ("max_tokens must be at most 8,000.", "output_limit_rejected", 8000),
    ("Invalid 'max_completion_tokens': integer too large. Expected a value <= 8192, but got 32768.",
     "output_limit_rejected", 8192),
    ("max_tokens is too large: 32768. This model supports at most 8192 completion tokens.", "output_limit_rejected", 8192),
    ("max_tokens must be at most 192 for this prompt.", "model_context_overflow", None),
    ("max_tokens must be at most 192 for the current request.", "model_context_overflow", None),
    ("max_tokens must be at most 192 given these messages.", "model_context_overflow", None),
    ("Maximum context length is 8192 tokens. max_tokens cannot exceed 100.", "model_context_overflow", None),
    ("Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead.",
     "output_parameter_unsupported", None),
    ("A request failed with 8192 tokens.", "request_rejected", None),
    ("max_tokens mismatch, trace 1234.", "request_rejected", None),
])
def test_global_output_ceiling_requires_an_explicit_named_limit(message, expected, limit):
    body = json.dumps({"error": {"message": message, "debug": "private upstream diagnostic"}}).encode()
    error = status_error(httpx.Response(400), body)
    assert error.code == expected and error.details.get("enforced_output_limit") == limit
    assert "private upstream" not in json.dumps(error.as_dict())


@pytest.mark.parametrize("new_result,expected_cap", [
    (httpx.Response(400, json={"error": {"message": "max_tokens cannot exceed 12000."}}), 12000),
    (text_reply(2), 8000),
    (text_reply(8100), None),
    (httpx.Response(503, text="private upstream details"), 8000),
])
def test_deliberate_recheck_and_older_receipts_use_latest_credible_enforcement(settings, new_result, expected_cap):
    outcomes = iter([text_reply(), text_reply(), httpx.Response(400, json={"error": {"message": "max_tokens cannot exceed 8000."}}),
                     new_result])
    budgets = []
    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{**ROW, "max_output_tokens": 40000, "context_length": 64000,
                                                       "supported_parameters": ["max_tokens"]}]})
        budgets.append(json.loads(request.content)["max_tokens"])
        return next(outcomes)
    with client_for(settings.root, service(handle)) as client:
        stale = client.post("/api/models/test", json=DRAFT).json()["capability_check_id"]
        checked = client.post("/api/models/test", json=DRAFT).json()
        body = {"connection": DRAFT, "max_tokens": 8192, "capability_check_id": checked["capability_check_id"]}
        rejected = client.post("/api/models/probe", json=body).json()
        assert rejected["probe"]["status"] == "rejected"
        assert rejected["capabilities"]["max_output_tokens"] == 40000
        assert rejected["capabilities"]["enforced_output_limit"] == 8000
        observed_at = rejected["capabilities"]["enforced_at"]
        again = client.post("/api/models/probe", json={**body, "max_tokens": 32768}).json()
        assert again["probe"]["requested"] == 32768 and again["capabilities"]["enforced_output_limit"] == expected_cap
        assert again["capabilities"]["max_output_tokens"] == 40000
        if expected_cap == 8000:
            assert again["capabilities"]["enforced_at"] == observed_at
        else:
            assert again["capabilities"]["enforced_at"] > observed_at
        saved = client.post("/api/models", json={**DRAFT, "capability_check_id": stale}).json()["models"][0]["capabilities"]
        assert saved["enforced_output_limit"] == expected_cap and saved["enforced_at"] == again["capabilities"]["enforced_at"]
    assert budgets == [256, 256, 8192, 32768]


def test_receipt_does_not_authorize_probes_or_persistence_for_another_target(settings):
    posts = []
    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [ROW]})
        posts.append(request)
        return text_reply()
    with client_for(settings.root, service(handle)) as client:
        receipt = client.post("/api/models/test", json=DRAFT).json()["capability_check_id"]
        for change in [{"model":"other"}, {"endpoint":"https://other.invalid"},
                       {"id":"other"}, {"session_api_key":"other-key"}]:
            draft = {**DRAFT, **change}
            result = client.post("/api/models/probe", json={"connection": draft, "max_tokens": 8192,
                                 "capability_check_id": receipt})
            assert result.status_code == 400 and result.json()["error"]["code"] == "capability_check_required"
            saved = client.post("/api/models", json={**draft, "capability_check_id": receipt})
            assert saved.status_code == 200 and not next(m for m in saved.json()["models"]
                                                         if m["id"] == draft["id"]).get("capabilities")
        for budget in [32769, 0, 8191]:
            assert client.post("/api/models/probe", json={"connection": DRAFT, "max_tokens": budget,
                               "capability_check_id": receipt}).status_code == 422
    assert len(posts) == 1


def test_stale_receipt_does_not_block_saving_an_unresolved_environment_reference(settings, monkeypatch):
    monkeypatch.delenv("FIXTURE_UNSET_MODEL_KEY", raising=False)
    with client_for(settings.root) as client:
        saved = client.post("/api/models", json={**DRAFT, "auth_mode": "env", "session_api_key": "",
                            "api_key_env": "FIXTURE_UNSET_MODEL_KEY", "capability_check_id": "expired"})
        assert saved.status_code == 200
        assert not saved.json()["models"][0]["ready"] and saved.json()["models"][0]["capabilities"] is None


@pytest.mark.parametrize("rejected,expected,after", [
    ("Unsupported parameter: 'max_tokens' is not supported. Use 'max_completion_tokens' instead.",
     "max_tokens", "max_completion_tokens"),
    ("Unsupported parameter: 'temperature' is not supported.", "temperature", "max_tokens"),
])
def test_sparse_service_named_rejection_corrects_one_short_request(settings, rejected, expected, after):
    sent = []
    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "m"}]})
        body = json.loads(request.content)
        sent.append(body)
        if len(sent) == 1:
            return httpx.Response(400, json={"error": {"message": rejected}})
        assert expected not in body and body[after] <= 256
        return text_reply()
    with client_for(settings.root, service(handle)) as client:
        quick = client.post("/api/models/test", json=DRAFT).json()
        evidence = quick["capabilities"]
        assert evidence["output_token_parameter"] == after
        assert evidence["supported_parameters"] is None and evidence["rejected_parameters"] == [expected]
    assert len(sent) == 2


def test_explicit_rejection_without_replacement_does_not_guess_or_retry(settings):
    requests = []
    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": []})
        requests.append(request)
        return httpx.Response(400, json={"error": {"message": "Unsupported parameter: 'max_tokens'."}})
    with client_for(settings.root, service(handle)) as client:
        error = client.post("/api/models/test", json=DRAFT).json()["error"]
        assert error["code"] == "output_parameter_unsupported" and error["output_parameter"] == "max_tokens"
    assert len(requests) == 1


def test_probe_cannot_claim_a_larger_allowance_than_fits_the_deployed_context(settings):
    sent = []
    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{**ROW, "context_length": 2000}]})
        sent.append(json.loads(request.content)["max_completion_tokens"])
        return text_reply()
    with client_for(settings.root, service(handle)) as client:
        checked = client.post("/api/models/test", json=DRAFT).json()
        probe = client.post("/api/models/probe", json={"connection": DRAFT, "max_tokens": 8192,
                            "capability_check_id": checked["capability_check_id"]}).json()["probe"]
        assert probe["status"] == "skipped" and probe["requested"] is None
    assert sent == [256]


@pytest.mark.parametrize("response,status,generated", [
    ("timeout", "timeout", None),
    (httpx.Response(503, text="private upstream error body"), "inconclusive", None),
    (httpx.Response(400, json={"error":{"message":"max_tokens must be at most 100 for this prompt."}}), "rejected", None),
    (httpx.Response(200, json={"choices":[{"finish_reason":"length","message":{"content":"unfinished"}}],
                               "usage":{"completion_tokens":17}}), "truncated", 17),
    (httpx.Response(200, json={"choices":[{"message":{"content":"OK"}}]}), "accepted", None),
])
def test_optional_failures_and_missing_usage_keep_the_quick_evidence(settings, response, status, generated):
    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": []})
        if json.loads(request.content)["max_tokens"] == 256:
            return text_reply()
        if response == "timeout":
            raise httpx.ReadTimeout("private timeout")
        return response
    with client_for(settings.root, service(handle)) as client:
        quick = client.post("/api/models/test", json=DRAFT).json()
        body = {"connection": DRAFT, "max_tokens": 8192, "capability_check_id": quick["capability_check_id"]}
        report = client.post("/api/models/probe", json=body)
        probe = report.json()["probe"]
        assert (probe["status"], probe["generated"]) == (status, generated)
        assert report.json()["capabilities"]["quick_probe"] == quick["capabilities"]["quick_probe"]
        assert report.json()["capabilities"]["enforced_output_limit"] is None and "private" not in report.text



@pytest.mark.parametrize("route", ["/api/models/probe", "/api/diagnostics/local/vision", "/api/diagnostics/local"])
def test_aborting_probe_closes_the_inflight_request_and_preserves_prior_receipt(settings, route):
    from agent_harness.server import create_app

    async def scenario():
        started, stopped = asyncio.Event(), asyncio.Event()

        async def upstream(request):
            if request.method == "GET":
                return httpx.Response(200, json={"data": []})
            if json.loads(request.content)["max_tokens"] == 256:
                return text_reply()
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        app = create_app(settings.root, model_factory=service(upstream))
        token = app.state.token
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
                                     headers={"x-harness-token": token}) as browser:
            quick = (await browser.post("/api/models/test", json=DRAFT)).json()
            receipt = quick["capability_check_id"]
            await browser.post("/api/models", json={**DRAFT, "capability_check_id": receipt})
            probe = {"connection": DRAFT, "max_tokens": 8192, "capability_check_id": receipt} if route == "/api/models/probe" else {}
            # ASGITransport waits for a full response. Supply the browser's disconnect explicitly.
            incoming = asyncio.Queue()
            await incoming.put({"type": "http.request", "body": json.dumps(probe).encode(), "more_body": False})
            path = route
            scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
                     "http_version": "1.1", "method": "POST", "scheme": "http", "path": path,
                     "raw_path": path.encode(), "query_string": b"", "server": ("127.0.0.1", 80),
                     "client": ("127.0.0.1", 4000), "headers": [(b"host", b"127.0.0.1"),
                     (b"content-type", b"application/json"), (b"x-harness-token", token.encode())]}
            async def send(message):
                pass
            task = asyncio.create_task(app(scope, incoming.get, send))
            try:
                await asyncio.wait_for(started.wait(), 5)
                await incoming.put({"type": "http.disconnect"})
                await asyncio.wait_for(stopped.wait(), 5)
                await asyncio.wait_for(task, 5)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            saved = await browser.post("/api/models", json={**DRAFT, "capability_check_id": receipt})
            evidence = saved.json()["models"][0]["capabilities"]
            assert evidence["last_probe"] is None and evidence["quick_probe"] == quick["capabilities"]["quick_probe"]

    asyncio.run(scenario())


def test_model_picker_errors_do_not_echo_private_values_in_request_ids(settings):
    def handle(request):
        return httpx.Response(403, headers={"x-request-id": "id-fixture-private-key"},
                              text="Private upstream body")
    with client_for(settings.root, service(handle)) as client:
        response = client.post("/api/models/discover", json=DRAFT)
        assert response.json()["error"]["http_status"] == 403
        assert "fixture-private-key" not in response.text and "Private upstream body" not in response.text



@pytest.mark.parametrize("error_message,success", [
    ("max_tokens must be at most 128.", True),
    ("max_tokens must be at most 128 for this prompt.", False),
])
def test_only_an_explicit_global_limit_can_repair_the_quick_budget(settings, error_message, success):
    sent = []
    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": []})
        budget = json.loads(request.content)["max_tokens"]
        sent.append(budget)
        if budget == 256:
            return httpx.Response(400, json={"error": {"message": error_message}})
        return text_reply()
    with client_for(settings.root, service(handle)) as client:
        result = client.post("/api/models/test", json=DRAFT)
        assert result.status_code == (200 if success else 400)
        if success:
            evidence = result.json()["capabilities"]
            assert evidence["enforced_output_limit"] == 128 and evidence["max_output_tokens"] is None
            assert evidence["quick_probe"]["requested"] == 128 and sent == [256, 128]
        else:
            assert result.json()["error"]["code"] == "model_context_overflow" and sent == [256]


def test_empty_zero_usage_length_response_cannot_establish_reachability(settings):
    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json={"choices":[{"finish_reason":"length","message":{"content":""}}],
                                         "usage":{"completion_tokens":0}})
    with client_for(settings.root, service(handle)) as client:
        result = client.post("/api/models/test", json=DRAFT)
        assert result.status_code == 400 and result.json()["error"]["code"] == "output_truncated"

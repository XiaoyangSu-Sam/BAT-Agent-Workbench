"""Opt-in live model checks for one-sentence creation and independent first use.

From the checkout root set BAT_TEST_MODEL_ENDPOINT and BAT_TEST_MODEL_ID, then run
python -m pytest scripts/evaluation/test_specialist_first_use.py --basetemp=<new-test-directory>.
Each case leaves its profile, full turns and fixture input in that directory for human review.
"""
import json
import os
import re
import time

import pytest
from fastapi.testclient import TestClient

from agent_harness.server import create_app


BRIEFS = {
    "meeting": "I want a helper that turns the messy meeting notes I paste here into a short list of who owes what.",
    "email": "I'd like a helper that turns my rough announcements into short, friendly emails to parents.",
    "packing": "Make me a helper that reads my packing notes from a file and tells me what I still need to pack.",
    "creative": "Make me a helper that invents whimsical product names and a one-line pitch for each.",
}

TASKS = {
    "meeting": {
        "original": "Jo will book the hall by Friday. The group also agreed to print 20 flyers, but nobody volunteered. Lee already sent the invite.",
        "fresh": "Bea returned the keys yesterday. Omar will order 36 badges by Tuesday. We still need a volunteer to collect the easels. The idea of moving lunch was dropped.",
    },
    "email": {
        "original": "Draft this: art club moves to Room 4 on Thursday. Bring an old shirt. The start time is still 3:15.",
        "fresh": "Robotics now meets in Lab C on Monday at 8:10. Each child must bring two pencils. No payment is needed.",
    },
    "packing": {"control": "Please check trip-notes.txt and tell me what still needs packing."},
    "creative": {"control": "Invent three playful names for a pretend umbrella that glows in fog, each with a one-line pitch."},
}


def turn(client, session, prompt):
    route = f"/api/sessions/{session}"
    response = client.post(route + "/runs", json={"prompt": prompt})
    response.raise_for_status()
    rid = response.json()["run_id"]
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        response = client.get("/api/runs/" + rid)
        response.raise_for_status()
        state = response.json()
        if state["status"] not in {"queued", "running"}:
            break
        time.sleep(0.3)
    else:
        client.post("/api/runs/" + rid + "/cancel")
        pytest.fail("Live turn timed out.")
    response = client.get(route)
    response.raise_for_status()
    return {"status": state["status"], "error": state.get("error"), "events": state["events"],
            "history": response.json()["messages"]}


@pytest.fixture(scope="module", params=list(BRIEFS))
def specialist(request, tmp_path_factory, monkeypatch_module):
    job = request.param
    endpoint = os.environ.get("BAT_TEST_MODEL_ENDPOINT")
    model = os.environ.get("BAT_TEST_MODEL_ID")
    if not endpoint or not model:
        pytest.skip("Set BAT_TEST_MODEL_ENDPOINT and BAT_TEST_MODEL_ID to run the live specialist evaluation.")
    for key in ("LLM_ENDPOINT", "LLM_MODEL", "LLM_API_KEY", "AGENT_HARNESS_MODEL_PROVIDER"):
        monkeypatch_module.delenv(key, raising=False)
    root = tmp_path_factory.mktemp(job)
    (root / "workspace").mkdir()
    (root / "config").mkdir()
    model_config = {"provider": "openai_compatible", "model": model, "endpoint": endpoint,
                    "temperature": 0.2, "max_tokens": 1800, "context_window": 16384,
                    "tool_mode": "native", "trust_env": False, "max_retries": 0, "timeout": 180}
    (root / "config/model.yaml").write_text(json.dumps(model_config), encoding="utf-8")
    (root / "config/execution.yaml").write_text('{"max_steps":12,"approval_mode":"execution"}', encoding="utf-8")
    app = create_app(root)
    with TestClient(app, base_url="http://127.0.0.1", headers={"x-harness-token": app.state.token}) as client:
        creator = client.post("/api/sessions", json={"role_id": "general"}).json()["id"]
        creation = turn(client, creator, "/create agent " + BRIEFS[job])
        roles = [r for r in client.get("/api/agents").json()["agents"] if not r["builtin"]]
        (root / "creation.json").write_text(json.dumps({"turn": creation, "profiles": roles}, indent=2), encoding="utf-8")
        assert creation["status"] == "completed" and len(roles) == 1, str(root)
        role = roles[0]
        assert (root / "workspace" / role["source_path"]).is_file()
        if job == "packing":
            (root / "workspace/trip-notes.txt").write_text(
                "Already in the bag: rain jacket and socks. Still to pack: blue mug and train tickets. Leave the kettle at home.\n",
                encoding="utf-8")
        yield job, client, role, root


@pytest.fixture(scope="module")
def monkeypatch_module():
    with pytest.MonkeyPatch.context() as patch:
        yield patch


def test_first_use(specialist):
    job, client, role, root = specialist
    results = {}
    for label, prompt in TASKS[job].items():
        session = client.post("/api/sessions", json={"role_id": "general"}).json()["id"]
        activated = client.post(f"/api/sessions/{session}/runs", json={"prompt": "/agent " + role["id"]})
        activated.raise_for_status()
        assert activated.json()["agent"]["id"] == role["id"]
        result = turn(client, session, prompt)
        (root / (label + ".json")).write_text(json.dumps(result, indent=2), encoding="utf-8")
        results[label] = result
    creation = json.loads((root / "creation.json").read_text(encoding="utf-8"))["turn"]
    handoff = creation["history"][-1]["content"]
    assert role["source_path"] in handoff and "/agent " + role["id"] in handoff, handoff
    assert role["tools"] == (["read_document", "read_file"] if job == "packing" else [])
    assert role["skills"] == [] and role["model_id"] is None
    for label, result in results.items():
        assert result["status"] == "completed", str(root)
        prepared, = [e["data"] for e in result["events"] if e["type"] == "context_prepared"]
        assert prepared["role_id"] == role["id"] and prepared["history_message_count"] == 1
        assert set(prepared["tool_names"]) == set(role["tools"])
        answer = result["history"][-1]["content"].lower()
        if job == "meeting" and label == "original":
            assert all(word in answer for word in ("jo", "hall", "friday", "20", "flyer")), answer
            assert re.search(r"unassigned|unclaimed|no (?:one|owner)|not assigned|volunteer|owner needed", answer), answer
            assert not re.search(r"(?:owes lee|lee (?:owes|will|must|to send))", answer), answer
            assert "no obligations found" not in answer, answer
        elif job == "meeting":
            assert all(word in answer for word in ("omar", "36", "badge", "tuesday", "easel")), answer
        elif job == "email":
            needed = ("thursday", "room 4", "old shirt", "3:15") if label == "original" else ("lab c", "monday", "8:10", "pencil")
            assert all(word in answer for word in needed), answer
            if label == "fresh":
                assert re.search(r"two|\b2\b", answer) and re.search(r"payment|free|cost|fee", answer), answer
            assert not re.search(r"(?:3:15|8:10)\s*(?:a\.?m\.?|p\.?m\.?)\b", answer), answer
            assert not re.search(r"(?:might|may) want to|consider bringing|if (?:possible|you can)", answer), answer
            assert not re.search(r"paint|clay|glue|should bring|encouraged to bring", answer), answer
        elif job == "packing":
            assert "blue mug" in answer and "train tickets" in answer, answer
            assert any(e["type"] == "tool_result" and e["data"]["ok"] and
                       e["data"]["name"] in role["tools"] for e in result["events"])
        else:
            assert len(answer.splitlines()) >= 3 and len(answer.split()) >= 15, answer

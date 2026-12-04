import shutil
import subprocess
from functools import partial

import httpx
import pytest
from fastapi.testclient import TestClient

from agent_harness.errors import HarnessError
from agent_harness.server import create_app
from agent_harness.source_control import SourceControl


@pytest.mark.skipif(not shutil.which("git"), reason="Git is required for source-control inspection")
def test_inspect_git_and_open_a_public_issue(settings, monkeypatch):
    def git(*args):
        subprocess.run(["git", *args], cwd=settings.workspace, check=True, capture_output=True)

    git("init", "-b", "topic")
    note = settings.workspace / "monthly report.txt"
    note.write_text("original\n", encoding="utf-8")
    git("add", ".")
    git("-c", "user.name=Example", "-c", "user.email=example@example.test", "commit", "-m", "Start report")
    note.write_text("staged\n", encoding="utf-8")
    git("add", ".")
    note.write_text("working\n", encoding="utf-8")
    git("remote", "add", "origin", "git@github.com:example/workbench.git")
    resolve = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name: "gh" if name == "gh" else resolve(name))

    async def signed_out(self, executable, host, repository, number):
        assert (host, repository, number) == ("github.com", "example/workbench", 42)
        raise HarnessError("issue_read_failed", "Sign in with GitHub CLI.")

    monkeypatch.setattr(SourceControl, "cli_issue", signed_out)

    requests = []

    def github(request):
        requests.append(request.url.path)
        assert request.url.host == "api.github.com" and request.method == "GET"
        if request.url.path.endswith("/comments"):
            return httpx.Response(200, json=[{"user": {"login": "reviewer"}, "body": "Recheck the total."}])
        return httpx.Response(200, json={"number": 42, "title": "Check report totals", "body": "Use the monthly figure.",
                                         "state": "open", "updated_at": "2026-12-01T10:00:00Z", "comments": 1})

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(github)))
    app = create_app(settings.root)
    with TestClient(app, base_url="http://127.0.0.1", headers={"x-harness-token": app.state.token}) as client:
        response = client.get("/api/source-control/status")
        assert response.status_code == 200, response.text
        status = response.json()
        assert status["branch"] == "topic"
        assert status["changes"][0]["path"] == "monthly report.txt"
        assert status["history"][0]["subject"] == "Start report"
        assert "+working" in client.get("/api/source-control/diff").json()["diff"]
        assert "+staged" in client.get("/api/source-control/diff?staged=true").json()["diff"]
        response = client.post("/api/source-control/issue", json={"reference": "42"})
        assert response.status_code == 200, response.text
        issue = response.json()
        assert issue["url"] == "https://github.com/example/workbench/issues/42"
        assert issue["body"] == "Use the monthly figure."
        assert issue["comments"][0]["body"] == "Recheck the total."
        assert requests == ["/repos/example/workbench/issues/42", "/repos/example/workbench/issues/42/comments"]

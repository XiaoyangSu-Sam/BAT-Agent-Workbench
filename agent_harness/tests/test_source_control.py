import shutil
import subprocess
from functools import partial

import httpx
import pytest
from fastapi.testclient import TestClient

from agent_harness.server import create_app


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
    monkeypatch.setattr(shutil, "which", lambda name: None if name == "gh" else resolve(name))
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    requests = []

    def github(request):
        requests.append(request.url.path)
        assert request.url.host == "api.github.com" and request.method == "GET"
        assert "authorization" not in request.headers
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


@pytest.mark.skipif(not shutil.which("git"), reason="Git is required to resolve the workspace origin")
def test_list_private_issues_and_open_one_with_the_workspace_git_sign_in(settings, monkeypatch):
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    resolve = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name: None if name == "gh" else resolve(name))
    config = settings.root / "gitconfig"
    credentials = settings.root / "git-credentials"
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    credentials.write_bytes(b"https://example:fixture-git-sign-in@github.com/example/workbench.git\n")

    def git(*args):
        subprocess.run(["git", *args], cwd=settings.workspace, check=True, capture_output=True)

    git("config", "--file", str(config), "credential.helper", f'store --file="{credentials.as_posix()}"')
    git("config", "--file", str(config), "credential.useHttpPath", "true")
    git("init")
    git("remote", "add", "origin", "https://github.com/example/workbench.git")
    issue = {"number": 9, "title": "Improve the workbench", "body": "Read the actual requirements.",
             "state": "open", "updated_at": "2026-12-01T10:00:00Z", "comments": 0}

    def github(request):
        assert request.url.host == "api.github.com" and request.method == "GET"
        if request.url.path.startswith("/repos/example/other/"):
            assert "authorization" not in request.headers
            return httpx.Response(404)
        if request.headers.get("authorization") != "Bearer fixture-git-sign-in":
            return httpx.Response(404)
        if request.url.path.endswith("/issues/9"):
            return httpx.Response(200, json=issue)
        assert request.url.path == "/repos/example/workbench/issues"
        assert request.url.params["state"] == "all"
        if request.url.params["page"] == "1":
            link = '<https://api.github.com/repos/example/workbench/issues?page=2>; rel="next"'
            return httpx.Response(200, headers={"Link": link}, json=[issue, {"number": 10, "pull_request": {}}])
        assert request.url.params["page"] == "2"
        return httpx.Response(200, json=[{**issue, "number": 3, "state": "closed"}])

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(github)))
    app = create_app(settings.root)
    with TestClient(app, base_url="http://127.0.0.1", headers={"x-harness-token": app.state.token}) as client:
        first = client.get("/api/source-control/issues?page=1")
        assert first.is_success, first.text
        assert first.json()["next_page"] == 2
        assert [row["number"] for row in first.json()["issues"]] == [9]
        second = client.get("/api/source-control/issues?page=2")
        assert second.is_success, second.text
        assert second.json()["next_page"] is None
        assert second.json()["issues"][0]["state"] == "closed"
        for reference in ("#9", "https://github.com/example/workbench/issues/9"):
            preview = client.post("/api/source-control/issue", json={"reference": reference})
            assert preview.is_success, preview.text
            assert preview.json()["body"] == issue["body"]
            assert "fixture-git-sign-in" not in preview.text
        denied = client.post("/api/source-control/issue", json={"reference": "https://github.com/example/other/issues/9"})
        assert denied.json()["error"]["code"] == "issue_auth"

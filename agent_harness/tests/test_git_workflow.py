import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from agent_harness.server import create_app


pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="Git is required for native workflow tests")
API = "/api/source-control/workflow"
FEATURE_REF = "refs/heads/report-fix"


def git(folder, *args):
    result = subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, text=True, encoding="utf-8")
    return result.stdout.strip()


def commit(folder, message):
    git(folder, "add", "--all")
    git(folder, "commit", "-m", message)
    return git(folder, "rev-parse", "HEAD")


def identify(folder):
    git(folder, "config", "user.name", "Example")
    git(folder, "config", "user.email", "example@example.test")


@pytest.fixture
def repository(settings):
    worktree = settings.workspace
    remote = settings.root / "local remote.git"
    git(settings.root, "init", "--bare", "--initial-branch=main", str(remote))
    git(worktree, "init", "--initial-branch=main")
    identify(worktree)
    for name in ("monthly report.txt", "notes.txt", "other.txt"):
        (worktree / name).write_text("original\n", encoding="utf-8")
    base = commit(worktree, "Start report")
    git(worktree, "remote", "add", "origin", str(remote))
    git(worktree, "push", "-u", "origin", "main")
    git(worktree, "switch", "-c", "report-fix")
    app = create_app(settings.root)
    with TestClient(app, base_url="http://127.0.0.1", headers={"x-harness-token": app.state.token}) as client:
        yield worktree, remote, base, client


def preview(client, action, **args):
    response = client.post(API + "/preview", json={"action": action, **args})
    assert response.status_code == 200, response.text
    return response.json()


def apply(client, review, **args):
    return client.post(API + "/apply", json={"ticket": review["ticket"], "confirmed": True, **args})


def test_selected_commit_preserves_unrelated_edits_and_verifies_remote_sha(repository):
    worktree, remote, base, client = repository
    (worktree / "monthly report.txt").write_text("reviewed fix\n", encoding="utf-8")
    (worktree / "notes.txt").write_text("left alone\n", encoding="utf-8")
    (worktree / "other.txt").write_text("already staged\n", encoding="utf-8")
    git(worktree, "add", "other.txt")

    staged = apply(client, preview(client, "stage", paths=["monthly report.txt"]))
    assert staged.status_code == 200, staged.text
    (worktree / "monthly report.txt").write_text("new working copy\n", encoding="utf-8")
    review = preview(client, "commit", paths=["monthly report.txt"], message="Fix report")
    assert "+reviewed fix" in review["diff"]
    assert "new working copy" not in review["diff"]
    assert "other.txt" not in review["diff"]
    committed = apply(client, review)
    assert committed.status_code == 200, committed.text
    sha = committed.json()["sha"]
    assert git(worktree, "rev-parse", "HEAD^") == base
    assert git(worktree, "show", "HEAD:monthly report.txt") == "reviewed fix"
    assert git(worktree, "diff", "--cached", "--name-only") == "other.txt"
    assert (worktree / "monthly report.txt").read_text(encoding="utf-8") == "new working copy\n"
    assert (worktree / "notes.txt").read_text(encoding="utf-8") == "left alone\n"

    # Hosting services can advertise refs outside the normal fetch refspec.
    peer = remote.parent / "peer"
    git(remote.parent, "clone", str(remote), str(peer))
    identify(peer)
    (peer / "notes.txt").write_text("remote-only draft\n", encoding="utf-8")
    commit(peer, "Keep a peer draft")
    git(peer, "push", "origin", "HEAD:refs/archive/peer-draft")
    push = preview(client, "push", remote="origin")
    assert push["ref"] == FEATURE_REF
    assert push["sha"] == sha
    assert [entry["sha"] for entry in push["commits"]] == [sha]
    result = apply(client, push)
    assert result.status_code == 200, result.text
    assert result.json()["remote_sha"] == sha == git(remote, "rev-parse", FEATURE_REF)


@pytest.mark.parametrize("condition", ["moved", "denied", "credential"])
def test_push_leaves_the_remote_unchanged_when_it_cannot_proceed(repository, condition):
    worktree, remote, base, client = repository
    git(worktree, "push", "origin", FEATURE_REF)
    report = worktree / "monthly report.txt"
    if condition == "credential":
        # Fictional provider-shaped data for detection; it never leaves local Git objects.
        fixture_value = "ghp_" + "F1cT10nA1vA1ue" * 3
        report.write_text(fixture_value + "\n", encoding="utf-8")
        commit(worktree, "Accidentally include a fixture")
    report.write_text("clean fix\n", encoding="utf-8")
    commit(worktree, "Fix report")

    response = client.post(API + "/preview", json={"action": "push", "remote": "origin"})
    if condition == "credential":
        assert response.json()["error"]["code"] == "git_credential_detected"
        assert fixture_value not in response.text
    else:
        assert response.status_code == 200, response.text
        if condition == "moved":
            other = remote.parent / "other clone"
            git(remote.parent, "clone", "--branch", "report-fix", str(remote), str(other))
            identify(other)
            (other / "notes.txt").write_text("teammate change\n", encoding="utf-8")
            base = commit(other, "Move feature ref")
            git(other, "push", "origin", FEATURE_REF)
            result = apply(client, response.json())
            assert result.json()["error"]["code"] == "git_review_changed"
        else:
            hook = remote / "hooks/pre-receive"
            hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
            hook.chmod(0o755)
            result = apply(client, response.json())
            assert result.json()["outcome"] == "rejected", result.text
            assert result.json()["remote_sha"] == base
    assert git(remote, "rev-parse", FEATURE_REF) == base

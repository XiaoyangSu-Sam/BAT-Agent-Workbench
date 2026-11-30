import asyncio
import hashlib
import json
import shutil
import subprocess

import pytest
import yaml

from agent_harness.agent_profiles import AgentProfiles
from agent_harness.config import Settings
from agent_harness.errors import HarnessError
from agent_harness.runtime.tools import ToolRegistry
from agent_harness.store import Store


DRIVER = """\
import json
import sys
import time
from pathlib import Path

stage, folder, revision = sys.argv[1:]
target = Path(folder)
source = Path("app.txt").read_text()
if stage == "verify":
    sys.exit(int(source.startswith("broken")))
if stage == "deploy":
    with (target / "submissions").open("a") as stream:
        stream.write(revision + "\\n")
    if (target / "offline").exists():
        sys.exit(7)
    (target / "live").write_text(json.dumps([revision, source]))
    if (target / "wait").exists():
        time.sleep(60)
    if (target / "lost-ack").exists():
        sys.exit(9)
if stage == "health":
    if not (target / "live").exists() or (target / "unhealthy").exists():
        sys.exit(4)
    deployed, payload = json.loads((target / "live").read_text())
    if payload.startswith("broken"):
        sys.exit(3)
    print("BAT_DEPLOYED_REVISION=" + deployed)
"""


@pytest.fixture
def release(settings):
    driver = settings.root / "operation" / "release.py"
    driver.parent.mkdir()
    driver.write_text(DRIVER, encoding="utf-8")
    target = settings.root / "staging"
    target.mkdir()
    (settings.workspace / "app.txt").write_text("first build")
    return driver, target


def configure(settings, release, *, unattended=False, **overrides):
    driver, target = release
    command = ["{python}", "-I", str(driver)]
    project = {"target": "Example staging", **{
        stage: [*command, stage, str(target), "{revision}"] for stage in ("verify", "deploy", "health")}}
    if unattended:
        project.update(approval="preauthorized", driver_sha256=hashlib.sha256(driver.read_bytes()).hexdigest())
    project.update(overrides)
    config = settings.root / "config" / "delivery.yaml"
    config.parent.mkdir(exist_ok=True)
    config.write_text(yaml.safe_dump({"projects": {"workspace": project}}), encoding="utf-8")


def attach(settings, skills, scope="delivery", goal="goal-a", **registry_options):
    from agent_harness.delivery import Delivery
    store = Store(settings.state_dir / "runs.sqlite3")
    delivery = Delivery(settings, store, goal, settings.workspace, scope)
    registry = ToolRegistry(settings, skills, **registry_options)
    delivery.register(registry)
    return delivery, registry


def call(tools, name):
    return asyncio.run(tools.call(name, {}))


def grant(tools, name="deploy_goal_project"):
    entry = tools.entries[name]
    shown = entry["approval_context"]({})
    assert shown["execution_target"] == "Example staging" and shown["revision"]
    entry["approve_once"]({}, "interactive-approval", "run-one", "call-one")
    return shown


def test_delivery_requires_ordered_real_receipts_and_does_not_resubmit(settings, skills, release):
    configure(settings, release)
    delivery, tools = attach(settings, skills)
    target = release[1]
    assert not delivery.completion()[0]
    with pytest.raises(HarnessError):
        call(tools, "deploy_goal_project")
    with pytest.raises(HarnessError):
        call(tools, "check_goal_health")
    with pytest.raises(HarnessError):
        tools.validate("deploy_goal_project", {"argv": ["echo", "claimed"], "target": "other"})
    (settings.workspace / "app.txt").write_text("broken build")
    assert not call(tools, "verify_goal_project")["ok"]
    assert not delivery.completion()[0]
    (settings.workspace / "app.txt").write_text("first build")
    assert call(tools, "verify_goal_project")["ok"]
    with pytest.raises(HarnessError) as error:
        call(tools, "deploy_goal_project")
    assert error.value.code == "deployment_approval_required" and not (target / "live").exists()
    approved = grant(tools)
    assert call(tools, "deploy_goal_project")["ok"]
    assert json.loads((target / "live").read_text()) == [approved["revision"], "first build"]
    assert not delivery.completion()[0]
    assert call(tools, "check_goal_health")["ok"]
    assert delivery.completion()[0]
    reopened, second = attach(settings, skills)
    assert reopened.completion()[0]
    assert call(second, "deploy_goal_project")["reused"]
    assert len((target / "submissions").read_text().splitlines()) == 1
    _, separate_goal = attach(settings, skills, goal="goal-b")
    with pytest.raises(HarnessError):
        call(separate_goal, "deploy_goal_project")
    assert any(r["stage"] == "deploy" and r["approval_id"] == "interactive-approval"
               for r in reopened.summary()["receipts"])


def test_health_checks_the_deployed_version_accepts_repairs_and_invalidates_stale_receipts(settings, skills, release):
    configure(settings, release)
    delivery, tools = attach(settings, skills)
    call(tools, "verify_goal_project")
    grant(tools)
    call(tools, "deploy_goal_project")
    target = release[1]
    (target / "live").write_text(json.dumps(["old-version", "other build"]))
    assert not call(tools, "check_goal_health")["ok"]
    assert not delivery.completion()[0]
    (settings.workspace / "app.txt").write_text("repaired")
    with pytest.raises(HarnessError):
        call(tools, "deploy_goal_project")
    assert call(tools, "verify_goal_project")["ok"]
    grant(tools)
    assert call(tools, "deploy_goal_project")["ok"]
    assert call(tools, "check_goal_health")["ok"]
    assert delivery.completion()[0]
    (settings.workspace / "untracked.txt").write_text("new source")
    assert not delivery.completion()[0]
    with pytest.raises(HarnessError):
        call(tools, "check_goal_health")


def test_interrupted_deploy_reconciles_health_after_reopen_without_replay(settings, skills, release):
    configure(settings, release)
    _, tools = attach(settings, skills)
    call(tools, "verify_goal_project")
    target = release[1]
    (target / "wait").touch()
    grant(tools)

    async def stop_after_dispatch():
        dispatch = asyncio.create_task(tools.call("deploy_goal_project", {}))
        try:
            for _ in range(300):
                if (target / "live").exists():
                    break
                if dispatch.done():
                    pytest.fail(str(await dispatch))
                await asyncio.sleep(.02)
            assert (target / "live").is_file()
        finally:
            dispatch.cancel()
            with pytest.raises(asyncio.CancelledError):
                await dispatch

    asyncio.run(stop_after_dispatch())
    reopened, tools = attach(settings, skills)
    with pytest.raises(HarnessError) as error:
        call(tools, "deploy_goal_project")
    assert error.value.code == "deployment_reconciliation_required"
    assert call(tools, "check_goal_health")["ok"]
    assert reopened.completion()[0]
    assert len((target / "submissions").read_text().splitlines()) == 1


def test_uncertain_deploy_requires_failed_live_reconciliation_and_a_new_operator_decision(settings, skills, release, monkeypatch):
    configure(settings, release, unattended=True)
    delivery, tools = attach(settings, skills)
    target = release[1]
    (target / "offline").touch()
    call(tools, "verify_goal_project")
    entry = tools.entries["deploy_goal_project"]
    assert entry["kind"] == "preauthorized_deployment"
    trusted = delivery.store.create_session(approval_mode="trusted")
    run_id = delivery.store.create_run(trusted["id"], "example")
    entry["authorize_preconfigured"]({}, run_id, "fixed-target")
    assert not call(tools, "deploy_goal_project")["ok"]
    with pytest.raises(HarnessError):
        grant(tools, "retry_goal_deployment")
    (settings.workspace / "app.txt").write_text("adjusted after inspection")
    call(tools, "verify_goal_project")
    assert not call(tools, "check_goal_health")["ok"]
    with pytest.raises(HarnessError):
        entry["authorize_preconfigured"]({}, "trusted-run", "again")
    retry = tools.entries["retry_goal_deployment"]
    assert retry["kind"] == "deployment" and "authorize_preconfigured" not in retry
    with pytest.raises(HarnessError):
        call(tools, "retry_goal_deployment")
    assert len((target / "submissions").read_text().splitlines()) == 1
    # A failed OS launch must leave the earlier, potentially delivered submission recoverable.
    async def unavailable(*args, **kwargs):
        raise FileNotFoundError
    with monkeypatch.context() as patch:
        patch.setattr(asyncio, "create_subprocess_exec", unavailable)
        grant(tools, "retry_goal_deployment")
        with pytest.raises(HarnessError) as error:
            call(tools, "retry_goal_deployment")
        assert error.value.code == "process_start_failed"
    with pytest.raises(HarnessError) as error:
        entry["authorize_preconfigured"]({}, "trusted-run", "still-uncertain")
    assert error.value.code == "deployment_reconciliation_required"
    (target / "offline").unlink()
    grant(tools, "retry_goal_deployment")
    assert call(tools, "retry_goal_deployment")["ok"]
    assert call(tools, "check_goal_health")["ok"] and delivery.completion()[0]
    assert len((target / "submissions").read_text().splitlines()) == 2


def test_preapproval_is_tied_to_external_driver_configuration_and_current_checkout(settings, skills, release):
    configure(settings, release, unattended=True)
    _, tools = attach(settings, skills)
    call(tools, "verify_goal_project")
    entry = tools.entries["deploy_goal_project"]
    entry["authorize_preconfigured"]({}, "run", "one")
    (settings.workspace / "app.txt").write_text("edited after release grant")
    with pytest.raises(HarnessError):
        call(tools, "deploy_goal_project")
    call(tools, "verify_goal_project")
    entry["authorize_preconfigured"]({}, "run", "two")
    release[0].write_text(DRIVER + "\n# changed outside the project\n", encoding="utf-8")
    with pytest.raises(HarnessError):
        call(tools, "deploy_goal_project")
    assert not (release[1] / "submissions").exists()
    local_driver = settings.workspace / "driver.py"
    local_driver.write_bytes(release[0].read_bytes())
    configure(settings, (local_driver, release[1]), unattended=True)
    with pytest.raises(HarnessError):
        entry["authorize_preconfigured"]({}, "run", "three")
    assert not (release[1] / "submissions").exists()


def test_revoking_a_chat_grant_while_a_release_is_queued_prevents_dispatch(settings, skills, release):
    configure(settings, release, unattended=True)
    delivery, tools = attach(settings, skills)
    call(tools, "verify_goal_project")
    session = delivery.store.create_session(approval_mode="execution")
    run_id = delivery.store.create_run(session["id"], "example")
    delivery.store.set_execution_approval(session["id"], True)
    tools.entries["deploy_goal_project"]["authorize_preconfigured"]({}, run_id, "queued")
    delivery.store.set_execution_approval(session["id"], False)
    with pytest.raises(HarnessError) as error:
        call(tools, "deploy_goal_project")
    assert error.value.code == "deployment_approval_required"
    assert not (release[1] / "submissions").exists()


@pytest.mark.skipif(shutil.which("git") is None, reason="Exercises a real Git commit")
def test_local_scope_uses_real_tests_rejects_zero_and_tracks_git_revision(settings, skills):
    project = settings.workspace
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    test = project / "test_app.py"
    test.write_text("import unittest\n@unittest.skip('pending')\nclass Feature(unittest.TestCase):\n"
                    "    def test_feature(self): self.assertEqual(4, 4)\n")
    delivery, tools = attach(settings, skills, scope="local")
    assert not {"deploy_goal_project", "check_goal_health", "retry_goal_deployment"} & tools.entries.keys()
    assert not call(tools, "verify_goal_project")["ok"] and not delivery.completion()[0]
    test.write_text("import unittest\nclass Feature(unittest.TestCase):\n"
                    "    def test_feature(self): self.assertEqual(2 + 2, 4)\n")
    assert call(tools, "verify_goal_project")["ok"] and delivery.completion()[0]
    subprocess.run(["git", "-C", str(project), "add", "test_app.py"], check=True)
    subprocess.run(["git", "-C", str(project), "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "-c", "commit.gpgsign=false", "commit", "-qm", "test baseline"], check=True)
    assert not delivery.completion()[0]


def test_content_verification_without_a_git_executable_or_an_inherited_server_stdin(settings, skills, monkeypatch):
    from agent_harness import delivery
    def unexpected(*args, **kwargs):
        pytest.fail("A plain folder should never invoke Git.")
    monkeypatch.setattr(delivery.subprocess, "run", unexpected)
    assert delivery.checkout_head(settings.workspace) == ""
    metadata = settings.root / "git-storage"
    (metadata / "refs" / "heads").mkdir(parents=True)
    (settings.workspace / ".git").write_text("gitdir: ../git-storage\n")
    (metadata / "HEAD").write_text("ref: refs/heads/example\n")
    active = metadata / "refs" / "heads" / "example"
    active.write_text("1" * 40 + "\n")
    monkeypatch.setattr(delivery.shutil, "which", lambda program: None)
    assert delivery.checkout_head(settings.workspace) == "1" * 40
    active.unlink()
    (metadata / "packed-refs").write_text("2" * 40 + " refs/heads/example\n")
    assert delivery.checkout_head(settings.workspace) == "2" * 40
    (settings.workspace / ".git").write_text("gitdir: ../absent-after-copy\n")
    # Copying a worktree without its parent Git installation still permits a file-content-bound goal.
    (settings.workspace / "test_copy.py").write_text("def test_copy():\n    assert 4 == 4\n")
    goal, tools = attach(settings, skills, scope="local")
    assert call(tools, "verify_goal_project")["ok"] and goal.completion()[0]


def test_existing_pytest_suite_keeps_project_options_and_reports_passes_in_quiet_projects(settings, skills):
    project = settings.workspace
    (project / "pytest.ini").write_text("[pytest]\naddopts = -qq\n")
    (project / "test_service.py").write_text(
        "from unittest.mock import Mock\n\ndef test_response():\n    assert Mock(status=200).status == 200\n")
    goal, tools = attach(settings, skills, scope="local")
    result = call(tools, "verify_goal_project")
    assert result["ok"] and result["receipt"]["passed_tests"] == 1 and goal.completion()[0]
    (project / "pytest.ini").unlink()
    result = call(tools, "verify_goal_project")
    assert result["ok"] and result["receipt"]["passed_tests"] == 1


@pytest.mark.parametrize("flags, command", [
    (["-I"], ["unittest", "discover", "-s", ".", "-q"]),
    (["-I", "-X", "utf8", "-W", "ignore"], ["pytest", "--verbosity=-1"]),
])
def test_python_flags_cannot_turn_all_skipped_tests_into_verification(settings, skills, release, flags, command):
    (settings.workspace / "test_feature.py").write_text(
        "import unittest\n@unittest.skip('pending')\nclass Feature(unittest.TestCase):\n"
        "    def test_feature(self): self.fail()\n")
    configure(settings, release, verify=["{python}", *flags, "-m", *command])
    goal, tools = attach(settings, skills, scope="local")
    result = call(tools, "verify_goal_project")
    assert result["exit_code"] == 0 and result["receipt"]["passed_tests"] == 0
    assert not result["ok"] and not goal.completion()[0]


def test_separate_workers_cannot_send_one_verified_release_twice(settings, skills, release):
    configure(settings, release)
    _, first = attach(settings, skills)
    _, second = attach(settings, skills)
    call(first, "verify_goal_project")
    grant(first)
    grant(second)

    async def submit():
        return await asyncio.gather(first.call("deploy_goal_project", {}), second.call("deploy_goal_project", {}),
                                    return_exceptions=True)

    outcomes = asyncio.run(submit())
    assert any(isinstance(result, dict) and result["ok"] for result in outcomes)
    assert len((release[1] / "submissions").read_text().splitlines()) == 1


def test_shared_target_prevents_cross_project_resends_and_supersedes_previous_health(settings, skills, release):
    configure(settings, release)
    second_settings = Settings(settings.root)
    second_settings.execution.workspace_root = "second-project"
    second_settings.workspace.mkdir()
    (second_settings.workspace / "app.txt").write_text("second project")
    config = settings.root / "config" / "delivery.yaml"
    recipes = yaml.safe_load(config.read_text())
    # Even identical operator recipes may operate on different selected checkouts.
    recipes["projects"]["second-project"] = dict(recipes["projects"]["workspace"])
    config.write_text(yaml.safe_dump(recipes))
    first, first_tools = attach(settings, skills, goal="first")
    second, second_tools = attach(second_settings, skills, goal="second")
    call(first_tools, "verify_goal_project")
    call(second_tools, "verify_goal_project")
    target = release[1]
    (target / "lost-ack").touch()
    grant(first_tools)
    assert not call(first_tools, "deploy_goal_project")["ok"]
    # Both projects use the same physical target, so only the original checkout can reconcile its attempt.
    for name in ("deploy_goal_project", "check_goal_health", "retry_goal_deployment"):
        with pytest.raises(HarnessError) as error:
            second_tools.entries[name]["approval_context"]({})
        assert error.value.code == "deployment_reconciliation_required"
    assert "original workspace" in second.completion()[1]
    assert len((target / "submissions").read_text().splitlines()) == 1
    assert call(first_tools, "check_goal_health")["ok"] and first.completion()[0]
    (target / "lost-ack").unlink()
    grant(second_tools)
    assert call(second_tools, "deploy_goal_project")["ok"]
    assert call(second_tools, "check_goal_health")["ok"] and second.completion()[0]
    assert not first.completion()[0]
    assert first.summary()["next_step"] == "deploy_goal_project"
    assert len((target / "submissions").read_text().splitlines()) == 2


@pytest.mark.parametrize("argv", [
    ["bash", "--noprofile", "-c", "exit 0"],
    ["powershell", "-Command", "exit 0", "-File", "check.ps1"],
])
def test_inline_shell_commands_are_rejected_before_execution(settings, skills, release, argv):
    configure(settings, release, verify=argv)
    _, tools = attach(settings, skills)
    with pytest.raises(HarnessError) as error:
        call(tools, "verify_goal_project")
    assert error.value.code == "delivery_configuration"


def test_verification_that_edits_source_cannot_approve_the_new_revision(settings, skills, release):
    (settings.workspace / "changing_check.py").write_text("from pathlib import Path\nPath('changed.txt').write_text('new')\n")
    configure(settings, release, verify=["{python}", "changing_check.py"])
    goal, tools = attach(settings, skills)
    assert not call(tools, "verify_goal_project")["ok"]
    assert not goal.completion()[0]
    with pytest.raises(HarnessError):
        grant(tools)


def test_missing_project_target_cannot_be_supplied_in_chat_and_protected_config_stays_operator_owned(settings, skills, release):
    configure(settings, release)
    config = settings.root / "config" / "delivery.yaml"
    config.write_text(config.read_text().replace("  workspace:", "  another-project:"))
    (settings.workspace / "test_ok.py").write_text("def test_passes():\n    assert 1 + 1 == 2\n")
    delivery, tools = attach(settings, skills)
    assert call(tools, "verify_goal_project")["ok"]
    assert "config/delivery.yaml" in delivery.completion()[1]
    with pytest.raises(HarnessError):
        call(tools, "deploy_goal_project")
    settings.execution.workspace_root = str(settings.root)
    registry = ToolRegistry(settings, skills)
    read = registry.files.read_file("config/delivery.yaml")
    with pytest.raises(HarnessError):
        registry.files.edit_file("config/delivery.yaml", "another-project:", "workspace:", read["sha256"])
    config.unlink()
    with pytest.raises(HarnessError):
        registry.files.write_file("config/delivery.yaml", "projects: {}")
    assert not config.exists()


def test_read_only_role_and_remote_target_receive_no_local_delivery_capability(settings, skills):
    profile = AgentProfiles(settings, skills).get("reviewer")
    _, read_only = attach(settings, skills, profile=profile)

    class Disconnected:
        def status(self, session_id):
            return {"target": "jupyterhub", "connected": False}

    _, remote = attach(settings, skills, hubs=Disconnected(), session_id="chat")
    for tools in (read_only, remote):
        assert not {"verify_goal_project", "deploy_goal_project", "check_goal_health", "retry_goal_deployment"} & tools.entries.keys()

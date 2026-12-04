import json
import subprocess
import sys
from pathlib import Path


def test_matched_workbench_trials_keep_failure_timing_and_unknown_usage(tmp_path):
    script = Path(__file__).resolve().parents[2] / "scripts/evaluation/workbench_trials.py"

    def write(name, data):
        destination = tmp_path / name
        destination.write_text(json.dumps(data), encoding="utf-8")
        return destination

    def cli(*args, expected=0):
        result = subprocess.run([sys.executable, str(script), *map(str, args)], capture_output=True, text=True, timeout=15)
        assert result.returncode == expected, result.stdout + result.stderr
        return result.stdout if expected == 0 else result.stderr

    (tmp_path / "config").mkdir()
    write("config/model.yaml", {"provider": "fake", "model": "fixture", "api_key": "fictional-private-setting"})
    case = write("case.json", {"id": "writer-reopen", "role": "request-writer", "prompts": ["Draft the fixture request."],
                               "checks": ["download_exists"], "budget_seconds": 20})
    events = [("run_started", 1, {"role_id": "request-writer", "model": "fixture", "provider": "fake"}),
              ("model_wait_started", 1.5, {}), ("model_wait_finished", 2, {"elapsed_ms": 500}),
              ("approval_required", 2.5, {"approval_id": "fixture"}),
              ("approval_resolved", 3.5, {"approval_id": "fixture"}), ("tool_started", 3.6, {}),
              ("completed", 4, {})]
    paths = []
    for label, passed in (("baseline", False), ("candidate", True)):
        state = write(label + "-run.json", {"id": label, "status": "completed", "events": [
            {"seq": index, "run_id": label, "type": kind, "time": timestamp, "data": data}
            for index, (kind, timestamp, data) in enumerate(events, 1)]})
        judge = write(label + "-observed.json", {"checks": {"download_exists": passed}, "stop_reason": "completed",
                                                "completion_claimed": True, "follow_ups": 0})
        output = tmp_path / (label + ".json")
        cli("record", "--case", case, "--observed", judge, "--run", state, "--build", label, "--repeat", "1",
            "--config-root", tmp_path, "--output", output)
        assert "fictional-private-setting" not in output.read_text(encoding="utf-8")
        paths.append(output)
    comparison = json.loads(cli("compare", *paths))
    first, second = comparison["baseline"], comparison["candidate"]
    assert first["false_completion"] is True and second["first_attempt_success"] is True
    assert first["runs"][0]["timing_ms"] == {"elapsed": 3000, "model_and_network": 500,
                                            "approval_wait": 1000, "other": 1500}
    assert first["runs"][0]["reported_tokens"]["total_tokens"] is None
    first_page = json.loads(state.read_text(encoding="utf-8"))
    first_page["events"].pop()
    incomplete = write("incomplete.json", first_page)
    failure = cli("record", "--case", case, "--observed", judge, "--run", incomplete, "--build", "truncated", "--repeat", "1",
                  "--config-root", tmp_path, "--output", tmp_path / "truncated.json", expected=2)
    assert "terminal event" in failure

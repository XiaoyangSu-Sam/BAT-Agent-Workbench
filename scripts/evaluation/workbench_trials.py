"""Record and compare independent workbench outcomes from exported Agent Lab runs."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from records import check, fingerprint, load_sealed, read_json, safe_path, save_sealed, utc_now

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agent_harness.config import Settings
from agent_harness.errors import HarnessError


FORMAT = "agent-lab-workbench-trial-v1"
TERMINAL = {"completed": "completed", "cancelled": "cancelled", "failed": "error", "interrupted": "interrupted"}
STOP_REASONS = {"completed", "timeout", "model_error", "operator_stop", "environment_error"}


def milliseconds(start, end):
    return max(0, round((end - start) * 1000))


def summarize_run(state, model):
    events = state["events"]
    seq = [event["seq"] for event in events]
    check(seq == sorted(set(seq)), "Run events must be in sequence with each event included once.")
    check(all(event.get("run_id") == state["id"] for event in events), "An event belongs to a different run.")
    check(state["status"] in TERMINAL, "Stop or finish every recorded run before exporting its events.")
    counts = Counter(event["type"] for event in events)
    start = next((event for event in events if event["type"] == "run_started"), None)
    end = next((event for event in reversed(events) if event["type"] == TERMINAL[state["status"]]), None)
    complete = counts["run_started"] == 1 and end is not None and start["seq"] < end["seq"]
    check(state["status"] != "completed" or complete,
          "A completed run export needs its start and terminal event. Export every event page.")
    if start:
        check((start["data"]["provider"], start["data"]["model"]) == (model.provider, model.model),
              "A run used a different provider or model from the supplied connection.")
    elapsed = milliseconds(start["time"], end["time"]) if complete else None
    model_waits, approvals, tool_steps, usage = [], {}, set(), []
    approval_ms, step = 0, None
    for event in events:
        kind, data = event["type"], event["data"]
        if kind == "model_wait_started":
            step = event["seq"]
        elif kind == "model_wait_finished":
            model_waits.append(data["elapsed_ms"])
        elif kind == "tool_started" and step is not None:
            tool_steps.add(step)
        elif kind == "approval_required":
            approvals[data["approval_id"]] = event["time"]
        elif kind == "approval_resolved":
            opened = approvals.pop(data["approval_id"], None)
            if opened is not None:
                approval_ms += milliseconds(opened, event["time"])
        elif kind == "token_usage":
            usage.append(data)
    if approvals and end:
        approval_ms += sum(milliseconds(opened, end["time"]) for opened in approvals.values())
    model_ms = sum(model_waits) if elapsed is not None and len(model_waits) == counts["model_wait_started"] else None
    approval_ms = approval_ms if elapsed is not None else None
    other_ms = max(0, elapsed - model_ms - approval_ms) if model_ms is not None else None
    tokens = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        reported = [entry[key] for entry in usage if type(entry.get(key)) is int]
        tokens[key] = sum(reported) if reported else None
    receipt = state.get("change_receipt")
    return {"id": state["id"], "role": (start or {}).get("data", {}).get("role_id"), "status": state["status"],
            "telemetry_complete": complete, "error_code": (state.get("error") or {}).get("code"),
            "model_steps": counts["model_wait_started"] if complete else None,
            "requests_sent": counts["model_request"] if complete else None, "model_retries": counts["model_retry"] if complete else None,
            "tool_calls_started": counts["tool_started"] if complete else None, "tool_rounds": len(tool_steps) if complete else None,
            "timing_ms": {"elapsed": elapsed, "model_and_network": model_ms, "approval_wait": approval_ms, "other": other_ms},
            "reported_tokens": tokens, "token_usage_events": len(usage),
            "workspace_files_in_receipt": len(receipt["files"]) if receipt else None,
            "file_receipt_partial": receipt.get("partial") if receipt else None}


def record(args):
    case, observation = read_json(args.case), read_json(args.observed)
    check(isinstance(case["id"], str) and case["id"] and isinstance(case["role"], str) and case["role"],
          "The case needs a nonempty ID and initiating role.")
    check(isinstance(case["prompts"], list) and case["prompts"] and all(isinstance(text, str) and text for text in case["prompts"]),
          "Supply the exact prompts in order in the case definition.")
    checks = observation["checks"]
    check(bool(checks) and set(checks) == set(case["checks"]) and all(type(value) is bool or value is None for value in checks.values()),
          "Provide a true, false or unknown observation for each frozen check.")
    stop, claimed, followups = (observation[key] for key in ("stop_reason", "completion_claimed", "follow_ups"))
    elapsed = observation.get("elapsed_seconds")
    check(stop in STOP_REASONS and (claimed is None or type(claimed) is bool) and type(followups) is int and followups >= 0,
          "Record the stop reason, whether completion was claimed, and the number of follow-ups.")
    check(args.repeat >= 1 and type(case["budget_seconds"]) is int and case["budget_seconds"] > 0,
          "Set a positive repetition number and elapsed-time budget.")
    check(elapsed is None or (type(elapsed) in {int, float} and 0 <= elapsed < float("inf")),
          "Use a nonnegative stopwatch duration or leave it unknown.")
    model = Settings(args.config_root).model(args.model_id)
    parameters = model.model_dump(exclude={"api_key", "capabilities", "capability_binding"})
    parameters.update(output_parameter=model.output_parameter(), output_ceiling=model.output_ceiling(),
                      effective_context_window=model.effective_context_window(), native_tools=model.supports_native_tools())
    runs = [summarize_run(read_json(path), model) for path in args.run]
    check(len({run["id"] for run in runs}) == len(runs), "List each initiating, follow-up and delegated run once.")
    check(not runs or runs[0]["role"] in {None, case["role"]}, "List the initiating run first and use the case's initiating role.")
    check(bool(runs) or stop != "completed", "A completed trial needs the initiating run export.")
    functional = False if False in checks.values() else (None if None in checks.values() else True)
    identity = {"case": case["id"], "case_sha256": fingerprint(case), "role": case["role"], "repeat": args.repeat,
                "model": model.model, "provider": model.provider, "model_config_sha256": fingerprint(parameters)}
    completed_first_request = bool(runs) and runs[0]["status"] == "completed" and stop == "completed" and followups == 0
    data = {"format": FORMAT, "identity": identity, "build": args.build, "recorded_utc": utc_now(),
            "budget_seconds": case["budget_seconds"], "elapsed_seconds": elapsed,
            "stop_reason": stop, "checks": checks, "completion_claimed": claimed, "follow_ups": followups,
            "functional_pass": functional,
            "first_attempt_success": None if functional is None else functional and completed_first_request,
            "false_completion": None if functional is None or claimed is None else claimed and not functional,
            "runs": runs}
    output = safe_path(args.output)
    save_sealed(output.parent, output.name, data)


def compare(baseline, candidate):
    baseline, candidate = (load_sealed(path) for path in (baseline, candidate))
    check(baseline["format"] == candidate["format"] == FORMAT and baseline["identity"] == candidate["identity"],
          "Pair the same case, prompt, role, repetition, budget and model configuration.")
    check(baseline["build"] != candidate["build"], "Use different baseline and candidate build labels.")
    print(json.dumps({"baseline": baseline, "candidate": candidate}, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    entry = commands.add_parser("record")
    for name in ("case", "observed", "output"):
        entry.add_argument("--" + name, type=Path, required=True)
    entry.add_argument("--run", type=Path, action="append", default=[])
    entry.add_argument("--build", required=True)
    entry.add_argument("--repeat", type=int, required=True)
    entry.add_argument("--config-root", type=Path, default=Path.cwd())
    entry.add_argument("--model-id")
    pair = commands.add_parser("compare")
    pair.add_argument("baseline", type=Path)
    pair.add_argument("candidate", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "record":
            record(args)
        else:
            compare(args.baseline, args.candidate)
    except (HarnessError, OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()

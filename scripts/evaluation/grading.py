"""Score frozen records and compare matched trials without contacting a model."""
from collections import Counter, defaultdict
from itertools import combinations
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time

from records import (
    AIDER_REVISION, FORMAT, GROUPS, PACK, SOURCES, catalog, changed_files, check, digest,
    disjoint, fingerprint, load_plan, load_sealed, marker, read_json, safe_path, utc_now,
    validate_files, write_json, write_text,
)


def run_checks(files, verifier, expected_tests, timeout, scratch):
    with tempfile.TemporaryDirectory(prefix="verify-", dir=scratch) as folder:
        root = Path(folder)
        work = root / "work"
        work.mkdir()
        for name, content in files.items():
            write_text(work / name, content)
        private_verifier = root / "checks.py"
        private_verifier.write_bytes(verifier)
        result = root / "result.json"
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if k in os.environ}
        env.update(TEMP=folder, TMP=folder, TMPDIR=folder)
        started = time.monotonic()
        try:
            child = subprocess.run(
                [sys.executable, "-I", "-S", "-B", str(PACK / "verify_submission.py"),
                 str(work), str(private_verifier), str(result), str(expected_tests)],
                cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=timeout, check=False,
            )
        except subprocess.TimeoutExpired:
            if result.with_suffix(".started").is_file():
                row = {"status": "solution_failure", "reason": "verifier_timeout"}
            else:
                row = {"status": "infrastructure_error", "reason": "verifier_startup_timeout"}
        else:
            if child.returncode or not result.is_file():
                if result.with_suffix(".started").is_file():
                    row = {"status": "solution_failure", "reason": "solution_terminated_verifier"}
                else:
                    row = {"status": "infrastructure_error", "reason": "verifier_startup_failed"}
            else:
                row = read_json(result, 1024 * 1024)
                check(row["status"] in {"passed", "solution_failure", "infrastructure_error"}
                      and type(row["tests_run"]) is int and isinstance(row["failed_checks"], list),
                      "Invalid verifier receipt.")
                check(row["status"] != "passed" or 0 < row["tests_run"] == expected_tests
                      and not row["failed_checks"], "Invalid passing receipt.")
        row["grading_seconds"] = round(time.monotonic() - started, 3)
        return row


def budget_status(plan, frozen):
    usage = frozen["usage"]
    for key in ("input_tokens", "output_tokens", "total_tokens", "tool_calls", "delegated_runs"):
        value = usage[key]
        check(value is None or type(value) is int and value >= 0, "Invalid usage amount.")
    elapsed = frozen["elapsed_seconds"]
    check(type(elapsed) in (int, float) and math.isfinite(elapsed) and elapsed >= 0,
          "Invalid elapsed time.")
    if elapsed > plan["budget_seconds"]:
        return "over_budget"
    if plan["token_budget"] is not None:
        if usage["total_tokens"] is None:
            return "unknown"
        if usage["total_tokens"] > plan["token_budget"]:
            return "over_budget"
    return "within_budget"


def grade_one(path, timeout, scratch):
    row = {"case": None, "source": None, "trial": None, "group": None,
           "status": "infrastructure_error", "reason": "invalid_record",
           "tests_run": None, "grading_seconds": None, "budget_status": None,
           "qualified_pass": None}
    try:
        attempt = safe_path(path)
        plan, _, starter, verifier = load_plan(attempt)
        row.update({key: plan[key] for key in (
            "case", "source", "trial", "group", "case_sha256", "prompt_sha256",
            "budget_seconds", "token_budget", "user_prompt_budget",
        )})
        row["attempt_id"] = plan["id"]
        expected_marker = marker(plan)
        timing = load_sealed(attempt / "start.json")
        frozen = load_sealed(attempt / "submission.json")
        for record in (timing, frozen):
            check(all(record.get(k) == v for k, v in expected_marker.items()),
                  "Record belongs to another attempt.")
        check(frozen["start_sha256"] == fingerprint(timing), "Submission is bound to a different start.")
        validate_files(frozen["files"])
        row.update({key: frozen[key] for key in (
            "model", "client_version", "run_ref", "usage", "usage_source", "elapsed_seconds",
            "elapsed_source", "captured_utc", "stop_reason",
        )})
        row.update(started_utc=timing["started_utc"], submission_sha256=fingerprint(frozen),
                   files_sha256=fingerprint(frozen["files"]), budget_status=budget_status(plan, frozen),
                   changes=changed_files(starter, frozen["files"]))
        if frozen["provider_error"] is not None:
            row.update(reason="provider_error", detail=frozen["provider_error"])
        else:
            row.update(run_checks(frozen["files"], verifier, catalog()[plan["case"]]["tests"], timeout, scratch))
            if row["status"] != "infrastructure_error" and row["budget_status"] != "unknown":
                row["qualified_pass"] = row["status"] == "passed" and row["budget_status"] == "within_budget"
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, RecursionError) as error:
        # A missing transferred file often carries an operator's absolute path in the exception.
        detail = type(error).__name__ if isinstance(error, OSError) else str(error)
        row.update(status="infrastructure_error", reason="invalid_record_or_grader", detail=detail[:300])
    return row


def paired_results(rows):
    trials = defaultdict(dict)
    summaries = []
    for row in rows:
        if row["source"] in SOURCES:
            trials[(row["group"], row["case"], row["trial"])][row["source"]] = row
    for group in GROUPS:
        for left, right in combinations(SOURCES, 2):
            counts = dict(comparable=0, left_only=0, right_only=0, both_passed=0, both_failed=0,
                          incomplete_or_ineligible=0)
            for (group_id, _, _), entries in trials.items():
                if group_id != group:
                    continue
                a, b = entries.get(left), entries.get(right)
                controls = ("case_sha256", "prompt_sha256", "budget_seconds", "token_budget", "user_prompt_budget")
                if a is None or b is None or a["qualified_pass"] is None or b["qualified_pass"] is None or any(
                    a[k] != b[k] for k in controls
                ):
                    counts["incomplete_or_ineligible"] += 1
                    continue
                counts["comparable"] += 1
                if a["qualified_pass"] and b["qualified_pass"]:
                    counts["both_passed"] += 1
                elif a["qualified_pass"]:
                    counts["left_only"] += 1
                elif b["qualified_pass"]:
                    counts["right_only"] += 1
                else:
                    counts["both_failed"] += 1
            summaries.append({"group": group, "left": left, "right": right, **counts})
    return summaries


def summarize(rows):
    summaries = []
    for group in GROUPS:
        for source in SOURCES:
            selected = [r for r in rows if r["group"] == group and r["source"] == source]
            counts = Counter(r["status"] for r in selected)
            elapsed = [r["elapsed_seconds"] for r in selected if r.get("elapsed_seconds") is not None]
            tokens = [r["usage"]["total_tokens"] for r in selected if r.get("usage", {}).get("total_tokens") is not None]
            summaries.append({"group": group, "source": source, "attempts": len(selected),
                              "passed": counts["passed"], "solution_failures": counts["solution_failure"],
                              "infrastructure_errors": counts["infrastructure_error"],
                              "graded": counts["passed"] + counts["solution_failure"],
                              "qualified_passes": sum(r["qualified_pass"] is True for r in selected),
                              "budget_unknown": sum(r["budget_status"] == "unknown" for r in selected),
                              "elapsed_observations": len(elapsed),
                              "median_elapsed_seconds": statistics.median(elapsed) if elapsed else None,
                              "token_observations": len(tokens),
                              "median_total_tokens": statistics.median(tokens) if tokens else None})
    return summaries


def readable(report):
    rows = report["results"]
    lines = ["# Offline coding comparison", "", "Raw passes use all pinned checks. A budget-qualified pass also meets the declared attempt limits. Missing or damaged records and endpoint failures have separate infrastructure counts. An em dash denotes missing data.", ""]
    for group in GROUPS:
        lines += [f"## {group}", "", "| Source | Raw passes / graded | Qualified passes | Infrastructure errors | Median seconds | Median total tokens |",
                  "| --- | ---: | ---: | ---: | ---: | ---: |"]
        for row in report["summaries"]:
            if row["group"] == group:
                elapsed = row["median_elapsed_seconds"]
                tokens = row["median_total_tokens"]
                lines.append(f"| {row['source']} | {row['passed']} / {row['graded']} | {row['qualified_passes']} | "
                             f"{row['infrastructure_errors']} | {round(elapsed, 2) if elapsed is not None else '—'} | "
                             f"{tokens if tokens is not None else '—'} |")
        lines += ["", "| Case / trial | " + " | ".join(SOURCES) + " |", "| --- | --- | --- | --- | --- |"]
        cases = sorted({(r["case"], r["trial"]) for r in rows if r["group"] == group})
        for case, trial in cases:
            cells = {}
            for r in rows:
                if r["case"] == case and r["trial"] == trial:
                    label = r["status"] + (" (" + r["reason"] + ")" if r["status"] != "passed" else "")
                    if r["budget_status"] in {"over_budget", "unknown"}:
                        label += " / " + r["budget_status"]
                    cells[r["source"]] = label
            lines.append(f"| {case} / {trial} | " + " | ".join(cells.get(s, "—") for s in SOURCES) + " |")
        lines += ["", "| Paired sources | Eligible trials | Left only | Right only | Both passed | Both failed | Missing / ineligible |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for p in report["pairs"]:
            if p["group"] == group:
                lines.append(f"| {p['left']} / {p['right']} | {p['comparable']} | {p['left_only']} | "
                             f"{p['right_only']} | {p['both_passed']} | {p['both_failed']} | {p['incomplete_or_ineligible']} |")
        lines.append("")
        details = [r for r in rows if r["group"] == group and r.get("usage") is not None]
        if details:
            lines += ["| Case / trial | Source | Model | Seconds / limit | Clock | Tokens in / out / total | Tools |",
                      "| --- | --- | --- | ---: | --- | --- | ---: |"]
            for r in details:
                model = (r["model"] or "—").replace("|", "&#124;")
                usage = r["usage"]
                tokens = " / ".join("—" if usage[k] is None else str(usage[k])
                                    for k in ("input_tokens", "output_tokens", "total_tokens"))
                tools = usage["tool_calls"] if usage["tool_calls"] is not None else "—"
                lines.append(f"| {r['case']} / {r['trial']} | {r['source']} | {model} | "
                             f"{r['elapsed_seconds']:.2f} / {r['budget_seconds']} | {r['elapsed_source']} | {tokens} | {tools} |")
            lines.append("")
    orphan = [r for r in rows if r["source"] is None]
    if orphan:
        lines += [f"Unassigned infrastructure errors: {len(orphan)}. See report.json for input order and details.", ""]
    lines.append("The JSON report includes submission hashes, individual failed checks, models, timing provenance and available usage.")
    return "\n".join(lines) + "\n"


def grade(args):
    out = safe_path(args.output)
    disjoint(out, PACK)
    for attempt in args.attempts:
        disjoint(out, safe_path(attempt))
    out.mkdir(parents=True, exist_ok=False)
    rows = [grade_one(a, args.timeout, out) for a in args.attempts]
    identities = Counter((r["case"], r["source"], r["trial"]) for r in rows if r["source"] is not None)
    for row in rows:
        if identities[(row["case"], row["source"], row["trial"])] > 1:
            row.update(status="infrastructure_error", reason="duplicate_case_source_trial", qualified_pass=None)
    report = {"format": FORMAT, "graded_utc": utc_now(), "python_version": platform.python_version(),
              "aider_revision": AIDER_REVISION, "timeout_seconds": args.timeout,
              "grader_sha256": fingerprint({name: digest((PACK / name).read_bytes()) for name in
                                           ("offline_eval.py", "records.py", "grading.py", "verify_submission.py")}),
              "catalog_sha256": fingerprint(catalog()), "results": rows,
              "summaries": summarize(rows), "pairs": paired_results(rows)}
    write_json(out / "report.json", report)
    write_text(out / "report.md", readable(report))
    statuses = Counter(r["status"] for r in rows)
    print(f"{statuses['passed']} passed, {statuses['solution_failure']} solution failures, "
          f"{statuses['infrastructure_error']} infrastructure errors. Reports: {out}")
    return 2 if statuses["infrastructure_error"] else int(bool(statuses["solution_failure"]))

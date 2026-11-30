"""Optional offline Pydantic Evals view of scores already produced by offline_eval.py."""
import argparse
import os
from pathlib import Path
import sys

from records import FORMAT, GROUPS, check, read_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    # The adapter only replays local scores. Disable trace export even if the operator
    # normally uses a tracing service in this Python environment.
    os.environ["OTEL_SDK_DISABLED"] = "true"
    os.environ["LOGFIRE_SEND_TO_LOGFIRE"] = "false"
    try:
        from pydantic_evals import Case, Dataset
        from pydantic_evals.evaluators import EqualsExpected
    except ImportError:
        parser.exit(2, "Optional package pydantic-evals is unavailable in this interpreter. "
                    "The standard JSON and Markdown reports are ready to use.\n")
    report = read_json(args.report)
    check(report["format"] == FORMAT and isinstance(report["results"], list), "Unknown report format.")
    rows = report["results"]
    print(f"Infrastructure errors excluded from functional assertions: "
          f"{sum(row['status'] == 'infrastructure_error' for row in rows)}")
    for group in GROUPS:
        cases = []
        for row in rows:
            if row["group"] == group and row["status"] in {"passed", "solution_failure"}:
                cases.append(Case(
                    name=f"{row['source']}/{row['case']}/{row['trial']}",
                    inputs=row["status"], expected_output="passed",
                    metadata={key: row.get(key) for key in (
                        "source", "case", "trial", "model", "submission_sha256", "elapsed_seconds",
                        "budget_status", "qualified_pass", "usage",
                    )},
                ))
        if cases:
            dataset = Dataset(name=group, cases=cases, evaluators=[EqualsExpected()])
            def frozen_status(value: str) -> str:
                return value
            print(group)
            dataset.evaluate_sync(frozen_status).print(include_output=True, include_durations=False)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, KeyError, ValueError, TypeError) as error:
        sys.exit(f"Invalid offline report: {error}")

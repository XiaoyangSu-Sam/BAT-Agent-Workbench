"""Prepare, freeze and grade matched coding attempts using Python 3.11+ and its standard library."""
import argparse
from pathlib import Path
import sys

from grading import grade
from records import GROUPS, SOURCES, capture, catalog, nonnegative, positive, prepare, seconds, start


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List the pinned cases by group")
    p = commands.add_parser("prepare", help="Create a new candidate folder and separate operator record")
    p.add_argument("case", metavar="CASE")
    p.add_argument("source", choices=SOURCES)
    p.add_argument("--workspace", required=True, type=Path)
    p.add_argument("--attempt", required=True, type=Path)
    p.add_argument("--trial", type=positive, default=1)
    p.add_argument("--budget-seconds", type=positive, default=900, help="Wall-clock limit for the whole attempt")
    p.add_argument("--token-budget", type=positive, help="Optional total input + output limit across all participants")
    p = commands.add_parser("start", help="Start the operator timer immediately before sending the common prompt")
    p.add_argument("attempt", type=Path)
    p = commands.add_parser("capture", help="Freeze a complete UTF-8 workspace snapshot and available measurements")
    p.add_argument("attempt", type=Path)
    p.add_argument("--workspace", required=True, type=Path)
    p.add_argument("--model", help="Model or deployment label displayed by the producing tool")
    p.add_argument("--client-version", help="Agentlab build or VS Code and Copilot version labels")
    p.add_argument("--run-ref", help="Optional nonsecret session or run identifier")
    p.add_argument("--elapsed-seconds", type=seconds, help="Operator stopwatch duration, excluding transfer delay")
    p.add_argument("--input-tokens", type=nonnegative)
    p.add_argument("--output-tokens", type=nonnegative)
    p.add_argument("--total-tokens", type=nonnegative)
    p.add_argument("--tool-calls", type=nonnegative)
    p.add_argument("--delegated-runs", type=nonnegative, help="Observed count of child runs across the attempt")
    p.add_argument("--stop-reason", choices=("completed", "time_limit", "token_limit"), default="completed")
    p.add_argument("--provider-error", help="Record infrastructure failure such as an unavailable endpoint")
    p = commands.add_parser("grade", help="Run pristine checks and write paired JSON and Markdown reports")
    p.add_argument("attempts", nargs="+", type=Path)
    p.add_argument("--output", required=True, type=Path, help="New report directory, outside every attempt")
    p.add_argument("--timeout", type=positive, default=30, help="Separate seconds limit for each verifier process")
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            cases = catalog()
            for group in GROUPS:
                print(group)
                for slug, item in cases.items():
                    if item["group"] == group:
                        print(f"  {slug} ({item['tests']} checks)")
        elif args.command == "prepare":
            prepare(args)
        elif args.command == "start":
            start(args.attempt)
        elif args.command == "capture":
            capture(args)
        elif args.command == "grade":
            return grade(args)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Evaluation error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

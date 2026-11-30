"""Run one trusted unittest module against a staged submission in an isolated interpreter."""
import importlib.util
from pathlib import Path
import json
import sys
import unittest


def main():
    work, verifier, result_path, expected = sys.argv[1:]
    result_path = Path(result_path)
    # Import the test framework before exposing solution modules. Do not discover tests
    # from the candidate tree, where the participant can create files with any name.
    result_path.with_suffix(".started").write_text("started", encoding="ascii")
    sys.path.append(work)
    outcome = {"status": "solution_failure", "reason": "solution_import",
               "tests_run": 0, "failed_checks": []}
    try:
        spec = importlib.util.spec_from_file_location("bat_pristine_checks", verifier)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        suite = unittest.defaultTestLoader.loadTestsFromModule(module)
        count = suite.countTestCases()
        if count == 0 or count != int(expected):
            outcome.update(status="infrastructure_error", reason="test_inventory_mismatch")
        else:
            result = unittest.TestResult()
            suite.run(result)
            outcome.update(tests_run=result.testsRun, reason="checks_failed")
            for test, details in result.errors + result.failures + result.skipped:
                tail = details.strip().splitlines()
                outcome["failed_checks"].append({"test": test.id(), "message": tail[-1][:300] if tail else ""})
            if result.testsRun != count:
                outcome.update(status="solution_failure", reason="incomplete_test_run")
            elif result.wasSuccessful() and not (result.skipped or result.expectedFailures):
                outcome.update(status="passed", reason="all_checks_passed")
    except BaseException as error:
        outcome["failed_checks"].append({"test": "load_and_run", "message": f"{type(error).__name__}: {error}"[:300]})
    result_path.write_text(json.dumps(outcome, ensure_ascii=True), encoding="ascii")


if __name__ == "__main__":
    main()

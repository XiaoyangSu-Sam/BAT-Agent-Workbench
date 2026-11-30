"""Acceptance tests for the portable coding comparison, including file transfers."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "scripts" / "evaluation" / "offline_eval.py"


class OfflineEvaluationTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)

    def cli(self, *args, expected=0):
        result = subprocess.run(
            [sys.executable, str(CLI), *map(str, args)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def prepare(self, slug="window-report", source="bat-coding", trial=1):
        attempt = self.base / f"record-{slug}-{source}-{trial}"
        workspace = self.base / f"candidate-{slug}-{source}-{trial}"
        self.cli("prepare", slug, source, "--workspace", workspace, "--attempt", attempt,
                 "--trial", trial, "--budget-seconds", 300)
        return attempt, workspace

    def capture(self, attempt, workspace, *extra):
        self.cli("start", attempt)
        self.cli("capture", attempt, "--workspace", workspace, "--elapsed-seconds", 3, *extra)

    def grade(self, *attempts, name="report", expected=0, extra=()):
        out = self.base / name
        self.cli("grade", *attempts, "--output", out, *extra, expected=expected)
        self.assertTrue((out / "report.md").is_file())
        return json.loads((out / "report.json").read_text(encoding="utf-8"))

    def test_public_workspace_excludes_grader_and_reference_material(self):
        attempt, workspace = self.prepare("book-store")
        self.assertEqual({p.name for p in workspace.iterdir()},
                         {"TASK.md", "book_store.py", "ATTEMPT.json"})
        self.assertNotIn("example.py", (workspace / "TASK.md").read_text(encoding="utf-8"))
        self.assertTrue((attempt / "prompt.txt").is_file())
        self.cli("prepare", "wordy", "bat-team", "--workspace", workspace,
                 "--attempt", self.base / "unused", expected=2)
        self.assertFalse((self.base / "unused").exists())

    def test_capture_requires_matching_attempt_and_freezes_all_source_edits(self):
        attempt, workspace = self.prepare("transpose")
        other, other_workspace = self.prepare("transpose", "copilot-ide")
        self.cli("start", attempt)
        self.cli("capture", attempt, "--workspace", other_workspace, expected=2)
        self.assertFalse((attempt / "submission.json").exists())
        (workspace / "transpose.py").unlink()
        (workspace / "notes.txt").write_text("test a replacement\n", encoding="utf-8")
        self.cli("capture", attempt, "--workspace", workspace)
        self.cli("capture", attempt, "--workspace", workspace, expected=2)
        self.capture(other, other_workspace)
        result = self.grade(attempt, other, expected=1)
        first = next(row for row in result["results"] if row["source"] == "bat-coding")
        self.assertEqual(first["changes"]["deleted"], ["transpose.py"])
        self.assertEqual(first["changes"]["created"], ["notes.txt"])
        self.assertEqual(first["status"], "solution_failure")
        pair = next(p for p in result["pairs"] if p["left"] == "bat-coding"
                    and p["right"] == "copilot-ide" and p["group"] == "aider-polyglot-python")
        self.assertEqual((pair["comparable"], pair["both_failed"]), (1, 1))

    def test_grade_uses_frozen_bytes_and_pristine_checks_even_with_local_test_files(self):
        attempt, workspace = self.prepare("transpose", "copilot-ide")
        (workspace / "transpose.py").write_text(
            "def transpose(text):\n"
            "    rows = text.splitlines()\n"
            "    return '\\n'.join(''.join(row[i:i+1] or ' ' for row in rows[:"
            "max(j+1 for j,row in enumerate(rows) if len(row)>i)]) "
            "for i in range(max(map(len, rows), default=0)))\n",
            encoding="utf-8",
        )
        (workspace / "checks.py").write_text("raise AssertionError('candidate file')\n")
        self.capture(attempt, workspace, "--model", "example-model", "--input-tokens", 12)
        shutil.rmtree(workspace)
        first = self.grade(attempt)
        second = self.grade(attempt, name="repeat")
        row = first["results"][0]
        self.assertEqual((row["status"], row["source"], row["usage"]["input_tokens"]),
                         ("passed", "copilot-ide", 12))
        self.assertGreater(row["tests_run"], 0)
        self.assertEqual(row["submission_sha256"], second["results"][0]["submission_sha256"])
        self.assertEqual(row["elapsed_source"], "operator")
        self.assertIsNone(row["usage"]["output_tokens"])

    def test_damaged_or_swapped_transfer_is_an_infrastructure_error(self):
        attempt, workspace = self.prepare("wordy")
        other, other_workspace = self.prepare("wordy", "copilot-ide")
        self.capture(attempt, workspace)
        self.capture(other, other_workspace)
        shutil.copyfile(other / "submission.json", attempt / "submission.json")
        result = self.grade(attempt, expected=2)
        self.assertEqual(result["results"][0]["status"], "infrastructure_error")
        (attempt / "submission.json").write_text("{", encoding="utf-8")
        result = self.grade(attempt, name="truncated", expected=2)
        self.assertEqual(result["results"][0]["status"], "infrastructure_error")

    def test_timeout_and_upstream_service_outage_have_different_outcomes(self):
        attempt, workspace = self.prepare("transpose")
        (workspace / "transpose.py").write_text("def transpose(text):\n    while True:\n        pass\n")
        self.capture(attempt, workspace)
        other, other_workspace = self.prepare("transpose", "bat-team")
        self.capture(other, other_workspace, "--provider-error", "Endpoint unavailable")
        rows = self.grade(attempt, other, expected=2, extra=("--timeout", 1))["results"]
        self.assertCountEqual([(row["status"], row["reason"]) for row in rows],
                              [("solution_failure", "verifier_timeout"),
                               ("infrastructure_error", "provider_error")])

    def test_missing_submission_and_invalid_label_never_receive_a_score(self):
        attempt, workspace = self.prepare("wordy")
        self.cli("capture", attempt, "--workspace", workspace, expected=2)
        self.assertEqual(self.grade(attempt, expected=2)["results"][0]["status"], "infrastructure_error")
        other = self.base / "unknown-source"
        self.cli("prepare", "wordy", "copilot-api", "--workspace", other,
                 "--attempt", self.base / "x", expected=2)
        self.assertFalse(other.exists())

    def test_copied_pack_and_control_text_accept_windows_line_endings(self):
        copied = self.base / "evaluation"
        shutil.copytree(CLI.parent, copied)
        case = copied / "cases" / "aider-polyglot-python" / "wordy"
        for source in (case / "checks.py", case / "instructions.md", case / "starter" / "wordy.py"):
            source.write_bytes(source.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        candidate, record = self.base / "candidate", self.base / "record"
        def invoke(*args):
            subprocess.run([sys.executable, str(copied / CLI.name), *map(str, args)], check=True, capture_output=True, timeout=20)
        invoke("prepare", "wordy", "bat-general", "--workspace", candidate, "--attempt", record)
        for source in (record / "prompt.txt", candidate / "TASK.md"):
            source.write_bytes(source.read_bytes().replace(b"\n", b"\r\n"))
        invoke("start", record)
        invoke("capture", record, "--workspace", candidate)
        self.assertTrue((record / "submission.json").is_file())

    def test_modified_common_prompt_cannot_start_a_paired_run(self):
        attempt, _ = self.prepare("wordy")
        (attempt / "prompt.txt").write_text("different instructions", encoding="utf-8")
        self.cli("start", attempt, expected=2)
        self.assertFalse((attempt / "start.json").exists())

    def test_zero_check_verifier_never_reports_success(self):
        verifier = self.base / "empty_checks.py"
        verifier.write_text("import unittest\n", encoding="utf-8")
        receipt = self.base / "receipt.json"
        subprocess.run([sys.executable, "-I", "-S", "-B", str(CLI.with_name("verify_submission.py")),
                        str(self.base), str(verifier), str(receipt), "1"], check=True, timeout=10)
        result = json.loads(receipt.read_text())
        self.assertEqual((result["status"], result["tests_run"]), ("infrastructure_error", 0))

    def test_declared_time_and_unknown_token_usage_control_pair_eligibility(self):
        a, wa = self.prepare("wordy", "bat-general")
        self.cli("start", a)
        self.cli("capture", a, "--workspace", wa, "--elapsed-seconds", 301)
        b, wb = self.base / "record-token", self.base / "work-token"
        self.cli("prepare", "wordy", "bat-coding", "--attempt", b, "--workspace", wb,
                 "--budget-seconds", 300, "--token-budget", 3000)
        self.capture(b, wb)
        report = self.grade(a, b, expected=1)
        self.assertEqual([r["budget_status"] for r in report["results"]], ["over_budget", "unknown"])
        pair = next(p for p in report["pairs"] if p["left"] == "bat-general" and
                    p["right"] == "bat-coding" and p["group"] == "aider-polyglot-python")
        self.assertEqual((pair["comparable"], pair["incomplete_or_ineligible"]), (0, 1))

    def test_changed_task_and_nontext_file_each_block_freezing(self):
        attempt, workspace = self.prepare("phone-number")
        self.cli("start", attempt)
        brief = workspace / "TASK.md"
        original = brief.read_bytes()
        brief.write_text("changed", encoding="utf-8")
        self.cli("capture", attempt, "--workspace", workspace, expected=2)
        brief.write_bytes(original)
        (workspace / "binary.dat").write_bytes(bytes([0, 255]))
        self.cli("capture", attempt, "--workspace", workspace, expected=2)
        self.assertFalse((attempt / "submission.json").exists())


if __name__ == "__main__":
    unittest.main()

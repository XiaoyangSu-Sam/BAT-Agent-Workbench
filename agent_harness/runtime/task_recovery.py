"""Bounded reconsideration after a failed tool call in an ordinary agent turn."""
import json
import re
from pathlib import Path

from ..errors import HarnessError


_NEXT_ACTION = (
    "The preceding operation failed. Inspect its actual result. Use an available, authorized read-only "
    "diagnostic or a different applicable route before giving up. Continue the original task and verify "
    "its outcome after resolving the prerequisite. Respect the current role, denials and Stop. For an "
    "uncertain write, read back its effect before any further change. If a required fact or authorization "
    "only the operator can supply is missing, ask a concrete question and wait for their answer."
)
_INPUT_DIRECTIVE = re.compile(
    r"(?:please (?:provide|supply|choose|select|confirm|authorize|approve|specify)\b|"
    r"请(?:提供|确认|授权|选择|告知|指定))", re.I
)


def requested_input(text):
    """Keep the operator-facing request without endorsing a preceding unverified completion."""
    if not isinstance(text, str):
        return ""
    sentences = re.split(r"(?<=[.!?])\s+|(?<=[。！？])\s*|\n+", text.strip())
    for sentence in sentences:
        if sentence.endswith(("?", "？")) or _INPUT_DIRECTIVE.match(sentence):
            return text[text.index(sentence):].strip()
    return ""


class TaskRecovery:
    def __init__(self):
        self.failed = {}
        self.problem = ""
        self.reconsidered = False
        self.revision = 0
        self.diagnostic = None
        self.diagnostics_run = set()
        self.uncertain = False
        self.question = ""
        self.failure_step = None
        self.failed_tool = ""

    @staticmethod
    def signature(name, args):
        if name == "list_files" and args == {}:
            args = {"path": "."}
        return (name, json.dumps(args, sort_keys=True, separators=(",", ":")))

    def check_retry(self, name, args, kind):
        if self.uncertain and kind != "read":
            raise HarnessError("recovery_already_attempted",
                               "The previous action has an uncertain outcome. Verify its effect before another change.",
                               "tool")
        signature = self.signature(name, args)
        if self.diagnostic and name == self.diagnostic[0] and signature in self.diagnostics_run:
            raise HarnessError("recovery_already_attempted", "This diagnostic has already run. Use its result.", "tool")
        failure = self.failed.get(signature)
        if failure is None:
            return
        revision, retryable, uncertain, retried = failure
        if uncertain or retried or (revision == self.revision and not retryable):
            raise HarnessError("recovery_already_attempted",
                               "This attempt already failed. Inspect the outcome or choose a different authorized route.",
                               "tool")
        self.failed[signature] = (revision, retryable, uncertain, True)

    def take_diagnostic(self, entries):
        if not self.diagnostic:
            return None
        name, args = self.diagnostic
        signature = self.signature(name, args)
        if (signature in self.diagnostics_run or signature in self.failed
                or entries.get(name, {}).get("kind") != "read"):
            return None
        return name, args

    def record(self, name, args, kind, output, *, step=None):
        if self.diagnostic and self.diagnostic[0] == name and isinstance(args, dict):
            # Probing a prerequisite does not deliver the original task.
            self.diagnostics_run.add(self.signature(name, args))
            return
        if self.uncertain:
            # A changed control token, file version or ticket is not a receipt for the original effect.
            return
        result = output.get("result")
        error = output.get("error")
        if error and error["code"] in {"run_steered", "recovery_already_attempted"}:
            return
        if error and error.get("stage") == "team":
            # Scope approval, revision inspection and delegation are resolved by the team workflow.
            self.problem = self.question = ""
            self.diagnostic = None
            self.reconsidered = False
            return
        uncertain = bool(error and error.get("code", "").endswith("_outcome_unknown"))
        if isinstance(result, dict) and result.get("timed_out") and "exit_code" in result:
            uncertain = True
            error = {"message": "The process timed out. Its effects need verification."}
        elif isinstance(result, dict) and "exit_code" in result and result.get("ok") is False:
            error = {"message": f"The process reported exit code {result['exit_code']}."}
        elif name == "git_apply" and isinstance(result, dict) and result.get("outcome") in {"uncertain", "rejected"}:
            uncertain = result["outcome"] == "uncertain"
            error = {"message": result["message"]}
        if error:
            key = self.signature(name, args)
            retried = key in self.failed
            self.failed[key] = (self.revision, kind == "read" and error.get("retryable") is True, uncertain, retried)
            self.problem = f"{name}: {error['message']}"
            self.failure_step, self.failed_tool = step, name
            self.diagnostic = None
            self.uncertain = uncertain
            if uncertain and name in {"computer_act", "computer_download"}:
                self.diagnostic = ("computer_observe", {})
            if uncertain and name == "git_apply":
                self.diagnostic = ("git_status", {})
            path = args.get("path") if isinstance(args, dict) else None
            if isinstance(path, str):
                if name in {"read_file", "read_document"} and error.get("code") == "file_not_found":
                    self.diagnostic = ("list_files", {"path": str(Path(path).parent)})
                if name in {"write_file", "edit_file"} and error.get("code") == "file_conflict":
                    self.diagnostic = ("read_file", {"path": path})
        else:
            if step is not None and step == self.failure_step and name != self.failed_tool:
                # An unrelated call in the same batch was chosen before its sibling failed.
                return
            if kind in {"write", "execute", "git_write", "mcp_write", "browser_action"}:
                self.revision += 1
                self.diagnostics_run.clear()
            self.problem = ""
            self.question = ""
            self.reconsidered = False
            self.diagnostic = None

    def guidance(self):
        return _NEXT_ACTION if self.problem else ""

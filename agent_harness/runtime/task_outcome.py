"""Exchange the operator's objective and observed evidence with the model during an ordinary task."""
import re
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from ..errors import HarnessError
from .compaction import fit_text


TOOL = "report_task_outcome"
_UNVERIFIED_INABILITY = re.compile(
    r"^\s*(?:(?:unfortunately|sorry)[,，\s]+)?"
    r"(?:i\s+(?:cannot|can['’]t|am unable to|(?:do not|don['’]t) have access)\b"
    r"|i['’]m unable to\b|(?:目前|现在|抱歉[，。]?\s*)*(?:我|这边)?(?:这个(?:任务)?\s*)?(?:无法|不能|做不到))",
    re.I,
)


def unverified_inability(reply):
    return isinstance(reply, str) and bool(_UNVERIFIED_INABILITY.match(reply))


def bounded_string(max_length):
    return {"type": "string", "minLength": 1, "maxLength": max_length, "pattern": r"\S"}


PROPERTIES = {
    "status": {"type": "string", "enum": ["working", "completed", "blocked"]},
    "goal": {**bounded_string(800), "description": "The concrete result the operator wants. Required for working."},
    "criteria": {"type": "array", "minItems": 1, "maxItems": 6, "uniqueItems": True,
                 "items": bounded_string(320),
                 "description": "Observable conditions for finishing. Required for working."},
    "evidence": {"type": "array", "minItems": 1, "maxItems": 12, "items": {
        "type": "object", "additionalProperties": False, "required": ["criterion", "receipt", "observation"],
        "properties": {
            "criterion": {"type": "integer", "minimum": 1, "maximum": 6},
            "receipt": {**bounded_string(40), "description": "A successful receipt from this task."},
            "observation": {**bounded_string(400), "description": "What the tool result shows for this criterion."},
        },
    }, "description": "Evidence for every criterion, numbered from 1. Required for completed."},
    "blocker": {**bounded_string(800), "description": "The observed remaining obstacle. Required for blocked."},
}

INSTRUCTIONS = (
    "For tasks that need a tool or a real-world result, identify the result the operator wants and what would show it "
    "was delivered. Use report_task_outcome with status working to share that understanding with the harness. "
    "In Native tool mode you may send it alongside your first appropriate tool call. Normal conversational replies "
    "can proceed directly. Keep the user's wording, target and constraints as authority. An opened page, a permission "
    "prompt, a prerequisite check, or a failed tool does not by itself deliver a requested result. Use actual tool "
    "results to choose another useful, authorized action or ask_user if the operator must supply a fact or act. When "
    "you have the requested result, use report_task_outcome with status completed and cite the actual receipts for "
    "each condition before delivering the answer. Mark a task blocked when the observed obstacle prevents progress."
)


def _target(args, result):
    for source in (result, args):
        if not isinstance(source, dict):
            continue
        for key in ("path", "url", "reference", "checklist_id", "app", "skill_id"):
            value = source.get(key)
            if isinstance(value, str) and value:
                if key == "url":
                    try:
                        url = urlsplit(value)
                        value = urlunsplit((url.scheme, url.netloc.rsplit("@", 1)[-1], url.path, "", ""))
                    except ValueError:
                        continue
                return fit_text(value, 250)
    return ""


class TaskOutcome:
    def __init__(self, saved=None, updates=()):
        saved = saved or {}
        self.goal = saved.get("goal", "")
        self.criteria = saved.get("criteria", [])
        self.updates = list(updates)
        self.receipts = {}
        if self.updates == saved.get("updates", []):
            self.receipts = {item["receipt"]: item for item in saved.get("receipts", [])}
        self.status = "working"
        self.evidence = []
        self.blocker = ""
        self.review = ""
        self.review_count = 0
        self.review_at = None

    @property
    def completed(self):
        return self.status == "completed"

    def checkpoint(self):
        if self.goal:
            return {"goal": self.goal, "criteria": self.criteria, "updates": self.updates,
                    "receipts": list(self.receipts.values())[-24:]}

    def observed_answer(self):
        return "\n\n".join(dict.fromkeys(item["observation"] for item in self.evidence))

    def observe(self, name, args, output, *, progress_only=False, changes_state=False):
        result = output.get("result")
        error = output.get("error") or {}
        detail = error.get("message", "")
        status = "failed" if not output.get("ok") else "observed"
        if isinstance(result, dict):
            if result.get("timed_out"):
                status, detail = "failed", "The operation timed out."
            elif result.get("exit_code") not in (None, 0):
                status, detail = "failed", f"The operation reported exit code {result['exit_code']}."
            elif result.get("ok") is False or result.get("isError") or result.get("outcome") in ("uncertain", "rejected"):
                status, detail = "failed", result.get("message") or "The tool reported an unsuccessful result."
        if status != "failed" and (progress_only or result is None):
            status = "progress"
        receipt = uuid4().hex[:12]
        self.receipts[receipt] = {"receipt": receipt, "tool": name, "status": status,
                                  "target": _target(args, result), "detail": fit_text(str(detail), 320)}
        if self.completed and (status == "failed" or changes_state):
            self.status, self.evidence = "working", []
        return receipt

    def report(self, status, goal=None, criteria=None, evidence=None, blocker=None, *, completion_problem=""):
        def require(condition, message):
            if not condition:
                raise HarnessError("task_outcome_unverified", message, "task_outcome")

        if status == "working":
            require(goal and criteria, "Give the operator's requested result and the conditions that would confirm it.")
            self.goal, self.criteria = goal.strip(), [criterion.strip() for criterion in criteria]
            self.evidence, self.blocker = [], ""
        else:
            require(self.goal and self.criteria, "Record the task's expected outcome before reporting its disposition.")
            if status == "completed":
                require(not completion_problem, completion_problem)
                evidence = evidence or []
                require({item["criterion"] for item in evidence} == set(range(1, len(self.criteria) + 1)),
                        "Provide observed evidence for each completion condition.")
                require(all(self.receipts.get(item["receipt"], {}).get("status") == "observed" for item in evidence),
                        "Cite successful results observed in this task. A failed operation or prerequisite cannot verify an outcome.")
                self.evidence, self.blocker = evidence, ""
            else:
                require(blocker and self.receipts, "Investigate an authorized route or ask the operator for the missing prerequisite.")
                self.evidence, self.blocker = [], blocker.strip()
        self.status = status
        self.review = ""
        return {"status": status, "goal": self.goal, "criteria": self.criteria,
                "evidence": self.evidence, "blocker": self.blocker,
                "receipts": list(self.receipts.values())[-8:]}

    def reconsider(self, reason):
        revision = len(self.receipts)
        if self.review_count >= 2 or self.review_at == revision:
            return False
        self.review_count += 1
        self.review_at = revision
        self.review = reason
        return True

    def guidance(self, objective):
        if not (self.goal or self.review):
            return ""
        lines = ["Original task: " + fit_text(objective, 2200)]
        if self.goal:
            lines.append(f"Recorded goal: {self.goal}")
            lines.extend(f"{index}. {criterion}" for index, criterion in enumerate(self.criteria, 1))
            if self.completed:
                lines.append("The cited evidence passed the harness checks. Deliver the outcome to the operator.")
        for receipt in list(self.receipts.values())[-6:]:
            label = " ".join(part for part in (receipt["tool"], receipt["target"]) if part)
            lines.append(f"Receipt {receipt['receipt']} [{receipt['status']}]: {label} {receipt['detail']}".rstrip())
        if self.review:
            lines.append("The previous reply did not settle the task. " + self.review)
            lines.append("Choose a specific authorized action that would get closer to the requested result, "
                         "verify it from the available evidence, or ask for the exact missing prerequisite.")
        return "\n".join(lines)

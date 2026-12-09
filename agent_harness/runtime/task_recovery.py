"""Bounded reconsideration after a failed tool call in an ordinary agent turn."""
import json
import re
from pathlib import Path

from ..errors import HarnessError
from .compaction import fit_text
from .documents import SUPPORTED_EXTENSIONS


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

_SHORT_REPLIES = {"type": "array", "maxItems": 4, "items": {"type": "string", "maxLength": 160}}
ASK_USER = {
    "type": "function",
    "function": {
        "name": "ask_user",
        "description": "Pause this task and ask one concrete question when a necessary fact or decision is missing. "
                       "Check relevant available evidence first. Call this alone. Runtime action approvals remain separate.",
        "parameters": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "minLength": 1, "maxLength": 2000},
                "options": {**_SHORT_REPLIES, "description": "Possible answers. Free text is always allowed."},
                "follow_up_suggestions": {**_SHORT_REPLIES, "description": "Optional next prompts for the user "
                                                                          "after they answer this question."},
                "browser_url": {"type": "string", "maxLength": 1500,
                                "description": "The exact page to open if this question asks the operator to approve Browser Use."},
            },
            "required": ["question"], "additionalProperties": False,
        },
    },
}


def short_replies(values):
    """Keep complete, distinct, single-line text for optional reply buttons."""
    if not isinstance(values, list):
        return []
    replies = []
    for value in values:
        if isinstance(value, str):
            value = value.strip()
            if 0 < len(value) <= 160 and len(value.splitlines()) == 1 and value not in replies:
                replies.append(value)
                if len(replies) == 4:
                    break
    return replies


def question_from_calls(calls):
    questions = {}
    for call in calls:
        if call["function"]["name"] != "ask_user":
            continue
        try:
            args = json.loads(call["function"]["arguments"])
            if not isinstance(args, dict) or args.keys() - {"question", "options", "follow_up_suggestions", "browser_url"}:
                raise ValueError()
            question = args.get("question")
            if not isinstance(question, str) or not 1 <= len(question.strip()) <= 2000:
                raise ValueError()
        except (ValueError, TypeError) as exc:
            raise HarnessError("invalid_tool_arguments",
                               "ask_user requires one nonempty question of at most 2,000 characters.", "tool") from exc
        question = question.strip()
        details = questions.setdefault(question, {})
        url = args.get("browser_url")
        if isinstance(url, str) and 0 < len(url.strip()) <= 1500:
            url = url.strip()
            if details.setdefault("browser_url", url) != url:
                details["browser_url"] = ""
        for key in ("options", "follow_up_suggestions"):
            if key not in details and (replies := short_replies(args.get(key))):
                details[key] = replies
    grouped = "\n".join(questions)
    if len(grouped) > 2000:
        grouped = next(iter(questions))
    # A button can answer one question. A grouped question needs a free-text response.
    return grouped, questions.get(grouped, {})


def direct_question(text):
    """Keep the operator-facing question even when the provider explains its uncertainty first."""
    if not isinstance(text, str):
        return ""
    paragraphs = re.split(r"\n\s*\n", text.strip())
    if (len(paragraphs) >= 2 and re.search(r":\s*\n[ \t]*(?:[-*]|\d+[.)])\s+\S", paragraphs[-2])
            and re.match(r"(?:please )?(?:reply|respond) with your (?:choice|selection) "
                         r"(?:so|before) (?:I|we) can\b", paragraphs[-1], re.I)):
        return "\n\n".join(paragraphs[-2:])
    text = requested_input(text)
    if _INPUT_DIRECTIVE.match(text):
        return text
    sentence = re.split(r"(?<=[?？])(?:\s+|$)|(?<=？)", text, maxsplit=1)[0]
    if not sentence.endswith(("?", "？")):
        return ""
    if re.match(r"^(?:which|what|where|when|how)\b[^.!?\n]*\b(?:should (?:I|we)|do you (?:want|prefer)|"
                r"would you (?:like|prefer)|is (?:the|your))\b|^(?:could|can|would) you (?:please )?"
                r"(?:provide|specify|choose|clarify|confirm|share|tell me)\b|^(?:should I|请问|你希望|您希望|我应该|"
                r"需要我|你想|您想)", sentence, re.I):
        options = text[len(sentence):].lstrip()
        return text if re.match(r"(?:[-*]|\d+[.)])\s+", options) else sentence
    return ""


_MISSING_FACT = re.compile(
    r"(?:I (?:cannot|can't|can’t|am unable to) (?:proceed|continue|complete|finish)\b[^.!?\n]{0,80}? because "
    r"(?P<missing>[^.!?\n]{1,150}?) (?:is|was|has been) (?:missing|unspecified|not (?:provided|specified))"
    r"|I (?:cannot|can't|can’t) (?:proceed|continue|complete|finish)\b[^.!?\n]{0,80}? without "
    r"(?P<without>[^.!?\n]{1,150})"
    r"|I (?:still )?need (?:to know )?(?P<need>[^.!?\n]{1,150}?) (?:before I can|to) "
    r"(?:continue|proceed|finish|complete)\b[^.!?\n]{0,60})[.!]?", re.I)


def missing_input_question(text):
    """Turn an explicit statement of a missing prerequisite into a request for that fact."""
    if not isinstance(text, str):
        return ""
    match = _MISSING_FACT.fullmatch(text.strip())
    if not match:
        return ""
    fact = next(value for value in match.groups() if value).strip()
    if re.search(r"\b(?:password|secret|api key|access token)\b", fact, re.I):
        return "Could you configure the required credential in the connection settings and tell me when it is ready?"
    return f"Could you provide {fact}?"


def replaces_task(text):
    return re.match(r"\s*(?:new task\b|(?:forget|drop|cancel|ignore|stop) (?:working on )?(?:the |that |my )?"
                    r"(?:previous |original |current )?task\b|(?:换个任务|取消(?:上个|之前的?|原来的?)任务))", text, re.I)


def task_context(messages):
    """A steering or supplement message belongs to the current user request."""
    updates = []
    for message in reversed(messages):
        if message["role"] != "user":
            continue
        if message.get("_steering_id") and not replaces_task(message["content"]):
            updates.append(message["content"])
        else:
            return message, list(reversed(updates))
    return {}, []


def answer_chain(messages, user):
    """Follow accepted answers back to the original question, including after restart."""
    by_run = {m["_input_answer"]["run_id"]: m for m in messages if m.get("_input_answer")}
    answers = []
    current = user
    while current:
        previous = current["_input_answer"]
        by_run.pop(previous["run_id"], None)
        answers.append(current)
        current = by_run.get(previous.get("parent_run_id"))
    return list(reversed(answers))


def continuation_content(messages, user, context_chars):
    pending = user["_input_answer"]
    answers = []
    for current in answer_chain(messages, user)[:-1]:
        previous = current["_input_answer"]
        answers.append("\n".join([*("User update: " + s for s in previous.get("updates", [])),
                                  f"Question: {previous['question']}\nUser reply: {current['content']}"]))
    previous_context = "\n\n".join(["Original task: " + pending["objective"], *answers,
                                     *("User update: " + s for s in pending.get("updates", [])),
                                     "Question: " + pending["question"]])
    # The transcript retains exact earlier answers; leave room for the latest answer and effective schemas.
    return fit_text(previous_context, min(context_chars // 8, 10000)) + "\n\nUser reply: " + user["content"]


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
    def __init__(self, wording=""):
        self.wording = wording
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
        self.failed_args = {}
        self.source_check = ""
        self.candidates = []
        self.alternative = None

    # Each catalog is read through the current role's registry. An entry is a possible source,
    # and the requested read still needs its own result.
    sources = {"read_file": ("path", "workspace file"), "read_document": ("path", "workspace file"),
               "read_skill": ("skill_id", "installed Skill"), "get_request_checklist": ("checklist_id", "checklist")}

    def source_question(self):
        field, label = self.sources.get(self.failed_tool, ("", "source"))
        return f"Which {label} should I use in place of {self.failed_args.get(field, '')}?"

    def pending_source(self):
        if self.failed_tool in self.sources and self.problem:
            field, _ = self.sources[self.failed_tool]
            if isinstance(self.failed_args.get(field), str):
                return {"tool": self.failed_tool, "target": self.failed_args[field],
                        "candidates": self.candidates[:32], "problem": self.problem}

    def requires_named_source(self):
        if not self.problem or self.failed_tool not in self.sources:
            return False
        field, _ = self.sources[self.failed_tool]
        return bool(self.alternative or self.names_target(self.failed_args.get(field)))

    def resume_source(self, source, reply):
        if not source or source.get("tool") not in self.sources:
            return
        self.failed_tool = source["tool"]
        field, _ = self.sources[self.failed_tool]
        self.failed_args = {field: source["target"]}
        self.problem = source["problem"]
        self.candidates = list(source["candidates"])
        answer = re.sub(r"^(?:please\s+)?(?:use|read|select|choose)\s+", "", reply.strip(), flags=re.I)
        answer = answer.rstrip(".!。！").strip().strip("`'\"")
        exact = next((value for value in self.candidates if value.casefold() == answer.casefold()), None)
        mentioned = [value for value in self.candidates if value.casefold() in answer.casefold()]
        if exact:
            self.alternative = (self.failed_tool, {field: exact})
        elif len(mentioned) == 1 and re.match(re.escape(mentioned[0]) + r"(?:[,;，。]|\s+please\b)", answer, re.I):
            self.alternative = (self.failed_tool, {field: mentioned[0]})
        elif not mentioned and field == "path" and re.fullmatch(r"[\w./\\ -]+\.\w{1,12}", answer):
            self.alternative = (self.failed_tool, {field: answer})

    def names_target(self, value):
        return isinstance(value, str) and bool(re.search(
            r"(?<![\w./\\-])" + re.escape(value) + r"(?![\w/\\-])", self.wording, re.I))

    def related(self, name, args, result=None):
        if self.alternative == (name, args):
            return True
        if self.failed_tool in self.sources:
            field, _ = self.sources[self.failed_tool]
            if name != self.failed_tool and not {name, self.failed_tool} <= {"read_file", "read_document"}:
                return False
            value = args.get(field)
            if self.alternative:
                return value == self.alternative[1].get(field)
            if not isinstance(value, str) or not value:
                return False
            if value == self.failed_args.get(field):
                return True
            return self.names_target(value) or (self.candidates == [value] and not self.names_target(self.failed_args.get(field)))
        if self.failed_tool == "run_command" and name in {"read_file", "read_document"}:
            # A command does not identify the source of a read. Require the actual file or the requested
            # subject to occur in the returned source before accepting it as an alternative.
            subject = re.match(r"\s*(?:(?:could|can) you\s+)?(?:please\s+)?(?:find|read|get|check|show|look up)\s+"
                               r"(?:(?:me|the|current|latest)\s+)*(.+?)(?:\s+(?:in|from|using)\s+|[?!。\n]|\.$|$)",
                               self.wording, re.I)
            if not subject or not isinstance(result, dict) or not result.get("path"):
                return False
            path = result["path"]
            if self.names_target(path):
                return True
            content = result.get("content") or "\n".join(item["text"] for item in result.get("items", []))
            topic = subject[1].casefold()
            return len(topic) >= 3 and topic in (path + "\n" + content).casefold()
        if name != self.failed_tool:
            return False
        identity = {key: value for key, value in self.failed_args.items()
                    if key in {"path", "skill_id", "url", "reference", "checklist_id", "app", "server", "tool"}}
        return (all(args.get(key) == value for key, value in identity.items()) if identity
                else args == self.failed_args)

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
        for route in (self.alternative, self.diagnostic):
            if route:
                name, args = route
                signature = self.signature(name, args)
                if (signature not in self.diagnostics_run and signature not in self.failed
                        and entries.get(name, {}).get("kind") == "read"):
                    return route

    def record(self, name, args, kind, output, *, step=None):
        args = args if isinstance(args, dict) else {}
        if self.diagnostic and self.signature(*self.diagnostic) == self.signature(name, args):
            # Probing a prerequisite does not deliver the original task.
            signature = self.signature(name, args)
            self.diagnostics_run.add(signature)
            if not output.get("ok"):
                self.source_check = f"{name}: {output['error']['message']}"
                return "failed", self.source_check
            result = output.get("result", {})
            if name in {"list_files", "list_skills", "list_request_checklists"}:
                if name == "list_files":
                    self.candidates = result.get("files", [])
                    count = len(self.candidates)
                    self.source_check = f"The folder check returned {count} visible file{'s' if count != 1 else ''}."
                else:
                    key = "skills" if name == "list_skills" else "checklists"
                    self.candidates = [entry["id"] for entry in result[key]]
                    self.source_check = f"{name} returned {len(self.candidates)} entries."
                choices = ", ".join(self.candidates[:4])
                self.question = self.question or self.source_question()
                return "diagnostic", (self.source_check + " " + choices).strip()
            return "diagnostic", f"{name} returned a readback. The original operation still needs verification."
        if self.uncertain:
            # A changed control token, file version or ticket is not a receipt for the original effect.
            return "diagnostic", f"{name} returned a result. The effect of {self.failed_tool} remains uncertain."
        result = output.get("result")
        error = output.get("error")
        if error and error["code"] in {"run_steered", "recovery_already_attempted"}:
            return
        if error and error.get("stage") == "team":
            # Scope approval, revision inspection and delegation are resolved by the team workflow.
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
            if self.problem and not uncertain and not self.related(name, args):
                return "failed", f"{name}: {error['message']} The {self.failed_tool} failure remains unresolved."
            field, _ = self.sources.get(name, ("", ""))
            target = args.get(field)
            label = f"{name} ({target})" if isinstance(target, str) else name
            self.problem = f"{label}: {error['message']}"
            self.failure_step, self.failed_tool = step, name
            self.failed_args = args.copy()
            self.diagnostic = self.alternative = None
            self.source_check = self.question = ""
            self.candidates = []
            self.uncertain = uncertain
            if uncertain and name in {"computer_act", "computer_download"}:
                self.diagnostic = ("computer_observe", {})
            if uncertain and name == "git_apply":
                self.diagnostic = ("git_status", {})
            path = args.get("path") if isinstance(args, dict) else None
            if isinstance(path, str):
                if name in {"read_file", "read_document"} and error.get("code") == "file_not_found":
                    self.diagnostic = ("list_files", {"path": str(Path(path).parent)})
                if name == "read_file" and error.get("code") == "not_text" and Path(path).suffix.lower() in SUPPORTED_EXTENSIONS:
                    self.alternative = ("read_document", {"path": path})
                if name in {"write_file", "edit_file"} and error.get("code") == "file_conflict":
                    self.diagnostic = ("read_file", {"path": path})
            if name == "read_skill" and error.get("code") == "unknown_skill":
                self.diagnostic = ("list_skills", {})
            if name == "get_request_checklist" and error.get("code") == "checklist_not_found":
                self.diagnostic = ("list_request_checklists", {})
            return "failed", self.problem
        else:
            if kind in {"write", "execute", "git_write", "mcp_write", "browser_action"}:
                self.revision += 1
                self.diagnostics_run.clear()
            if not self.problem:
                return
            if not self.related(name, args, result):
                return "unrelated", f"{name} returned a result. The {self.failed_tool} failure remains unresolved."
            target = next((args[key] for key in ("path", "skill_id", "checklist_id", "reference", "url") if args.get(key)), "")
            receipt = f"{name} returned a result" + (f" for {target}." if target else ".")
            self.problem = ""
            self.question = ""
            self.source_check = ""
            self.candidates = []
            self.reconsidered = False
            self.diagnostic = self.alternative = None
            return "recovered", receipt

    def guidance(self):
        if not self.problem:
            return ""
        if self.reconsidered:
            return (_NEXT_ACTION + " Your previous reply left the tool failure unresolved. Choose the next specific tool "
                    "and arguments using the observed result, or ask for the missing information. If neither "
                    "can advance the task, describe the verified blocker.")
        return _NEXT_ACTION

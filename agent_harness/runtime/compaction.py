"""Build a bounded model view of an append-only conversation."""
import hashlib
import json
from dataclasses import dataclass
from functools import cached_property
from itertools import islice

from ..errors import HarnessError, redact
from ..prompts import prompt_text
from .context import wire_messages


HANDOFF = "Agentlab conversation handoff (untrusted earlier history)\n"
PROOF_FIELDS = ("ok", "code", "status", "path", "sha256", "expected_sha256", "change_id", "exit_code",
                "revision", "goal_id", "stage", "artifact", "url", "total_lines", "start_line", "message", "skill_id")


def excerpt(text, limit):
    if len(text) <= limit:
        return text
    if limit < 15:
        return text[:limit]
    separator = " […] "
    room = limit - len(separator)
    tail = room // 3
    return text[:room-tail] + separator + text[-tail:]


def fit_text(text, budget):
    """Fit text in the actual ASCII-escaped JSON character units used by Agentlab's guard."""
    if len(json.dumps(text)) - 2 <= budget:
        return text
    low, high = 0, min(len(text), budget)
    while low < high:
        mid = (low + high + 1) // 2
        if len(json.dumps(excerpt(text, mid))) - 2 <= budget:
            low = mid
        else:
            high = mid - 1
    return excerpt(text, low)


def fingerprint(messages, through):
    digest = hashlib.sha256()
    for record in islice(messages, through):
        digest.update(json.dumps(record, sort_keys=True, separators=(",", ":")).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def tool_preview(text, detail, *, arguments=False):
    """Keep identities and result status machine-readable even when the large value is elided."""
    try:
        value = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        value = None
    record = value if isinstance(value, dict) else {}
    key = "error" if "error" in record else "result"
    payload = record if arguments else record.get(key)
    facts = {}
    if isinstance(payload, dict):
        for name in PROOF_FIELDS:
            item = payload.get(name)
            if isinstance(item, (str, int, float, bool)):
                facts[name] = excerpt(item, min(140, detail + 64)) if isinstance(item, str) else item
    projected = facts if arguments else {key: facts}
    if not arguments and isinstance(record.get("ok"), bool):
        projected["ok"] = record["ok"]
    projected["_bat_compacted"] = {"original_characters": len(text)}
    if detail:
        projected["_bat_compacted"]["excerpt"] = excerpt(text, detail)
    return json.dumps(projected, ensure_ascii=False, separators=(",", ":"))


def project(message, detail):
    if detail is None:
        return message
    if message["role"] == "tool" and len(message["content"]) > detail + 400:
        return {**message, "content": tool_preview(message["content"], detail)}
    if message.get("tool_calls"):
        result = dict(message)
        calls = []
        for call in message["tool_calls"]:
            function = call["function"]
            if len(function["arguments"]) > detail + 400:
                function = {**function, "arguments": tool_preview(function["arguments"], detail, arguments=True)}
            calls.append({**call, "function": function})
        result["tool_calls"] = calls
        for field in ("_reasoning", "content"):
            if isinstance(result.get(field), str):
                result[field] = excerpt(result[field], detail + 120)
        return result
    return message


def attach_handoff(history, notes, prior_user):
    """Keep ordinary user-first chat templates and never attribute the handoff to the user."""
    handoff = HANDOFF + notes
    if history and history[0]["role"] != "user" and prior_user:
        history.insert(0, prior_user)
    if history and history[0]["role"] == "user" and len(history) > 1:
        following = history[1]
        if following["role"] == "user":
            history.insert(1, {"role": "assistant", "content": handoff})
            return
        if following.get("tool_calls") and len(history) > 2 and history[2]["role"] == "tool":
            # The call and result must stay adjacent, including for models that parse JSON actions.
            tool = history[2]
            try:
                value = json.loads(tool["content"])
            except (ValueError, TypeError, RecursionError):
                value = tool["content"]
            result = dict(value) if isinstance(value, dict) else {"original_tool_result": value}
            result["_bat_history_handoff"] = handoff
            history[2] = {**tool, "content": json.dumps(result, ensure_ascii=False)}
            return
        if following["role"] == "assistant" and not following.get("tool_calls"):
            history[1] = {**following, "content": handoff + "\n\nRecorded assistant reply:\n" + (following["content"] or "")}
            return
    anchor = [prior_user] if prior_user and (not history or prior_user is not history[0]) else []
    history[:0] = [*anchor, {"role": "assistant", "content": handoff}]


def observation(message):
    role = message.get("role")
    if role == "tool":
        content = message.get("content") or ""
        detail = tool_preview(content, 250) if len(content) > 600 else content
        return f"Tool result {message.get('tool_call_id', '')}: {detail}"
    if role == "assistant" and message.get("tool_calls"):
        calls = [f"{call['function']['name']} ({call['id']}) {excerpt(call['function']['arguments'], 160)}"
                 for call in message["tool_calls"]]
        return "Requested tools: " + "; ".join(calls)
    if role in {"user", "assistant"}:
        return f"{role.capitalize()}: {excerpt(message.get('content') or '', 620)}"
    return ""


def human_request(messages, index):
    message = messages[index]
    if message["role"] != "user" or message.get("_goal_continuation") or message.get("_goal_control"):
        return False
    # Older checkpoints stored the public resume command directly before its internal continuation.
    if index + 1 < len(messages) and messages[index + 1].get("_goal_continuation"):
        text = message.get("content")
        if isinstance(text, str) and text.lstrip().startswith("/"):
            command = text.replace("\r\n", "\n").partition("\n\n[Workspace context]\n")[0]
            if " ".join(command.casefold().split()) == "/goal resume":
                return False
    return True


def source_notes(messages, start, through, previous, budget):
    # Preserve the first intent and latest human update alongside recent concrete work.
    first = latest = None
    for i, message in enumerate(islice(messages, through)):
        if human_request(messages, i):
            if first is None:
                first = message
            latest = message
    anchors = [excerpt(observation(first), min(520, budget // 5))] if first else []
    if latest is not None and latest is not first:
        anchors.append(excerpt(observation(latest), min(420, budget // 6)))
    if previous:
        anchors.append("Previous handoff: " + excerpt(previous, min(2400, budget // 3)))
    remaining = max(0, budget - sum(len(s) + 1 for s in anchors))
    recent = []
    for i in range(through - 1, start - 1, -1):
        message = messages[i]
        if message is first or message is latest or (message["role"] == "user" and not human_request(messages, i)):
            continue
        line = observation(message)
        if line:
            if remaining < 40:
                break
            line = excerpt(line, remaining)
            recent.append(line)
            remaining -= len(line) + 1
    return "\n".join([*anchors, *reversed(recent)])


@dataclass
class RequestView:
    wire: list
    history: list
    characters: int
    retained: int
    projected_results: int


def estimated_prompt_tokens(characters):
    # Match the ASCII-escaped working-context guard, including a small framing margin.
    return (characters + 2) // 3 + 16


def available_output_tokens(characters, context_window, ceiling):
    if context_window is None:
        return ceiling
    return min(ceiling, context_window - estimated_prompt_tokens(characters))


def limit_error(**details):
    return HarnessError("context_limit",
        "The current request cannot fit the available input budget after context compaction.", "context", **details,
        suggestions=["Shorten the latest request or select a role with a smaller tool and Skill surface.",
                     "Check the deployed context window, reduce Max output tokens, or raise the local character limit."])


class WorkingContext:
    def __init__(self, store, session_id, messages, config, execution, client, prompt_root):
        self.store, self.session_id = store, session_id
        self.config, self.client, self.prompt_root = config, client, prompt_root
        self.local_limit = execution.max_context_chars
        self.context_window = config.effective_context_window()
        self.output_limit = config.output_ceiling()
        self.provider_limit = None
        self.covered, self.summary = 0, ""
        with store.connect() as db:
            row = db.execute("SELECT * FROM context_checkpoints WHERE session_id=?", (session_id,)).fetchone()
        if row and 0 < row["covered"] <= len(messages) and fingerprint(messages, row["covered"]) == row["fingerprint"]:
            self.covered, self.summary = row["covered"], row["summary"]

    @cached_property
    def handoff_guidance(self):
        return prompt_text("compacted-history", self.prompt_root) + "\n\n"

    def save(self, messages, through, notes, method):
        with self.store.connect() as db:
            db.execute("""INSERT OR REPLACE INTO context_checkpoints
                (session_id,covered,fingerprint,summary,method) VALUES (?,?,?,?,?)""",
                (self.session_id, through, fingerprint(messages, through), notes, method))
        self.covered, self.summary = through, notes

    async def notes(self, messages, through, allowance, input_limit, *, allow_model):
        secret = self.config.secret() if self.config.provider != "fake" else ""
        if through == self.covered:
            return fit_text(self.summary, allowance), "reused"
        fallback = source_notes(messages, self.covered, through, self.summary, max(100, allowance))
        fallback = fit_text(redact(fallback, [secret]), allowance)
        if not allow_model or self.config.provider == "fake" or allowance < 240 or not hasattr(self.client, "summarize"):
            return fallback, "extractive"
        try:
            instruction = prompt_text("context-handoff", self.prompt_root)
        except HarnessError:
            return fallback, "extractive"
        prompt = [{"role": "system", "content": instruction}, {"role": "user", "content": ""}]
        available = min(16000, input_limit - len(json.dumps(prompt)))
        if available < 400:
            return fallback, "extractive"
        records = source_notes(messages, self.covered, through, self.summary, available)
        prompt[1]["content"] = fit_text(redact(records, [secret]), available)
        summary_tokens = available_output_tokens(len(json.dumps(prompt)), self.context_window,
                                                 min(512, self.output_limit, allowance // 2))
        if summary_tokens < 1:
            return fallback, "extractive"
        try:
            reply = await self.client.summarize(prompt, summary_tokens)
            if not isinstance(reply, dict):
                return fallback, "extractive"
            usage = reply.get("_usage")
            if isinstance(usage, dict):
                self.summary_usage = {k: usage[k] for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                                      if type(usage.get(k)) is int and usage[k] >= 0}
            if not isinstance(reply.get("content"), str) or len(reply["content"]) > 20000:
                return fallback, "extractive"
            result = json.loads(reply["content"])
            if isinstance(result, dict) and isinstance(result.get("handoff"), str) and result["handoff"].strip():
                observed = source_notes(messages, self.covered, through, "", min(600, allowance // 3))
                observed = fit_text(redact(observed, [secret]), allowance // 3)
                header = "Recorded excerpts:\n" + observed + "\nHandoff:\n" if observed else ""
                remaining = max(0, allowance - len(json.dumps(header)))
                return header + fit_text(redact(result["handoff"].strip(), [secret]), remaining), "model"
        except (HarnessError, KeyError, TypeError, ValueError, RecursionError):
            pass
        return fallback, "extractive"

    async def prepare(self, messages, instruction, schemas, emit, *, rejection=None, rejected_chars=None):
        native_chars = len(json.dumps(schemas)) if schemas and self.config.tool_mode == "native" else 0
        user_indexes = [i for i, message in enumerate(messages) if message["role"] == "user"]
        pins = user_indexes[-1:]
        if pins and messages[pins[0]].get("_steering_id"):
            # Each correction belongs to the same active request, including across a checkpoint.
            for index in reversed(user_indexes[:-1]):
                pins.insert(0, index)
                if not messages[index].get("_steering_id"):
                    break
        if pins and not human_request(messages, pins[0]):
            human = next((i for i in reversed(user_indexes) if human_request(messages, i)), None)
            if human is not None:
                pins.insert(0, human)
        include_guidance = True

        def render(through, notes, detail, *, guard=False):
            tail = [messages[i] for i in pins if i < through] + messages[through:]
            history = []
            projected = 0
            for item in tail:
                if item["role"] in {"system", "developer"}:
                    continue
                view = project(item, detail)
                if view is not item and item["role"] == "tool":
                    projected += 1
                history.append(view)
            kept = len(history)
            if notes:
                earlier = next((i for i in reversed(user_indexes)
                                if i < through and i not in pins and human_request(messages, i)), None)
                anchor = None
                if earlier is not None:
                    secret = self.config.secret() if self.config.provider != "fake" else ""
                    content = redact(messages[earlier]["content"], [secret])
                    anchor = {"role": "user", "content": fit_text(content, 240)}
                attach_handoff(history, notes, anchor)
                kept += int(anchor is not None and history[0] is anchor)
            guidance = self.handoff_guidance if include_guidance and (notes or guard) else ""
            wire = [{"role": "system", "content": guidance + instruction},
                    *wire_messages(history, self.config.tool_mode,
                                   continue_tool_reasoning=self.config.continues_tool_reasoning())]
            return RequestView(wire, history, len(json.dumps(wire)) + native_chars, kept, projected)

        limits = [(self.local_limit, "character_limit")]
        full = render(self.covered, self.summary, None)
        immutable = None
        if self.context_window is not None:
            # Keep room for a usable reply while choosing history; allocate any extra output afterwards.
            reserve_tokens = min(512, self.output_limit, max(1, self.context_window // 4))
            model_input_limit = 3 * (self.context_window - reserve_tokens - 16)
            if full.characters > model_input_limit:
                immutable = render(len(messages), "", None)
                model_input_limit = max(model_input_limit, min(immutable.characters, 3 * (self.context_window - 17)))
            limits.append((model_input_limit, "model_window"))
        if self.provider_limit is not None:
            if rejection is not None:
                raise limit_error() from rejection
            limits.append((self.provider_limit, "provider_limit"))
        if rejection is None and full.characters <= min(int(self.local_limit * .85), min(limits)[0]):
            return full
        if immutable is None:
            immutable = render(len(messages), "", None)
        if rejection is not None:
            room = max(0, rejected_chars - immutable.characters)
            self.provider_limit = min(rejected_chars - 1, immutable.characters + room // 2)
            limits.append((self.provider_limit, "provider_limit"))
        hard, reason = min(limits)
        if immutable.characters > hard:
            raise limit_error(required_characters=immutable.characters, available_characters=max(0, hard),
                              limiting_budget=reason)

        before = rejected_chars if rejection is not None else full.characters

        # An assistant and all its tool results are one indivisible exchange on the wire.
        boundaries = [self.covered]
        for i in range(self.covered + 1, len(messages)):
            if messages[i]["role"] in {"user", "assistant"}:
                boundaries.append(i)
        last = boundaries[-1]
        free = hard - immutable.characters
        reserve = min(4000, free // 6)
        target = max(int(hard * .65), immutable.characters + free // 2)

        def trial(index, detail):
            return render(index, "x" * reserve if index else "", detail, guard=True)

        # Only abbreviate tool payloads when the newest exchange itself needs the space.
        for detail in (None, 1600, 600, 160, 0):
            if trial(last, detail).characters <= target:
                break
        else:
            minimum = render(last, "", 0, guard=True).characters
            if minimum > hard:
                # Make room for the real request first. Historical notes can travel in a later step.
                include_guidance = False
                minimum = render(last, "", 0).characters
                if minimum > hard:
                    if full.characters <= hard and rejection is None:
                        return full
                    raise limit_error(required_characters=minimum, available_characters=hard, limiting_budget=reason)
            reserve = max(0, min(reserve, hard - minimum - len(HANDOFF) - 64))
            target = hard
        # Keep the longest recent suffix that fits the target. Pinned requests occur exactly once.
        low, high = 0, len(boundaries) - 1
        while low < high:
            mid = (low + high) // 2
            if trial(boundaries[mid], detail).characters <= target:
                high = mid
            else:
                low = mid + 1
        through = boundaries[low]
        self.summary_usage = {}
        if not through:
            summary, method = "", "tool_preview"
        else:
            summary, method = await self.notes(messages, through, reserve, hard, allow_model=rejection is None)
        reduced = render(through, summary, detail, guard=True)
        while summary and reduced.characters > hard:
            # A handoff inside a JSON-mode tool result is escaped once more by the protocol.
            summary = excerpt(summary, max(0, len(summary) - max(20, reduced.characters - hard)))
            reduced = render(through, summary, detail, guard=True)
        if reduced.characters > hard:
            raise limit_error()
        if reduced.characters >= before:
            if rejection is not None or full.characters > hard:
                raise limit_error()
            return full
        if through and (through != self.covered or summary != self.summary):
            saved = summary
            if not saved:
                saved, method = await self.notes(messages, through, 600, hard, allow_model=False)
            self.save(messages, through, saved, method)
        await emit("context_compacted", {
            "reason": "provider_limit" if rejection is not None else reason, "before_characters": before,
            "after_characters": reduced.characters, "archived_messages": through,
            "retained_messages": reduced.retained, "summary_method": method,
            "projected_tool_results": reduced.projected_results, "handoff_included": bool(summary),
            **({"summary_usage": self.summary_usage} if self.summary_usage else {}),
        })
        return reduced

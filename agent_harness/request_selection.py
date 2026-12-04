"""Select a saved checklist from its workspace title or a previous clarification."""
import re
import unicodedata
from collections import Counter


EDIT = re.compile(r"\b(?:update|edit|revise|change|replace|swap|rename|retitle|fix|correct|"
                  r"set|switch|amend|assign|clear|add|remove)\b|修改|更新|改成|改为|改好", re.I)
_HOLD = re.compile(
    r"\b(?:do not|don't|never|without|no need to|hold off on|avoid|before)\s+"
    r"(?:(?:actually|please|yet|directly|you)\s+)?(?:sav|updat|chang|edit|apply|applying|writ|renam|proceed|submit|commit|mak)"
    r"|\b(?:cancel|never mind|nevermind|hold off|not yet|not now|no thanks|no changes|no edits|just curious)\b"
    r"|\b(?:don't|do not|didn't|did not|wouldn't|would not)\s+(?:want|mean|intend|wish)\b"
    r"|\b(?:hypothetically|hypothetical|what if|thinking (?:of|about)|might (?:want|change|edit))\b"
    r"|^(?:no\b|not\b|wait\b|stop\b|skip\b)|\b(?:just|only)\s+(?:explain|show|preview|list)\b"
    r"|\b(?:only|just)\s+(?:want|need)\s+(?:an?\s+)?(?:explanation|preview|list|summary)\b"
    r"|\b(?:ask me|confirm first|preview first|preview only|before saving|changed my mind|only if|after I approve)\b"
    r"|\b(?:leave|keep)\s+[^.!?;\n]{0,75}?\b(?:unchanged|alone|as (?:it is|they are))\b"
    r"|(?:不要|先别|暂不|别|不用)(?:直接)?(?:改|修|更新|保存)|取消|只(?:想|需)?(?:解释|看)|不是", re.I)
_QUESTION = re.compile(r"^(?:who|what|where|which|why|how|when|is (?:it|this|that)|has|was|did|"
                       r"(?:please )?(?:explain|show|list|compare|describe|preview)|"
                       r"(?:can|could|would) you (?:explain|show|list|tell|describe|preview))\b", re.I)
_CREATE = re.compile(r"\b(?:create|draft|start|save|make)\s+(?:me\s+)?(?:a|an|another|new)\s+"
                     r"(?:new\b|draft\b|request\b|checklist\b|ticket\b)", re.I)
_GENERIC = set("a an the of for in on my our and to this that draft request checklist ticket form one".split())
_PRESERVE_REST = re.compile(r"\b(?:keep|leave|preserve)\s+[^.!?;\n]{0,45}?\b(?:else|other|remaining|rest)\b"
                            r"[^.!?;\n]{0,45}?\b(?:unchanged|intact|alone|as (?:is|it is|they are))\b", re.I)
_PRESERVE_FIELD = re.compile(r"\b(?:keep|leave)\s+(?:(?:the|its|current|saved)\s+)*"
                             r"(?:title|description|citations?|references?|evidence)\s+"
                             r"(?:unchanged|intact|alone|as (?:is|it is|they are))\b", re.I)


def words(value):
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold())


def read_only(wording):
    wording = _PRESERVE_FIELD.sub("", _PRESERVE_REST.sub("", wording.strip().replace("’", "'")))
    if not words(wording):
        return True
    clauses = re.split(r"[.!?]\s+", wording)
    polite = r"^(?:(?:then|and|please|can you|could you|would you)\s+)*"
    later_clauses = (re.sub(polite, "", clause.strip(), flags=re.I) for clause in clauses[1:])
    independent_action = any(EDIT.match(clause) or _CREATE.match(clause) for clause in later_clauses)
    return bool(_HOLD.search(wording) or (_QUESTION.search(wording) and not independent_action))


def _matches(wording, choices, *, answering=False):
    query = words(wording)
    query_set = set(query)
    # Plural type names can narrow a list, but do not identify a specific title.
    types = query_set | {w[:-1] for w in query_set if len(w) > 3 and w.endswith("s")}
    tokens = [words(row["title"]) for row in choices]
    counts = Counter(w for title in tokens for w in set(title))
    query_pairs = set(zip(query, query[1:]))
    selected, related = [], []
    for row, title in zip(choices, tokens):
        common = set(title).intersection(types) - _GENERIC
        if not common:
            continue
        related.append(row)
        unique = {w for w in common if counts[w] == 1}
        full = any(query[n:n + len(title)] == title for n in range(len(query)))
        distinct_phrase = any(pair in query_pairs and unique.intersection(pair) for pair in zip(title, title[1:]))
        if full or distinct_phrase or (answering and unique.intersection(query_set)):
            selected.append(row)
    return selected, related


def _chosen_by_user(wording, choice):
    text = wording.strip().replace("’", "'")
    clauses = [s.strip() for s in re.split(r"[,.;!?，。！？；]+", text) if s.strip()]
    title_words = set(words(choice["title"])) | {"the", "one", "please", "draft", "thanks"}
    # A title can stand alone or be followed by a request to preserve the rest.
    # An unrelated trailing condition cannot authorize a pending write.
    if clauses and all(set(words(s)) <= title_words or re.match(
            r"(?:keep|leave|preserve)\b.*\b(?:else|other|rest|remaining)\b", s, re.I) for s in clauses):
        return True
    return bool(EDIT.search(text) or re.search(r"^(?:please )?(?:it'?s|it is|i mean|i meant|use|choose|go with|"
                                                r"the one (?:for|called))\b|我说的是|我指的是|就选", text, re.I))


def mentioned_choice(wording, choices):
    selected, _ = _matches(wording, choices, answering=True)
    return selected[0] if len(selected) == 1 else None


def clarification(choices, wording, prefix=None):
    visible = choices[:20]
    titles = [f"{n}. {row['title']}" for n, row in enumerate(visible, 1)]
    text = (prefix + "\n\n" if prefix else "") + "Which checklist should I update?\n\n" + "\n".join(titles)
    text += "\n\nReply with its title or number."
    if len(choices) > len(visible):
        text += " You can also give the title of another saved checklist."
    return {"role": "assistant", "content": text, "_checklist_choice": {"request": wording, "choices": visible}}


def resolve_selection(wording, choices, pending):
    """Return (selected row, clarification message, original edit, block save)."""
    if pending:
        original = pending["request"]
        prior = pending["choices"]
        number = re.fullmatch(r"\s*(?:#|number\s+|option\s+)?([1-9]\d?)[.!]?\s*", wording, re.I)
        if number and int(number[1]) <= len(prior):
            selected = [prior[int(number[1]) - 1]]
        else:
            selected, _ = _matches(wording, prior, answering=True)
            if not selected:
                selected, _ = _matches(wording, choices, answering=True)
        if len(selected) == 1 and (number or _chosen_by_user(wording, selected[0])):
            row = selected[0]
            current = next((r for r in choices if r["id"] == row["id"]), None)
            if current and current["revision"] == row["revision"]:
                return row, None, original, False
            if choices:
                return None, clarification(choices, original, "The saved checklist changed. Please check the choices again."), original, True
        if len(selected) > 1 or number:
            return None, clarification(prior, original), original, True
        # Only an affirmative choice continues the previous instruction. A new
        # action starts independently, using the words from this turn alone.
        if not EDIT.search(wording):
            return None, None, None, True
    if not EDIT.search(wording) or _CREATE.search(wording):
        return None, None, None, False
    selected, related = _matches(wording, choices)
    if len(selected) == 1:
        return selected[0], None, wording, False
    if related or (choices and re.search(r"\b(?:existing|saved|on file|my (?:draft|checklist|request))\b", wording, re.I)):
        return None, clarification(related or choices, wording), wording, True
    return None, None, None, False

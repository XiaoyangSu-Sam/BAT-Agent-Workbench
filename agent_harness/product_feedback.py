"""Compose a local issue draft from explicit feedback in the originating chat."""
import json
import re

from . import __version__
from .errors import HarnessError, clean


COMMAND = "/feedback"
TOOL = "draft_product_feedback"
CATEGORIES = {
    "misunderstood_intent": "Misunderstood intent",
    "product_defect": "Product defect",
    "missing_capability": "Missing capability",
    "missing_permission": "Missing permission",
}
INSTRUCTIONS = (
    "Handle this explicit product feedback request in English. Classify the case as misunderstood intent, a "
    "reproducible product defect, a missing capability, or missing permission. Describe what should happen and "
    "what the person reported or the chat actually shows. Include the conditions, trigger and recipient when "
    "they matter. Keep an unverified observation identified as such. Supply a standalone retry prompt in the "
    "original user's language that they can send in this role after an upgrade. Save the local issue draft "
    "with draft_product_feedback. If a missing detail would change the classification or reproduction, ask one "
    "specific question and tell the user to include the answer in another /feedback message."
)


def original_wording(prompt, history):
    entered = prompt.lstrip()[len(COMMAND):].partition("\n\n[Workspace context]\n")[0].strip()
    if entered:
        return entered
    for message in reversed(history):
        if message["role"] == "user" and not re.match(r"/feedback(?:\s|$)", message["content"].lstrip(), re.I):
            return message["content"].partition("\n\n[Workspace context]\n")[0]
    raise HarnessError("feedback_wording_required", "Describe the problem after /feedback to start a draft.", "feedback")


def load_draft(store, run_id):
    with store.connect() as db:
        row = db.execute("SELECT data FROM events WHERE run_id=? AND type='product_feedback_draft'", (run_id,)).fetchone()
    return json.loads(row["data"]) if row else None


def register_feedback_tool(tools, store, run_id, role_id, wording, secrets):
    properties = {name: {"type": "string", "minLength": 1, "maxLength": limit, "pattern": "\\S"}
                  for name, limit in (("title", 200), ("expected", 5000), ("observed", 5000), ("retry_prompt", 5000))}
    properties["category"] = {"type": "string", "enum": list(CATEGORIES)}

    def save(**fields):
        draft = load_draft(store, run_id)
        if draft is None:
            draft = clean({**fields, "original_wording": wording, "role_id": role_id, "version": __version__,
                           "download_url": f"/api/runs/{run_id}/feedback-draft"}, secrets)
            store.event(run_id, "product_feedback_draft", draft)
        return {key: draft[key] for key in ("title", "category", "role_id", "retry_prompt", "download_url")}

    tools.add_runtime_tool(TOOL, "Save one local issue draft for the current /feedback request.",
                           properties, list(properties), save, "chat_write")


def render_draft(draft):
    sections = [("Issue title", draft["title"]), ("Category", CATEGORIES[draft["category"]]),
                ("Original wording", draft["original_wording"]), ("Expected behavior", draft["expected"]),
                ("Observed evidence", draft["observed"]), ("Retry prompt", draft["retry_prompt"])]
    return (f"# Agent Lab product feedback\n\nVersion {draft['version']} · Role `{draft['role_id']}`\n\n" +
            "\n\n".join(f"## {heading}\n\n" + "\n".join("    " + line for line in body.splitlines())
                        for heading, body in sections) + "\n")

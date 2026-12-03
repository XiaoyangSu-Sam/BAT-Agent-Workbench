"""Per-turn citation shortcuts and receipts for the Request Writer."""
import json
import re
from .errors import HarnessError


class WriterTurn:
    def __init__(self, wording):
        self.wording = wording.partition("\n\n[Workspace context]\n")[0].removeprefix("/draft-request ").strip()
        self.sources = {}
        self.snapshots = {}
        self.saved = {}
        self.failed = None
        self.last_error = None
        self.fields = {}
        self.target = None
        self.form_context = ""
        self.correction = ""

    def unsupported_claim(self, text):
        if self.saved or not text:
            return False
        # A historical question can legitimately describe an earlier revision.
        wants_write = re.search(r"(?:^|(?<=[.!?])\s+|\b(?:please|can you|could you|to|and|then|now)\s+)"
                                r"(?:save|draft|update|revise|fix|put)\b",
                                self.wording, re.IGNORECASE | re.MULTILINE)
        wrote = re.search(r"\b(?:saved|successfully updated|has been updated|was updated|have updated)\b", text, re.IGNORECASE)
        denied = re.search(r"\b(?:not|never|couldn.t|could not|cannot|unable to|failed to)\s+(?:be |been |confirm (?:a )?)?(?:sav|updat)",
                           text, re.IGNORECASE)
        return bool(wants_write and wrote and not denied)

    def redundant_confirmation(self, text):
        if not text or self.saved or len(self.snapshots) != 1:
            return False
        requested = re.search(r"\b(?:please |can you |could you |^)(?:update|revise|change|fix)\b",
                              self.wording, re.IGNORECASE)
        reserved = re.search(r"\b(?:preview|ask me|confirm first|before saving|do not|don't|wait)\b",
                             self.wording, re.IGNORECASE)
        asking_again = re.search(r"\b(?:would you like me to|shall I|should I|want me to)\s+"
                                 r"(?:go ahead|proceed|save|apply|make the change)", text, re.IGNORECASE)
        return bool(requested and asking_again and not reserved)

    def open_read_record(self, record):
        if len(record["items"]) > 16 or any("source_status" in ref for item in record["items"] for ref in item["evidence"]):
            return False
        self.snapshots[record["id"]] = record
        self.target = record
        self.fields = {f"A{n}": item["criterion"] for n, item in enumerate(record["items"], 1)}
        return True

    def prepare(self, service, files, entries):
        """Offer a short answer form for an explicitly named, bounded source or saved ticket."""
        save = entries.get("save_request_checklist")
        if not save:
            return
        source_path = None
        ids = re.findall(r"(?<![a-zA-Z0-9])[a-f0-9]{32}(?![a-zA-Z0-9])", self.wording)
        if len(ids) == 1 and "get_request_checklist" in entries:
            try:
                record = service.get_request_checklist(ids[0], file_tools=files)
            except HarnessError as exc:
                if exc.code != "checklist_not_found":
                    raise
                return
            if not self.open_read_record(record):
                return
        elif "search_knowledge" in entries:
            paths = service.mentioned_sources(self.wording, file_tools=files)
            if len(paths) != 1:
                return
            source_path = paths[0]
            page = service.search_knowledge(path=source_path, file_tools=files)
            if page["next_offset"] is not None or page["warnings"] or not page["matches"] or len(page["matches"]) > 16:
                return
            self.references(page)
            self.fields = {match["source"]: match["text"] for match in page["matches"]}
        self.offer_form(save, source_path)

    def offer_form(self, save, source_path=None):
        if not self.fields or sum(map(len, self.fields.values())) > 4000:
            self.fields.clear()
            self.target = None
            return
        props = save["schema"]["properties"]
        for key, passage in self.fields.items():
            props[key] = {"type": ["string", "null"], "description":
                          "Requester-supplied answer for this field; empty for unknown. Policy or criterion: " + passage}
        save["schema"]["required"] = []
        # Keep the full schema for validation/API compatibility while showing the model a compact form.
        form = {key: props[key] for key in self.fields}
        form["title"] = props["title"]
        form["items"] = {"type": "array", "items": {"type": "object"}, "description":
                         "Alternative for full edits or other sources; each item has id, criterion, response and evidence."}
        form["request"] = props["request"]
        if self.target:
            form["items"] = {"type":"array", "items":{"type":"object", "properties":{
                "id":{"type":"string"}, "response":{"type":"string"}}, "required":["id","response"]},
                "description":"Alternative to A-fields. Use stored item IDs for answer changes."}
        save["model_schema"] = {**save["schema"], "properties": form}
        if self.target:
            data = {"id": self.target["id"], "current_revision": self.target["revision"],
                    "request": self.target["request"], "current_answers": {
                        key: {"item_id": item["id"], "criterion": criterion, "answer": item["response"]}
                        for (key, criterion), item in zip(self.fields.items(), self.target["items"])}}
        else:
            data = {"learned_file": source_path, "policy_fields": self.fields}
            response = props["items"]["items"]["properties"]["response"]
            response.update(type=["string","null"], description="Answer, empty string for missing information, or null for an inapplicable cited rule.")
        self.form_context = "\n\n[Agent Lab retrieved reference data]\n" + json.dumps(data, ensure_ascii=False)
        if self.target:
            save["description"] = ("Update the named checklist with changed answers only. Use its displayed A-fields "
                                   "as arguments directly. The tool binds the saved ID and revision. The items "
                                   "argument also supports full draft edits.")
        else:
            save["description"] = ("Save a draft now. Send title and the displayed S-fields directly. Each field is "
                                   "a learned passage. Use a supplied answer, an empty string for missing information, "
                                   "or null for an inapplicable passage. Answer each applicable exception. "
                                   "The tool binds citations and the requester's wording. For other sources use items.")

    def references(self, result):
        for match in result["matches"]:
            reference = {key: match[key] for key in ("path", "location", "sha256")}
            identity = tuple(reference.values())
            if identity not in self.sources:
                self.sources[identity] = (f"S{len(self.sources) + 1}", reference, match["text"])
            match["source"] = self.sources[identity][0]
        return result

    def draft(self, *, items=None, title=None, request=None, checklist_id=None, expected_revision=None, **answers):
        if answers:
            if items is not None or answers.keys() - self.fields.keys():
                raise HarnessError("invalid_checklist", "Use either the displayed answer fields or a list of items.", "requests")
            if self.target:
                if checklist_id and checklist_id != self.target["id"]:
                    raise HarnessError("invalid_checklist", "These answer fields belong to the named checklist.", "requests")
                checklist_id = self.target["id"]
                expected_revision = expected_revision or self.target["revision"]
                items = [{"id": item["id"], "response": answers[key]} for key, item in
                         zip(self.fields, self.target["items"]) if answers.get(key) is not None]
            else:
                if checklist_id or answers.keys() != self.fields.keys():
                    raise HarnessError("invalid_checklist", "For a new draft, answer every displayed field. Use null for inapplicable passages.", "requests")
                repeated = [key for key, value in answers.items() if value and value.strip() == self.fields[key].strip()]
                if repeated:
                    raise HarnessError("invalid_checklist", "The answers to " + ", ".join(repeated) +
                                       " repeat the rule. Enter the user's facts or an empty string for unknown information.", "requests")
                items = [{"source": key, "response": value} for key, value in answers.items() if value is not None]
        if not items:
            raise HarnessError("invalid_checklist", "Supply at least one applicable requirement or changed answer.", "requests")
        if self.target and not checklist_id:
            checklist_id = self.target["id"]
        if self.target and checklist_id == self.target["id"]:
            field_ids = dict(zip(self.fields, (row["id"] for row in self.target["items"])))
            items = [{**item, "id": field_ids[item["id"]]} if item.get("id") in field_ids else item for item in items]
        prior = self.snapshots.get(checklist_id)
        sources = {key: (ref, text) for key, ref, text in self.sources.values()}
        prepared = []
        for n, submitted in enumerate(items, 1):
            item = dict(submitted)
            key = item.pop("source", None)
            if not key and not checklist_id and not item.get("evidence"):
                # A model can select an observed passage by handle or by its exact text.
                criterion = item.get("criterion", "").strip()
                matches = [k for k, (_, text) in sources.items() if criterion and text.strip() == criterion]
                if item.get("id") in sources:
                    key = item["id"]
                    if matches and key not in matches:
                        raise HarnessError("invalid_evidence", "The selected handle and quoted requirement differ.", "requests")
                elif len(matches) == 1:
                    key = matches[0]
            if key:
                if key not in sources:
                    raise HarnessError("invalid_evidence", "Use a current source handle from search_knowledge.", "requests")
                if not checklist_id and "response" in item and item["response"] is None:
                    continue
                reference, passage = sources[key]
                item.setdefault("criterion", passage[:2000])
                refs = item.get("evidence", [])
                if reference not in refs:
                    item["evidence"] = [*refs, reference]
            item.setdefault("id", f"item-{n}")
            item.setdefault("response", "")
            prepared.append(item)
        if checklist_id and prior:
            originals = {item["id"]: item for item in prior["items"]}
            if all(item.get("id") in originals and "response" in item and
                   item.get("criterion", originals[item["id"]]["criterion"]) == originals[item["id"]]["criterion"] and
                   not item.get("source") and not item.get("evidence") for item in items):
                updates = {item["id"]: item.get("response", "") for item in items}
                if len(updates) != len(items):
                    raise HarnessError("invalid_checklist", "Use distinct item IDs from the checklist you read.", "requests")
                prepared = [{**item, "response": updates.get(item["id"], item["response"])} for item in prior["items"]]
            elif any("criterion" not in item for item in prepared):
                raise HarnessError("invalid_checklist", "Use an item ID from the checklist you read.", "requests")
            title = title or prior["title"]
            request = request or prior["request"]
            expected_revision = expected_revision or prior["revision"]
        elif not checklist_id and self.wording:
            if not request or request.strip() == self.wording:
                request = self.wording
            else:
                request = request.strip() + "\n\nRequester's wording\n" + self.wording
        return dict(title=title, request=request, items=prepared, checklist_id=checklist_id,
                    expected_revision=expected_revision)

    def reply(self):
        parts = [saved_reply(record) for record in self.saved.values()]
        if self.last_error and not self.failed:
            parts.append("The requested save could not be confirmed. " + self.last_error)
        if self.failed:
            draft, error = self.failed
            parts.append("The checklist could not be confirmed as saved. " + error +
                         "\n\n" + draft["request"] + "\n\n" + "\n".join(
                             "- " + row["criterion"] + " — " + (row["response"] or "Information needed.") +
                             "".join(f" ({ref['path']}, {ref['location']})" for ref in row.get("evidence", []))
                             for row in draft["items"]))
        return "\n\n".join(parts)


def saved_reply(record):
    text = (f"Saved checklist `{record['id']}`, revision {record['revision']}.\n\n"
            f"[Download checklist]({record['download_url']})")
    pending = [item["criterion"] for item in record["items"] if not item["response"].strip()]
    if pending:
        text += "\n\nStill needed\n" + "\n".join("- " + item for item in pending)
    return text

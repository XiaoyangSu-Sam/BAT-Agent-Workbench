---
name: audit-request
description: Audit a saved request against its source documents and record missing information.
---

1. Read the specified checklist and revision. Search the learned documents independently for additional applicable rules and exceptions.
2. Examine each response and its evidence. Record a pass only when the request satisfies the cited rule. Identify missing inputs, omitted requirements and conflicts. Check extraction warnings and use needs_review when unreadable source material leaves a requirement unverified. Cite the source path, location and SHA256 returned by the document tools.
3. Save the findings with audit_request_checklist. If the draft or a source changed, inspect the current material before recording an audit. Give the requester the result and a short list of next actions.

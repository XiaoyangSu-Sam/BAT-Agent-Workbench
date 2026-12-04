# Prepare a request from reference documents

A request checklist records what the requester wants, which requirements apply, which answers they have supplied and what the auditor found. Download it as a single HTML file that opens in a browser and prints to paper or PDF. The operator chooses how to submit the finished request.

## Learn the documents

1. Open the filesystem workspace that contains your references. Place the documents in that workspace using your usual file manager.
2. Open **Agents** in the sidebar, choose **Request Writer** and select **Request checklists**. The same action is available on profiles with checklist-writing or auditing tools. Enter or choose a relative file path. **Preview** shows the text and source locations that Agent Lab can read. Use the next-page control for longer documents.
3. Choose **Learn document** for each reference you want later chats in this workspace to consult. Other chats can search the saved passages without access to the conversation that learned them.
4. When a guide is renamed or replaced, learn the new file and choose **Retire** on the old entry. Retired versions leave document search and new trials. Existing checklist citations keep their source hash, location and captured excerpt. An audit backed by retired evidence requires review. Choose **Refresh** to learn the current file at the original path again.

| File | Where a citation points | What to check in the preview |
| --- | --- | --- |
| Word (`.docx`) | Paragraph or table row | Text in the document body and its tables |
| PDF (`.pdf`) | Page | A readable text layer. For scanned pages use an OCR-processed, searchable copy |
| CSV (`.csv`) | Row, with column letters in the extracted text | The delimiter and the values on the cited row |
| Excel (`.xlsx`) | Sheet and cell range | Values and any stored formula results. Recalculate and save the workbook in Excel when results must be current |
| Markdown and plain text (`.md`, `.txt`) | Line | The cited line in the saved file |

Convert older binary Word and Excel files (`.doc`, `.xls`) to their modern formats first. For a single read, ask a chat with file access to read the workspace path. Learning a file is a separate, explicit action. Word and Excel parsing uses Python's standard library. PDF reading supports an approved installation of the pinned pypdf dependency and includes a licensed offline copy in the application. The source limit is 16 MiB per file. Split documents that exceed the documented reader limits or return a limit error.

## Draft, audit and download

You can describe the request in one sentence, including any limits on access. If the approver is still unknown, ask for a draft now. The writer can save the supplied facts, keep the unanswered requirement with its policy citation and show what you still need to provide. For a new checklist the download includes the requester's wording.

A successful save returns the checklist ID, revision and **Download checklist** in chat. The link opens the current HTML export for that ID. If you need a copy of a particular revision, download it before editing the checklist.

1. Choose **Draft a request**. In the Request Writer chat, finish the prepared prompt. For example, `/draft-request Request read-only access to the demo reporting dashboard. The owner is the Reporting Team. Use access-policy.csv and flag any missing information.`
2. Open the successful **Save request checklist** result in the authoring chat and choose **Audit revision**. The independent Request Auditor reviews that checklist revision and the guide versions it cites. The **Audit** action in the request library also opens a separate auditor chat for the current checklist.
3. Choose **Download** for the same checklist. Each item shows the requirement, answer, cited file, location and available excerpt. The audit records **Pass**, **Missing** or **Needs review**. A rule the writer skipped appears under **Required items missing from the draft**. A download taken before audit shows **Awaiting audit**.
4. Tell the writer which saved checklist to update and what to change. For example, “Change the contact on the Harbor Orchard handover to Ash Rivera.” You can also ask to rename a checklist or change its description. If several titles fit, the writer shows a numbered list. Reply with the title or number in the same chat. The writer carries forward the change you requested. You can also ask about the current answers or cancel the edit.
5. Audit and download the new revision. Return to **Independent audit results** on the original save result to see its previous attempts or download a historical audit. An edit invalidates the audit on the current checklist. An in-progress audit whose draft or pinned guide changes is marked **superseded**. Refresh affected citations before starting a new review.

Project membership groups chat titles. The learned library and saved checklists belong to the selected filesystem workspace. Chats have independent transcripts. Learning stores searchable text and source hashes locally. Retrieving a passage makes it available to the model configured for that chat. Deleting the conversation used to draft a request leaves the independently saved checklist available in the library. See [storage and backups](user-guide.md#where-chats-are-saved).

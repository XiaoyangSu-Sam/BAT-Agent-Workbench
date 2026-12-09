# Changelog

## v0.13.5

- Let the model record the operator's expected outcome and completion conditions. Feed it the original request and receipts as work progresses so it can choose another authorized route. Check the evidence the model cites before marking the result complete.
- Keep authorized browser tasks pending through sign-in. Resume the original task from a reply or **Return to Agent**. A Jira read can verify the description or the specific fields the operator requested.
- Open Jira and Confluence on Windows in a normal Edge window that follows the existing work profile. Read the approved item through Windows accessibility and release the task window when finished.
- The cumulative migration adds M18 for v0.13.4 checkouts and retains the earlier upgrade stages. [Upgrade guide](docs/updates/v0.13.5.md)

## v0.13.4

- Resume a task after a failed tool call or a clarification. Reopen the earlier Activity from the answered question, including after reloading the chat, to inspect the attempts and their results. A correction can change the file, browser target or requested section.
- Read a Jira issue's key, title and status or a named passage from Confluence in the conversation's authorized Edge session. Answers link to the observed item. Sign-in, permission and missing-item responses have distinct outcomes where the site provides that information.
- Assemble a team from General and follow independent review, corrections and delivery from the initiating chat. Answer a question there or in the member's chat. The waiting conversation resumes automatically when the member returns its result. Typed text and text entered with operating-system dictation use the same composer.
- The cumulative migration package includes M17 for v0.13.3 installations and the development preview. [Upgrade guide](docs/updates/v0.13.4.md)

## v0.13.3

- When a model stops after a tool failure, the next attempt receives the observed failure and a request for a concrete next step. Activity records the recovery tool that actually started. A directory listing with multiple possible files can lead to a question with the observed choices and resume the original task after an answer.
- Ask a clarifying question before acting, answer a waiting session and add information to work already in progress. Question choices, free-text answers and team task continuations stay linked to the original request.
- Separate Browser Use from native Computer Use. Browser Use retains the existing Edge session, grants and legacy routes. Native desktop availability is reported separately. The release includes the v0.13.2 Browser Hotfix 1 runtime discovery and recovery changes.
- Integrate the team overview, clarification cards and follow-up actions into the Workbench.
- Scale the whole Workbench on larger screens so text, controls and panels grow together. Compact layouts retain their normal size.
- From v0.13.2, apply M16 from the cumulative migration ZIP, including on installations with a partial or complete Browser Hotfix 1. [Migration and checks](docs/updates/v0.13.3.md)

## v0.13.2

- Ordinary chat and explicit Skills can diagnose a failed tool call, try a permitted alternative and verify the requested result. When the operator needs to decide, the Workbench saves the question and marks the task **Needs your input**. After an uncertain browser action, the agent checks the effect before another change.
- Computer Use can open Edge using the Python already selected in `config/execution.yaml` when the server Python cannot import Playwright. The browser receipt identifies the runtime, and the existing approvals and takeover controls apply.
- Model reasoning opens collapsed. Each turn uses its current tool definitions and permissions. Conversation handoffs keep earlier errors associated with the original task and target.
- The cumulative package upgrades a v0.13.1 repository through M15. [Migration and acceptance](docs/updates/v0.13.2.md)

## v0.13.1

- Separate team member chats from other conversations. Follow assignments and approvals in Team Queue, open a member or task, and return to the original draft.
- List and open GitHub issues from Source control. Hand off an issue directly to a Team and ask the connected model to explain it from the observed source.
- Offer the authorized tools for each model step. Continue explicit Issue and browser requests through a matching source or report the observed blocker.
- Invoke Computer Use from an ordinary chat using the installed Python, Playwright and Edge environment. Handle approval and operator control on the tool card.
- Apply M14 from v0.13.0, with earlier stages available in the cumulative package. [Migration and acceptance](docs/updates/v0.13.1.md)

## v0.13.0

- Inspect Git, review selected changes and apply operations in the workbench or chat. Push review identifies the feature ref and outgoing commits, checks them for credentials and reads the remote ref back.
- Read a GitHub issue and link a single persistent team task to its source revision and originating conversation. Use the normal Planner, Coding and review workflow.
- Attach a visible Edge window to a conversation, hand control over for sign-in, operate an authorized localhost page and save a verified workspace export. Read a selected HTTPS page after signing in manually.
- Recover explicit lookups when a useful route still has evidence to supply. The Activity view records the attempted sources and observed outcomes.
- Apply M13 from v0.12.0. The cumulative transfer package also supports the previous source stages. [Migration and acceptance](docs/updates/v0.13.0.md)

## v0.12.0

- Create, teach and try workspace specialists from ordinary instructions. Writers with checklist grants deliver saved requests in their own chats. Independent review links the draft revision, guide versions and original chat.
- Load Skills on demand, import reviewed GitHub folders by commit, and inspect which instructions went into a model request. Correct an in-progress task or queue a separate turn after success.
- Store named model connections in `config/model.yaml`, retaining existing connection IDs, credentials and defaults through migration.
- Run source-free local browser checks in Edge. Coding can reuse an approved scenario and link failed and repaired reports. Save local feedback drafts and retain citations when learned policies retire.
- Apply M12 from v0.11.4, or M11 and M12 from v0.11.3. The cumulative archive includes earlier supported stages, an English Copilot prompt and destination acceptance steps. [Migration and acceptance](docs/updates/v0.12.0.md)

## v0.11.4

- Test connection shows the deployment's reported context window, output ceiling and parameter list when available. Additional short-answer probes show the requested allowance and observed output separately.
- New connections support automatic output budgeting. Existing manual budgets carry over. Context management and model requests share the effective allowance.
- The M11 transfer stage updates v0.11.3 installations. [Migration and acceptance](docs/updates/v0.11.4.md)

## v0.11.3

- Request Writer can resolve an edit across a clarification and preserve unrelated checklist fields and source citations.
- Specialist creation includes guidance for working from supplied facts and returning the saved role to the user.
- The workbench isolates unsent chat text. The runtime checks explicit file-save claims and protects an active installation from duplicate starts.
- M10 updates v0.11.2 installations. [Migration and acceptance](docs/updates/v0.11.3.md)

## 0.11.2 — Request Writer and reusable specialists

- Request Writer can use learned requirements to draft a checklist, retain the requester's wording and flag missing answers. Its save receipt gives the stored ID, revision and an HTML download link that also works after reopening chat. A failed store operation returns the submitted draft and error.
- Describe a specialist's job and expected output in a General or Agent Builder chat with `/create agent`. The creation tool saves a reusable workspace profile under the normal write approval policy. Updates to existing profiles use the reviewed source and its hash. [Create a specialist](docs/agent-profiles.md#create-a-specialist)
- The cumulative migration adds M9 for installations on v0.11.1. [Migration and verification guide](docs/updates/v0.11.2.md)

## 0.11.1 — Agentlab workbench

- Agentlab opens in light mode and remembers the chosen theme, sidebar width, editor and explorer sizes, conversation width and writing-area height in the browser.
- Select another specialist from the composer to open a separate conversation. Send `/agent <id>` to switch the role of an idle standalone chat and keep its transcript. The composer shows the active role, run state and approval controls.
- Open the team activity indicator in the header to find working members, act on approvals and see completed tasks. Each chat has an actions menu. **Current file** is opt-in, and request checklists open from eligible profiles under **Agents**.
- The cumulative migration adds M8 for v0.11.0 installations. [Local update and M8 file list](docs/updates/v0.11.1.md#m8-file-list)

## 0.11.0 — workspace changes, MCP connections and chat roles

- Connect GitHub, Atlassian Jira and Confluence, or a custom HTTP MCP server. Choose the exposed tools. Hosted connections support browser sign-in or operator-supplied credentials. BAT requests approval for every external write.
- Pin conversations to their working directory and browse nested folders from Files. Completed turns record paths, textual additions and deletions and expandable diffs from file tools and local commands.
- Switch an existing standalone conversation to a specialist from chat or the terminal. Import YAML profiles, create personal roles with General, and bind installed Skills to a reusable role.
- The cumulative migration contains M7 for v0.10.1 destinations and all earlier supported stages. See the [offline update guide](docs/updates/v0.11.0.md).

## 0.10.1 — local agent discovery and editing

- Open a workspace containing Claude Code, GitHub Copilot or Codex agent files to select them alongside built-in roles. Use `.github/agent.md` or `.claude/agent.md` for a single local role. Copilot Markdown downloads use the filename `agent.md`.
- Inspect a role's instructions, allowed tools and Skill scope at the chat role picker. Edit its original Markdown or TOML with conflict detection. Built-in prompt edits are private installation overrides.
- The offline package adds M6 for installations already on v0.10.0. [Local migration and verification](docs/updates/v0.10.1.md)

## 0.10.0 — chat projects and request checklists

- Group new and existing conversations into projects. Each chat has its own role, history and context. Delete a standalone chat or clear a team member's conversation from the sidebar.
- Preview and read DOCX, PDF, CSV and XLSX with source locations. Learn selected workspace documents once and look up their requirements from later chats.
- Draft a request with the Request Writer and review its saved revision in a separate Request Auditor chat. Download a standalone HTML checklist that includes source excerpts and outstanding requirements.
- The cumulative offline migration adds M5 for installations on v0.9.0. [Apply or merge the local package](docs/updates/v0.10.0.md)

## 0.9.0 — persistent delivery goals and automatic context handoff

- `/goal` pursues an engineering outcome across model rounds. It tracks actual verification, deployment and post-deployment checks for the same revision. `/goal --local` ends at verification. Goals support status, pause, resume and clear.
- Long chats and tool-driven runs can compact their working history and carry a checkpoint forward. Their original transcripts are retained for inspection.
- A single cumulative offline migration ZIP includes the earlier specialist agents, team workflows, slash commands and Skills. [Local migration guide](docs/updates/v0.9.0.md)

## 0.8.1 — general chat, slash commands and local migration

- General answers everyday requests directly. Editable Markdown supplies each role's instructions. A context event records which role, tools and Skills the model actually received.
- Type `/` in a chat to create agents and Skills, invoke a visible Skill, or plan and review with read-only tools for one turn. Four engineering Skills ship with pinned sources and licenses.
- The offline Python example runs when explicitly requested in a capable chat. Server-side model bindings and scoped Skill previews follow the active specialist.
- One local ZIP contains the previous milestones, current source, merge and rollback helpers, and the Copilot handoff. [Local migration guide](docs/updates/v0.8.1.md)

## 0.8.0 — specialist agents and project teams

- Define a specialist with instructions, allowed tools, Skills and a local model connection. Use Claude Code Markdown as the workspace format and exchange definitions with Codex and VS Code Copilot.
- Delegate between project conversations, coordinate concurrent tools, approve material plan changes, and prepare a local release candidate backed by test runs and independent reviews.
- Compare four real coding workflows with a frozen offline benchmark. Transfer each milestone as reviewable UTF-8 text using the existing Python. [Milestone handoff](docs/updates/v0.8.0.md)

## 0.7.7 — portable Skill import

- Import complete Skill folders from a configured Git repository, a ZIP or an extracted directory in the Skills panel or through chat.
- Select individual Skills or install a batch. Existing folders with different contents are reported as conflicts and preserved. New folders become available immediately.
- The [incremental update guide](docs/updates/v0.7.7.md) includes the changed files and Copilot prompt.

## 0.7.6 — JupyterHub execution

- Select a personal JupyterHub Python kernel and working directory per conversation. Run cells, local script source or individual local notebook cells on that kernel.
- Review the execution target at approval time. Notebook outputs return to the local notebook, and generated files stay in the remote working directory.
- For customized installations, use the [incremental update instructions](docs/updates/v0.7.6.md).

## 0.7.5 — source packaging

- Release archives use the reviewed manifest. Maintainers can add a staged file explicitly when refreshing it.
- Update guides use relative links. Public examples and setup prompts can be reused across installations.

## 0.7.4 — web search and a vision diagnostic
- Added the `web_search` chat tool for a configured SearXNG or Brave Search service. Search results include clickable sources.
- Added a saved-model diagnostic that asks a vision model to read a generated image and complete a native tool round trip.

## 0.7.3 — repository guides
- Added a human-facing README and a root AGENTS.md for coding agents. Source deployment seeds missing agent instructions and preserves an existing root guide.
- Documented how to use the running workbench to edit and verify a separate Agentlab checkout. Included an implementation proposal for browser and Windows Computer Use.

## 0.7.2 — Nemotron transport compatibility
- Documented the NVIDIA Nemotron 3.5 Super VL Chat Completions contract and live verification.
- Preserved same-turn native tool reasoning for the supported model and validated structured replies before dispatch.
- Distinguished truncated readiness responses from complete chat and strengthened the tool diagnostic.
- Exposed the output token budget, requested complete JSON, and reported unexpected event streams and upstream request IDs.

## 0.7.1 — model switching and conversation controls
- Added a conversation approval selector for Ask for approval, Approval for me, and Full access.
- Made adding and switching saved models explicit. The active connection shows the latest chat check and can be checked from the header.
- Added green, yellow and red context levels, with a labeled fallback for the local input limit. Reduced the composer height and kept it resizable.
- Guided the assistant to identify scope and verification steps in ordinary chat, and documented the order for Plan Mode and context compaction.

## 0.7.0 — conversation workspace and execution approvals
- Made chat the main surface, with searchable conversation history on the left and an optional right file editor that can close, resize or expand.
- Added Approve once, Allow all for this conversation, and revocation. Conversation permission persists across restarts; other conversations and write approval rules stay separate.
- Added exact request URLs and normalized blank YAML API keys for services without authentication.
- Added an English file-by-file update guide and Copilot prompt, with existing-environment and local-data preservation requirements.
- Updated English documentation and rebuilt the editor's accessible label from source. Runtime dependencies are unchanged.

## 0.6.1 — existing environment updates
- Made checking and reusing an existing project interpreter the default startup path.
- Added a manual source replacement checklist and updated the Copilot setup guide.
- Documented direct source startup when dependencies are already available, without an install or environment creation step.
- Added upper-version checks so incompatible existing dependencies do not report ready.

## 0.6.0 — installation and replacement
- Added verified source deployment with preview, backup, recovery and optional fresh local configuration.
- Preserved existing repository settings, Skills and workspace data during replacement.
- Added a local prerequisite checker and Copilot environment setup instructions.
- Simplified product documentation and bundled blank connection examples.
- Published a source integrity manifest for release and source ZIPs.

## 0.5.2 — connection screen and model timing
- Simplified the connection screen to show the product name, version and available features.
- Removed endpoint URL and model-name examples from the connection inputs.
- Added a live model-wait timer and persisted response time for each model call, excluding tools and approval waits.
- Kept timing metadata out of provider messages and handled failure, cancellation and page reload.

## 0.5.1 — workspace access without a model
- Added an explicit entry to browse/edit local files and inspect Skills without model configuration.
- Clearly marked disconnected chat and kept the workspace accessible while connecting.
- Remembered workspace preview across page reloads in the current browser session.

## 0.5.0 — English workbench and model feedback
- English default UI with saved/discovered model dropdowns and optional credentials.
- Actionable connection diagnostics from actual HTTP phases, with cautious VPN/IP guidance.
- Asynchronous conversation, sanitized Markdown, model-provided reasoning toggle and an honest context usage ring.
- Guarded Skill authoring, SHA256 updates and immediate registration.
- Preserved connection settings when editing saved models; no session key persistence.
- Complete user, connection, Skill, API, migration and acceptance guides.

## 0.4.0 — conversational coding workbench
- Replaced the dashboard with file explorer/chat, central CodeMirror editor, optional registered Skills panel, and output/change views.
- Added first-run model connection page with optional API Key and a real Test connection request before entering.
- Added complete file editing, new files, workspace selection, stale-save conflict handling and automatic refresh after agent changes.
- Kept model switching, tool approvals, diagnostics and conversation persistence.
- Bundled editor assets locally and added backend/browser integration checks.

## 0.3.0 — initial release
- Python/FastAPI local UI, packaging with uv and pinned uv.lock.
- OpenAI-compatible Chat Completions with endpoint normalization and optional authentication.
- Explicit native / JSON / chat-only modes and a read-only tool roundtrip diagnostic.
- Sequential agent loop with schema validation, bounded steps/context and typed errors.
- Local file read/search/create/edit, SHA256 conflict handling, diffs and pre-edit snapshots.
- Script, argv command and optional Notebook execution, bounded output, timeouts and cancellation.
- Skill metadata discovery, instruction/resource loading and runtime refresh.
- Per-operation approvals, denial stops, SQLite history and conservative interruption handling.
- Offline scripted model with real local execution.
- Automated tests and browser smoke verification.

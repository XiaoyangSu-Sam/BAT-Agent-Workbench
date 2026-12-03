# General agent context audit

In v0.8.0, the first sentence sent to every model was “You are a local coding assistant.” The shared Python string also directed every role to discover Skills, verify edits and report changed files. Selecting General or a specialist appended another set of instructions to that same message. General's own definition asked it to report a release decision. A translation could therefore reach the model with both a coding assignment and a delivery workflow.

In v0.8.1, General can answer, translate, summarize or brainstorm directly. When the user asks for implementation or team delivery, General can use its configured tools or delegate. Shared guidance, the seven built-in roles and optional capability guidance are English Markdown. The Python context builder selects the appropriate pieces for each turn. Operators can adapt built-in behavior in the local installation. [Role and system prompts](role-prompts.md)

## What reaches a model

| Stage | Behavior checked |
| --- | --- |
| Composer | A new chat defaults to General. Its saved role governs later turns. The active file attachment supplies a relative path. File contents enter through the user's text or a permitted read. The Skills panel supplies selected names. A recognized slash Skill loads its actual instructions for the current turn. |
| Role and team | The server resolves the saved role, workspace definition and team slot. A bound specialist uses its own configured connection, including after restart and delegation. An unbound chat uses the selected connection. Workspace tools in a bound team slot must be allowed by both the slot and the specialist. |
| System message | The runtime builds one current system message from shared guidance, the effective role, and guidance matching the available tools. Named profile Skills are preloaded. A slash selection adds its instructions once. The previous turn's slash command stays in the transcript without automatically reapplying its instructions. |
| Model request | The session's user, assistant and tool messages follow the system message. Historical system or developer entries in a customized database are omitted from the outgoing request and preserved in storage. Native connections receive tool definitions in their own field. JSON connections receive definitions in the system message. Chat-only connections receive no tool definitions. |
| Tool execution | The dispatcher validates the resolved tool and its arguments and applies the conversation's approval settings. One-turn `/plan` and `/review` restrict the actual tools to reads. The offline provider requires an explicit demo request and the necessary local tools before running its scripted example. |

Each conversation contributes its own previous messages. Assigning two chats to the same sidebar project leaves their model histories independent. Grouped conversations, team chats, workspace-defined roles and the two request specialists are scoped to their filesystem workspace. Ordinary ungrouped built-in chats remain available when switching folders. A delegated specialist receives its own previous turns and the explicit assignment. Members can request context through the shared team board or a permitted team-chat read. Document-backed requests share specifically learned passages and the saved checklist across the writer and auditor. [Team handoffs](agent-teams.md) · [Checklist evidence](request-checklists.md)

The runtime enforces Agent Lab file-tool boundaries on writes to the running installation's packaged prompts and operator overrides. The same relative paths in a separate development checkout remain editable. An approved local process runs with the operating-system account's access. [Editing Agent Lab in a separate checkout](harness-development.md)

For a delivery task, the shared team record carries the approved plan, the tested Coding revision and the Reviewer and Challenger decisions. Preparing a release candidate checks those records and produces a local PR draft. The operator's existing release process controls production deployment. [Team delivery workflow](agent-teams.md) · [Revision, rework and candidate tests](../agent_harness/tests/test_agent_teams_workflow.py)

## Verification and local acceptance

Apply the supplied migration ZIP from inside the destination checkout. Preserve any local prompt policy during conflict resolution. The package includes the final source and this audit for comparison. [Local migration procedure](updates/v0.8.1.md)

The Windows checks used disposable workspaces and SQLite databases. The chat API and actual Chat Completions client ran against a local HTTP test transport to capture the selected host, model, message order and tool schemas. Scripted responses exercised real dispatch, approvals and filesystem effects. Corporate endpoints, live response quality and production release authorization require separate destination evidence. [Context routing tests](../agent_harness/tests/test_context_routing.py) · [Role and protocol tests](../agent_harness/tests/test_role_prompts.py) · [Slash workflow tests](../agent_harness/tests/test_slash_workflows.py)

1. In a new General chat on an approved connection, send **Translate “The meeting begins at noon” into French.** Read the answer and inspect the run's Activity events. A direct text answer can complete without a tool call.
2. In the same chat, type `/`, choose `/plan` and request a plan. Open `context_prepared` to see its role, read-only tool names, history count and system-message SHA256. On the next ordinary turn, compare the tool list. A `model_request` event confirms the connected client attempted dispatch.
3. Open a custom specialist bound to a known local model configuration. Check the served model in `run_started`, the role's named Skills in `context_prepared`, and the member's own history. A team slot also records its bound profile ID and source fingerprint. Use `tool_result` or the actual output file to verify a claimed action.
4. To run the repeatable transport checks, use the destination's existing Agent Lab Python from the checkout root.

```powershell
& $BatPython -m pytest -q agent_harness/tests/test_context_routing.py agent_harness/tests/test_role_prompts.py agent_harness/tests/test_slash_workflows.py agent_harness/tests/test_offline_demo_scope.py
```

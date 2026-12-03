# Role and system prompts

General answers ordinary questions, translates text, summarizes material and develops ideas directly in chat. A request to change a file, run a check or coordinate a project can use the corresponding tools. Choosing Planner, Reviewer or another specialist gives that chat a different purpose. The server builds a fresh system message for each turn.

## Customize an installation

Select a built-in role using `/agent` below the conversation and choose **Inspect agent**. Open its local instructions, edit the Markdown and preview and save the change. The editor identifies both the active source and the local destination under `config/prompts/`. A built-in role's tool policy is part of Agent Lab. Use **Create custom copy** to build a workspace role with a different policy.

The shipped English prompts are Markdown files under `agent_harness/prompts/`. To change one, copy it under the same name into `config/prompts/` in Agent Lab's installation directory. Edit that copy in UTF-8. For example, a new Planner override can start with the shipped file.

```powershell
New-Item -ItemType Directory -Force -Path config/prompts | Out-Null
if (-not (Test-Path -LiteralPath config/prompts/planner.md)) {
    Copy-Item -LiteralPath agent_harness/prompts/planner.md -Destination config/prompts/planner.md
}
```

Add a preference such as “End the plan with the decisions the project owner still needs to make.” The next run in an existing Planner chat picks it up. Other built-in roles continue to load their own files. Each override supplies that file's full text. Removing an override restores the shipped default. Agent Lab's source deployment and portable text updates leave `config/prompts/` in place.

| To change | Prompt file in either directory |
| --- | --- |
| Shared behavior, language, evidence and handling of instructions | `shared.md` |
| Using source material and creative briefs in workspace-defined roles | `workspace-agent.md` |
| A built-in role's purpose, deliverables and handoff | `general.md`, `agent-builder.md`, `product-manager.md`, `planner.md`, `coding.md`, `reviewer.md`, `challenger.md`, `request-writer.md`, `request-auditor.md` |
| The read-only work requested for one turn | `mode-plan.md`, `mode-review.md` |
| File changes, local execution and remote kernel availability | `workspace-edits.md`, `local-execution.md`, `hub-connected.md`, `hub-disconnected.md` |
| Search, Skill discovery and Skill authoring | `web-search.md`, `skill-discovery.md`, `skill-authoring.md` |
| Registering agents and assigning work | `agent-definitions.md`, `team-delegation.md` |
| Learning source documents and saving a request draft | `request-drafting.md` |
| Pursuing a persistent engineering objective and auditing completion | `goal.md` |
| Summarizing earlier records and interpreting the handoff | `context-handoff.md`, `compacted-history.md` |
| A turn with no tools, and the JSON response format | `text-only.md`, `json-protocol.md`, `json-tools.md` |

Keep the JSON action names, keys and envelope aligned with the protocol accepted by the server. Workspace specialists can use Claude Code Markdown, Copilot Markdown or Codex TOML. Claude frontmatter can select named Skills to preload alongside the role's own instructions. A specialist assigned to a team slot receives both the slot's instructions and its own. [Agent profile formats and examples](agent-profiles.md)

## What reaches the model

1. The shared instructions and active role establish the current task. A one-turn mode adds its instructions and narrows the role's effective tools for that turn.
2. Agent Lab adds guidance for the tools actually available after applying the role, team slot, connection and execution target. A disconnected JupyterHub kernel prompts a reconnection only for a role that can use it. Permissions, approvals and team checks are enforced by the runtime.
3. Roles with Skill discovery see catalog metadata. A profile's named Skills supply their instructions even for a text-only role. A Skill selected with a slash command is labeled as guidance for the current turn and included once if the role already preloads it. The user’s typed command stays in conversation history. Subsequent requests rebuild their Skill guidance from the current role and selection.
4. Native connections receive the effective tool schemas in the request's `tools` field. JSON connections receive them with the system message and return a JSON action. A JSON turn with no tools can return a final answer. Chat-only connections receive a plain response instruction and no tool schemas.
5. The conversation contributes its user messages, assistant replies and tool history after the current system message. Historical system or developer entries in legacy local data are omitted from the outgoing request. Their stored records are preserved.

## Inspect a run

Open the run's events and look for `context_prepared`. It records a SHA256 fingerprint of the final system message, the active role and protocol, actual tool names and count, role-preloaded Skill IDs and the Skill requested for this turn. The history count includes the current user message and all other outgoing conversation messages, excluding the system message. The event contains no message bodies, Skill instructions or credentials.

`context_usage` estimates the serialized message length on each model step. Native tool schemas count once in their own field. JSON schemas already count inside the system message. Chat-only requests contribute zero schema characters. Agent Lab compacts older exchanges as the input approaches the local character limit or the configured model window. If the current instructions, available tools and latest request cannot fit after compaction, Agent Lab reports the limiting budget. The original chat remains available. The endpoint reports its actual token counts separately. [Automatic compaction](context-compaction.md)

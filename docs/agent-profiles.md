# Agent profiles

Choose a role when opening a chat. General answers questions, translates and summarizes material, and can use tools or specialists for tasks that need them. Each chat retains its role. Open a new chat to select another role. The shared behavior and nine built-in role instructions can be edited as Markdown. [Customize role and system prompts](role-prompts.md)

To create an engineer with a repeatable debugging workflow, send `/create agent Create a Python software engineer named python-engineer. Give it workspace read, edit, write and approved execution tools. Bind systematic-debugging for bug investigations and inherit the current model.` The builder previews its Claude-format file and reports the saved path. Select that profile for a new chat or bind it to a team's Coding seat. An installed private Skill can be named in the same request.

| Built-in role | Work |
| --- | --- |
| General | Handles conversation, writing and analysis directly. Uses tools, creates specialists or coordinates delivery when the request calls for them. |
| Agent Builder | Drafts, previews, saves and exports agent definitions. |
| Product Manager | Defines scope and acceptance criteria, proposes the plan and hands implementation to Coding. |
| Planner | Reads the project and proposes implementation steps and checks. |
| Coding | Changes workspace files and runs the checks permitted by the selected execution target. |
| Reviewer | Reads the approved plan, actual changes and test evidence and records findings. |
| Challenger | Traces edge cases and failure paths and challenges the evidence for release. |
| Request Writer | Retrieves learned requirements and saves a cited draft checklist. |
| Request Auditor | Reviews a saved draft from a different session, verifies its sources and records missing criteria. |

Request Writer and Request Auditor stand-alone chats belong to their original workspace. Use the workbench's **Request checklists** dialog to open either role with the appropriate Skill. [Request workflow](request-checklists.md)

## Create a specialist

1. Open a General or Agent Builder chat. For example, ask “Create a release-notes editor that reads the changelog, groups user-facing changes and returns a draft. Give it read and search tools.”
2. The model calls `preview_agent` with native source. The result shows the effective tools, Skills, model binding and canonical file content. A request to create the role can then use `save_agent`. Only the latest preview ticket from that run can be saved. The conversation’s normal write approval policy applies.
3. Open the role picker in a new chat. BAT discovers the saved file in the active workspace. Existing role chats read the current definition at the beginning of the next run.

The **Agents** dialog also accepts a file or pasted text. Choose its source format, preview the definition and save it. **Load profile** opens an existing definition for editing. Saving an update requires its current SHA256. To copy a built-in, give the copy a new name.

New definitions go in `.claude/agents/<id>.md`. BAT also discovers definitions in subdirectories of that folder. The frontmatter name identifies the role. Conflicting names, reserved built-in names and invalid definitions appear in catalog warnings. The active workspace determines which custom roles are available. A standalone chat created with a custom role belongs to its original workspace. Reopen that workspace to resume the chat with its role definition and model binding.

```markdown
---
name: release-notes-editor
description: Prepare user-facing release notes from the workspace changelog.
tools: [Read, Glob, Grep]
model: inherit
---

Read the changelog and the release criteria. Group changes by user impact.
Return a Markdown draft, cite its source files and flag entries that need confirmation.
```

### Configure a software engineer for a team

Import the Skill folders you have permission to transfer through **Skills → Import Skills**. A collection such as Superpowers can contain several individual Skills. Use the exact names discovered in the destination registry. [Offline Skill folder import](skills.md#import-skill-folders)

Paste this into a General or Agent Builder chat after import.

```text
Create a workspace agent named python-engineer. It maintains Python services using this project's existing dependencies and test commands. Inspect the registered Skills for Ponytail, the Superpowers test-driven-development workflow and Understand Codebase. Bind the exact installed Skill names. If any are missing, tell me which folders to supply before saving. Give the agent Read, Glob, Grep, Edit, Write, Bash and Skill. Inherit the model connection. Its handoff should identify changed files, tests actually run and any unresolved acceptance criterion.
```

When creating a team, choose **python-engineer** in **Coding profile**. Product Manager can then address the team's Coding member by its usual role. The same workspace profile can also start an independent chat.

## Tools and Skills

| Claude tool | BAT capability |
| --- | --- |
| `Read`, `Glob`, `Grep` | Read a text file, list workspace files and search file contents, respectively. |
| `Edit`, `Write` | Edit an exact match or write a file with BAT’s SHA256 overwrite check. |
| `Bash` | Run a local argument vector, a Python script or a notebook. BAT’s target selection and existing execution approvals still apply. |
| `Skill` | List the selected Skills and read their instructions and resources. |
| `WebSearch` | Use BAT’s public search tool when a provider is configured. |

Omitting `tools` on import selects `Read`, `Glob` and `Grep`. An explicit empty list produces a text-only custom role. Unavailable tool names appear in preview warnings. A recognized Claude deny entry removes the entire tool, including an entry such as `Bash(git push *)`. `permissionMode: plan` removes writing, execution and external search. BAT rejects source fields it cannot enforce, including hooks, MCP servers, isolation and elevated permission modes. A supported `maxTurns` can further reduce the runtime step limit.

Use `skills: [my-skill]` to preload a Skill’s complete `SKILL.md` in the role prompt. BAT resolves each name against the installed registry and the active workspace’s `.claude/skills`, `.agents/skills` and `.github/skills` directories. A folder id or its unique declared name can select it. BAT’s Skill catalog scans up to 200 registered Skills per source. Missing and ambiguous matches block registration or use. The limit is 16 names and 30,000 characters of total Skill instructions. The overall run context limit also applies.

Custom roles get access to the named Skills. A role with an empty selection has an empty Skill catalog. Providing a Skill preloads its instructions even when the role lacks the `Skill` tool. Reading a resource additionally requires the relevant read tool. Invoking its script or notebook requires the corresponding execution tool. Built-in roles use the installed catalog. Tool schemas and dispatch both use the role’s effective permissions.

Ordinary model-dispatched file writes protect the workspace’s `.claude/agents`, `.codex/agents` and `.github/agents` directories. Scoped file reads, searches and script lookups also check the selected Skill folders. An approved local program runs with the operating-system account’s access and can change files independently of those BAT file checks. The JupyterHub tools use the separately selected remote target and are available to General and Coding when connected. Read-only roles have no execution tool.

## Models and export

With `model: inherit` or an omitted model, the role uses the chat’s selected BAT connection. An explicit native model must match a configured BAT connection id or a unique served model name. For other models, select the intended connection in the preview. BAT saves an explicit local binding as `x-bat-model-connection` in the workspace definition. Exported files omit this field. The API returns the effective connection id separately. To clear a binding, load the profile, choose **Inherit session connection** and use `model: inherit` or remove the native model field before saving.

| Destination | Project file | Transfer behavior |
| --- | --- | --- |
| Claude Code | `.claude/agents/<id>.md` | Exports YAML frontmatter and a Markdown prompt with explicit native tools. Claude preloads selected Skills and the native `Skill` tool can discover additional Skills in that host. |
| Codex | `.codex/agents/<id>.toml` | Exports the native name, description, developer instructions and supported feature reductions. The parent Codex session controls the sandbox and effective tools and Skills. Configure it to match the intended access before use. |
| VS Code / GitHub Copilot | `.github/agents/<id>.agent.md` | Exports instructions and explicit native tool aliases. An alias is emitted when the BAT role grants its full group. For example, `search` requires both listing and text search. |

Third-party Codex TOML imports default to workspace reads. An explicit `sandbox_mode = "workspace-write"` narrows to BAT’s workspace read and edit tools. A `read-only` declaration forces read-only operation. BAT’s own Codex downloads include a TOML comment carrying the portable tool list for re-import. Native Codex ignores this comment. Reasoning and verbosity preferences use the BAT connection defaults and produce a preview note. Unsupported native security or Skill configuration requires an adaptation before import.

Copilot file imports use the source filename for the portable id, or normalize a provided display name when the file is pasted. BAT maps supported read, search, edit, execute and web aliases. The native Copilot web alias also grants fetching, so BAT omits that alias when exporting a search-only capability. A downloaded profile contains its portable instructions. Team receipts, delegation, approval state and other BAT-only tools belong to the BAT runtime. Read the export notes and configure model availability and native Skills in the destination host.

The native file specifications describe the host-specific settings and inheritance. [Claude Code subagents](https://code.claude.com/docs/en/sub-agents) · [Codex custom agents](https://developers.openai.com/codex/subagents/) · [GitHub Copilot custom agents](https://docs.github.com/en/copilot/reference/custom-agents-configuration) · [VS Code custom agents](https://code.visualstudio.com/docs/agent-customization/custom-agents)

## Local API

Use the workbench’s existing same-origin token for these endpoints.

| Operation | Request |
| --- | --- |
| List agents and discovery warnings | `GET /api/agents` |
| Inspect a role and its bindings | `GET /api/agents/{id}` |
| Validate and preview the canonical file | `POST /api/agents/preview` |
| Save the canonical file | `POST /api/agents/save` |
| Export native source and compatibility notes | `GET /api/agents/{id}/export?format=claude\|codex\|copilot` |

Preview and save accept `content`, `format`, optional `filename` and optional `model_id`. For existing files, include `expected_sha256` from the loaded profile when saving. The response contains `agent`, `content`, `filename` and `warnings`. A preview can also include `target_format` to receive an `export` object with the native destination file and its warnings before registration. Exports of saved profiles include the canonical source SHA256 for conflict checking.

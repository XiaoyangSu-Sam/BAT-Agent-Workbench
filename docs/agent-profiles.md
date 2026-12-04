# Agent profiles

Click the agent name below the composer or type `/agent` to open the role picker. Choosing another role in a saved conversation opens a new draft and keeps the original chat in history. To change who answers in the same standalone chat, send `/agent <id>` or select **Agents → Use in this chat**. Send `/agent status` to inspect the active profile and its Skills. A team chat keeps its assigned seat. [Agent commands and terminal access](agent-commands.md)

General answers questions, translates and summarizes material, and can use tools or specialists for tasks that need them. The shared behavior and nine built-in role instructions can be edited as Markdown. [Customize role and system prompts](role-prompts.md)

To create an engineer with a repeatable debugging workflow, send `/create agent Create a Python software engineer named python-engineer. Give it workspace read, edit, write and approved execution tools. Bind systematic-debugging for bug investigations and inherit the current model.` The builder validates its Claude-format file and reports the saved path. Select that profile for a new chat or bind it to a team's Coding seat. An installed private Skill can be named in the same request.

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

Request Writer and Request Auditor stand-alone chats belong to their original workspace. In **Agents**, choose one of these profiles and open **Request checklists** to draft or audit a request with its corresponding Skill. [Request workflow](request-checklists.md)

## Create a specialist

1. Open a General or Agent Builder chat. Describe what you have and what you want back. For example, send `/create agent Make me a helper that reads the changelog and drafts release notes for customers.` The builder can choose a name, instructions and suitable tools from that brief.
2. The builder uses `create_agent` to validate the definition and write a project profile. Draft-only requests and updates to an existing role use `preview_agent` to inspect the source, effective tools, Skills and model. Saving an update uses the latest preview ticket from that run. The conversation’s normal write approval policy applies.
3. Open the role picker and select the saved profile to start a new chat. To continue a standalone conversation with that role, send `/agent <id>` or select **Use in this chat** in the Agents dialog. Agent Lab discovers the saved file in the active workspace. Existing role chats read the current definition at the beginning of the next run.

For an existing role, choose **Inspect agent** beside the agent name below the composer. The inspector identifies the local file, allowed tools, named Skills and model binding. Preview and save to edit the original Markdown or TOML. Built-in roles can save an installation-local prompt override or be copied to a new workspace role. Saving uses the workspace, source path and file hash you opened. Reopen the source after an external edit. The next run in that role uses the saved instructions. Activity's `context_prepared` event records the actual tool names and preloaded Skill IDs for that run.

Open the folder containing the hidden directories as the Agent Lab workspace. Compatible definitions appear together without an import.

| Workspace file | How Agent Lab identifies it |
| --- | --- |
| `.claude/agents/<file>.md` | Claude YAML frontmatter supplies the role id, tool list and optional named Skills. |
| `.claude/agents/<file>.yaml` or `.yml` | A standalone mapping uses `name`, `description`, and either `instructions` or `system_prompt`. |
| `.github/agents/<id>.md` | The filename supplies the id. A native display name appears in the picker when provided. A Markdown-only role can use its first nonempty line for its description. |
| `.codex/agents/<file>.toml` | The native `name` and `developer_instructions` supply the role id and instructions. |
| `.github/agent.md` | The project's single Copilot-format role has the id `agent`. Its optional frontmatter name appears in the picker. |
| `.claude/agent.md` | Agent Lab recognizes a single Claude definition directly under `.claude` using its frontmatter name. |

Agent Lab also scans subdirectories of the three agent directories. Files such as `AGENTS.md`, `CLAUDE.md` and `.github/copilot-instructions.md` describe project-wide instructions and stay out of the `/agent` menu. A duplicate role id disables its competing definitions and lists their paths. Reserved names and invalid or unsupported definitions produce a catalog warning. A custom-role chat belongs to its original workspace.

**Agents** also accepts an imported file or pasted text. New definitions created or imported through Agent Lab are saved as `.claude/agents/<id>.md`. Tools refer to capabilities registered by the runtime. Named Skills refer to existing Skill directories. Edit the role file to change these assignments. Registration and inspection run locally. Saving a definition does not commit or push files. To keep a new untracked personal role out of Git in a shared workspace, add its exact path to that checkout's `.git/info/exclude`. An already tracked file follows the project's normal review workflow.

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

| Claude tool | Agent Lab capability |
| --- | --- |
| `Read`, `Glob`, `Grep` | Read a text file, list workspace files and search file contents, respectively. |
| `Edit`, `Write` | Edit an exact match or write a file with Agent Lab’s SHA256 overwrite check. |
| `Bash` | Run a local argument vector, a Python script or a notebook. Agent Lab’s target selection and existing execution approvals still apply. |
| `Skill` | List the selected Skills and read their instructions and resources. |
| `WebSearch` | Use Agent Lab’s public search tool when a provider is configured. |

Omitting `tools` on import selects `Read`, `Glob` and `Grep`. An explicit empty list disables those native tools. Unavailable tool names appear in preview warnings. A recognized Claude deny entry removes the entire tool, including an entry such as `Bash(git push *)`. `permissionMode: plan` removes writing, execution and external search. Agent Lab rejects source fields it cannot enforce, including hooks, MCP servers, isolation and elevated permission modes. A supported `maxTurns` can further reduce the runtime step limit.

Add `x-bat-request-grants` to a Claude-format or YAML workspace profile to give it access to the [request library](request-checklists.md). `knowledge-read` searches learned documents. `checklist-read` opens saved requests. `checklist-draft` includes both reads and permits saving and revising drafts. Plan mode limits draft access to the two read grants. Preview and Inspect show the effective tools. A Claude-format export preserves the grants for another Agent Lab workspace.

Ask General or Agent Builder in plain language to create a specialist. To teach an existing workspace agent a reusable rule, open **Agents**, choose the agent and use **Teach future behavior**. Agent Builder receives the correction and updates the selected definition against its current source hash. Keep corrections to one checklist in that checklist's conversation.

Use **Try a request checklist** on a saved drafting agent to choose a learned policy and enter a fictional request. Each trial opens a separate chat pinned to that profile revision. A saved trial draft and its download stay in that chat's trial library. Open a regular chat with the agent for live requests.

`skills: [my-skill]` binds a Skill and loads its instructions by default. Use `x-bat-skill-load: {my-skill: on-demand}` in the profile, or `/agent bind my-skill`, to list it for the role and fetch its instructions when needed. Use `/agent bind my-skill --always` to load it on every turn. Agent Lab resolves each name against the installed registry and the active workspace’s `.claude/skills`, `.agents/skills` and `.github/skills` directories. Missing and ambiguous matches block registration or use. A profile may bind up to 16 names. Preloaded and explicitly selected instructions share a 30,000 character turn limit and use the model's normal context budget.

Custom roles get access to their named Skills. Select a permitted Skill in the composer or by slash command to supply its body for that turn, including in chat-only mode. Implicit Skill discovery and resource reads require their tools. Running a Skill script or notebook requires the corresponding execution tool. Built-in roles use the installed catalog. Activity links each selected, preloaded or retained Skill body to the attempted model request, including the model step, provider attempt, size and hash. A local validation error can stop a request before this entry is recorded.

Ordinary model-dispatched file writes protect the three agent directories and the recognized direct role files. Scoped file reads, searches and script lookups also check the selected Skill folders. An approved local program runs with the operating-system account’s access and can change files independently of those Agent Lab file checks. The JupyterHub tools use the separately selected remote target and are available to General and Coding when connected.

## Models and export

With `model: inherit` or an omitted model, the role uses the chat’s selected Agent Lab connection. An explicit native model must match a configured Agent Lab connection id or a unique served model name. For a new import, the connection selector can write a local binding as `x-bat-model-connection` in its new Claude-format definition. Exported files omit this field. When editing an existing Claude source, remove that binding and use an omitted or inherited model to restore chat selection. Existing Copilot and Codex profiles retain the model setting from their native files.

| Destination | Project file | Transfer behavior |
| --- | --- | --- |
| Claude Code | `.claude/agents/<id>.md` | Exports YAML frontmatter and a Markdown prompt with explicit native tools. Claude preloads selected Skills and the native `Skill` tool can discover additional Skills in that host. |
| Codex | `.codex/agents/<id>.toml` | Exports the native name, description, developer instructions and supported feature reductions. The parent Codex session controls the sandbox and effective tools and Skills. Configure it to match the intended access before use. |
| Copilot Markdown | `.github/agent.md` for Agent Lab or `.github/agents/<id>.md` for a named GitHub role | **Export file** downloads `agent.md`. Use it directly in the Agent Lab project’s `.github/` folder. To share several roles in GitHub, give each download its own filename under `.github/agents/`. An alias is emitted when the Agent Lab role grants its full tool group. |

Third-party Codex TOML imports default to workspace reads. An explicit `sandbox_mode = "workspace-write"` narrows to Agent Lab’s workspace read and edit tools. A `read-only` declaration forces read-only operation. Agent Lab’s own Codex downloads include a TOML comment carrying the portable tool list for re-import. Native Codex ignores this comment. Reasoning and verbosity preferences use the Agent Lab connection defaults and produce a preview note. Unsupported native security or Skill configuration requires an adaptation before import.

Copilot file imports use the source filename for the portable id, or normalize a provided display name when the file is pasted. Agent Lab maps supported read, search, edit, execute and web aliases. The native Copilot web alias also grants fetching, so Agent Lab omits that alias when exporting a search-only capability. A downloaded profile contains its portable instructions. Team receipts, delegation, approval state and other Agent Lab-only tools belong to the Agent Lab runtime. Read the export notes and configure model availability and native Skills in the destination host.

The native file specifications describe the host-specific settings and inheritance. [Claude Code subagents](https://code.claude.com/docs/en/sub-agents) · [Codex custom agents](https://developers.openai.com/codex/subagents/) · [GitHub Copilot custom agents](https://docs.github.com/en/copilot/reference/custom-agents-configuration) · [VS Code custom agents](https://code.visualstudio.com/docs/agent-customization/custom-agents)

## Local API

Use the workbench’s existing same-origin token for these endpoints.

| Operation | Request |
| --- | --- |
| List agents and discovery warnings | `GET /api/agents` |
| Inspect a role and its bindings | `GET /api/agents/{id}` |
| Read active source, native format, write destination and SHA256 | `GET /api/agents/{id}/source?workspace=...` |
| Preview an edit to that source | `POST /api/agents/{id}/source/preview` |
| Save an edit at the same path | `POST /api/agents/{id}/source` |
| Preview a new definition or import | `POST /api/agents/preview` |
| Register a definition | `POST /api/agents/save` |
| Export native source and compatibility notes | `GET /api/agents/{id}/export?format=claude\|codex\|copilot` |

New-definition preview and save accept `content`, `format`, optional `filename`, `model_id` and `workspace`. A preview can also include `target_format` for a native export and compatibility notes. Source edits take `content`, `workspace`, `source_path` and `expected_sha256` from the opened source. The empty hash on a packaged built-in permits creation of its first private override. A stale edit returns HTTP 409.

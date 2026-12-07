# Working on Agent Lab

Use this guide when changing the Agent Lab repository. Start with the user's requested outcome and the applicable instructions in the destination checkout. The [README](README.md) covers everyday use.

Use **Agent Lab** (two words) as the product name in documentation, release notes and handoffs. Copy technical identifiers exactly as shipped, including the `bat-agent` package and `BAT_` environment variables.

Use English for Agent Lab UI, agent instructions and replies, Skills, fixtures, reports and other deliverables. Preserve source quotations and technical identifiers in their original form.

## Find the implementation

| If the change concerns | Start here |
| --- | --- |
| Chat Completions, tool calls, model settings | `agent_harness/runtime/model.py`, `agent_harness/runtime/context.py`, `agent_harness/config.py`. For NVIDIA, read the [Nemotron contract](docs/nemotron-compatibility.md). |
| Tool definitions, approvals or process execution | `agent_harness/runtime/tools.py`, `turn.py`, `manager.py` and `processes.py` in the same directory. The runtime owns approval decisions. |
| API, conversation storage or UI | `agent_harness/server.py`, `agent_harness/store.py`, `agent_harness/static/`. Editor and Markdown bundle sources live in `web/`. |
| Themes, workbench layout and team activity | `agent_harness/static/layout.js`, `chat-layout.css` and `teams.js` in the same directory. Use the [layout and team browser checks](docs/development.md#browser-smoke-check) for these controls. |
| MCP access and hosted sign-in | [MCP settings](docs/mcp.md), [browser sign-in](docs/mcp-oauth.md) and the MCP client, connections and routes in `agent_harness/`. External writes require a per-call approval. |
| Workspace and turn changes | [Workspace navigation](docs/workspace-navigation.md), [per-turn receipts](docs/turn-changes.md) and `agent_harness/runtime/change_receipts.py`. |
| Agent definitions, model bindings and role capabilities | `agent_harness/agent_profiles.py`, `agent_formats.py`, `agent_tools.py` and [agent profiles](docs/agent-profiles.md). |
| Conversational context, role instructions or slash commands | `agent_harness/prompts/`, `runtime/context.py` inside `agent_harness/`, `agent_harness/chat_commands.py`, and [the context audit](docs/context-audit.md). |
| Delegation, approvals, review and release evidence | `agent_harness/teams.py`, `team_tools.py`, `team_revision.py` and [agent teams](docs/agent-teams.md). |
| Git review and GitHub issue intake | `agent_harness/git_workflow.py`, `source_control.py` and `issue_handoff.py`. Document the workspace, branch, exact reviewed commit and readback for a remote change. |
| Browser Use and native Computer Use availability | `agent_harness/operational_browser.py` and `browser_apps.py`. The built-in driver operates an authorized Edge page in one conversation. The desktop status endpoint reports native driver availability. Keep the Testing Agent's synthetic workflow separate. |
| Persistent delivery goals and context handoff | [Goals](docs/goals.md), [release configuration and receipts](docs/goal-delivery.md), and [context compaction](docs/context-compaction.md). |
| Document extraction, learned sources and request audits | `agent_harness/runtime/documents.py`, `agent_harness/request_knowledge.py`, `request_tools.py` and `request_routes.py` in that package. [Document and checklist contract](docs/request-checklists.md). |
| Coding evaluation | `scripts/evaluation/offline_eval.py` and [offline evaluation](docs/offline-evaluation.md). |
| Source updates and releases | [Existing environment](docs/existing-environment.md), [development and release workflow](docs/development.md), [Copilot setup](COPILOT_SETUP.md). |

## Make and verify a change

1. Check the active workspace and `git status --short --branch`. Read relevant files and nearby tests. Preserve unrelated edits. For Agent Lab's file tools, use the SHA256 from the latest read when changing an existing file.
2. Use the project's existing approved Python 3.11+ interpreter. Keep its environment in place. From the checkout root, run the following in PowerShell, using the full interpreter path for both commands.

   ```powershell
   $BatPython = Read-Host "Full path to the existing approved python.exe"
   & $BatPython scripts/check_environment.py
   & $BatPython -m pytest -q
   ```

   Check that the environment report says `"ok": true`. For a targeted change, run the relevant test module first. For workbench UI changes, also run the [browser smoke check](docs/development.md#browser-smoke-check).
3. Use disposable workspace data for tests. Keep credentials, real configuration, conversations and private Skills out of diffs and reports. Keep public documentation and UI text in English.
4. Report the changed paths, the commands that actually ran, their results, and what still needs a live endpoint or user review. A mock tool round trip and a successful live model request establish different things.

## Porting Agent Lab to another repository

For a source migration, locate the extracted package in the destination repository by its `LOCAL-PACKAGE.json`. Use its ordered stages and numbered patches to merge the applicable changes into the current working tree. Include all required code, prompts, shared definitions and Skill resources, UI assets, templates, dependency declarations and tests. Resolve imports, launch commands and resource paths from the destination checkout. Preserve existing edits, local configuration, secrets and runtime data.

Ship the profile framework, shared defaults and fictional test fixtures. Treat each operator's own agent files, prompt overrides and private Skills as local data. Exercise automatic workspace discovery and in-place editing with disposable files. The operator decides which definitions to commit and share.

Leave the merged files unstaged for the operator's review. Do not commit, stash or create a backup. Check the affected files for conflicts and syntax errors, repair them, then run focused technical checks and verify startup and health from the current checkout. The operator handles live application and business acceptance. Follow the [offline migration instructions](COPILOT_SETUP.md#update-an-existing-checkout).

## Publishing code and prompts

Use fictional values and repository-relative paths in public code, tests, examples, screenshots and instructions. Review Git authorship, commit messages and tag annotations before publishing. Keep identifying details, real workflows and machine settings in a private handoff outside every repository. Refer to credentials through environment variables or a local secret store.

Publish the cumulative migration ZIP on the versioned GitHub release. The archive includes the per-stage file list and a reusable English `COPILOT.txt` that uses only local inputs on the receiving computer. Keep the GitHub repository, `bat-agent` package, `agent_harness` entry points, `BAT_` environment variables and `BAT-Agent-migration-v<version>.zip` filename compatible with existing installations. Follow the [release workflow](docs/development.md#release-workflow).

## Edit Agent Lab from a running instance

Select a separate Agent Lab source checkout as the workspace and start a new conversation. In Agent Lab v0.7.3, explicitly ask the assistant to read this file with `read_file`. The runtime does not automatically load repository instructions. Keep the original server running for the editing session and use a separate process to test the candidate. The [local iteration guide](docs/harness-development.md) gives a first task, a prompt to paste, and a proposed Computer Use implementation.

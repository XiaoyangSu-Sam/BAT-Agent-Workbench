# Agent Lab

v0.13.4

Agent Lab is a local workbench for conversations with a general-purpose assistant and specialist agents. Ask General to translate a note, explore an idea or summarize a decision. For project work, give it files, choose a specialist or delegate a task to a team.

**Working on this repository as a coding agent?** Read [AGENTS.md](AGENTS.md) before making changes.

**Setting up or checking Agent Lab for someone?** Follow [README_AGENT.md](README_AGENT.md).

## Get started

From the source folder, check the Python environment you already use for this project.

```powershell
$BatPython = Read-Host "Full path to the project's python.exe"
& $BatPython scripts/check_environment.py
```

When the check reports `"ok": true`, start the workbench.

```powershell
& $BatPython -m agent_harness
```

Open [the local workbench](http://127.0.0.1:8765). Leave the terminal open while you work. Ctrl+C stops the server. For a first installation or a failed dependency check, see [Setup](docs/setup.md). To update an existing installation, see [Updating in place](docs/existing-environment.md).

## Work with a model

Enter your OpenAI-compatible endpoint and any required API key. Choose a model with **Find models** or type its ID. **Test connection** shows the service's available capacity information and the result of a short chat check. Leave the output budget blank for automatic use of the available capacity, then choose **Save & use model**. Extra output checks are optional. You can save multiple connections and switch models from chat. [Reading the results](docs/connections.md#what-the-workbench-can-learn-automatically)

Choose **Open workspace without a model** to browse files, edit code and inspect installed Skills. To try a coding task once connected, ask: “Read this script, explain what it does, and run its tests.” The activity panel shows tool calls and their results. You choose when the agent needs approval to edit or execute.

## Work with agents

After a tool failure, General or an explicit Skill can inspect the problem and try another permitted route. When the task needs an operator decision, the Workbench keeps the question in the chat. Reply there to continue the original task. [Chat and approvals](docs/user-guide.md)

Start with **General**. Click its name below the composer or type `/agent` to open the chooser. Choose another agent to start a separate conversation. To keep the current transcript and use Coding on the next turn, send `/agent coding` in an idle standalone chat. Send `/agent status` to see the active role. Ask General to create a specialist in plain language or use `/create agent`. Import YAML under **Agents** or send `/agent bind <skill>` from a personal role to bind an installed Skill for on-demand use. [Chat and terminal commands](docs/agent-commands.md)

Open **Teams** to set up a team. Expand it under **Team chats** and select a member to read their conversation. Select the team's name to see Coordination, or open **Team queue** in the header for Assignments and task details. The board records approvals, decisions, test evidence and the local release draft. [Team workflow](docs/agent-teams.md)

Choose **Testing Agent** to exercise a local test application and download its observed results. [Browser testing](docs/browser-testing.md)

Open the project folder that contains your agent files. For example, Agent Lab reads a project's `.github/agent.md` alongside its Claude Code and Codex roles. Select a role and choose **Inspect agent** to see its source, tools and Skill scope. Save a local edit to the original file, then send a message to use the updated instructions. Agent Lab creates new roles under the selected workspace's `.claude/agents/`. You decide which files to commit and share. [Local agent files and examples](docs/agent-profiles.md)

Type `/` in a chat to see commands for its active role. Use `/create skill` or `/create agent` followed by the outcome you want. `/plan` and `/review` give one turn read-only tools. Select a suggestion with Tab or Enter and send the text when ready. Installed and bundled Skills appear alongside these commands.

## Organize chats and prepare requests

Select a workspace and open **Files** to browse its directory tree. Chat file tools and local commands use that workspace. Completed turns show the observed file changes, including paths, line counts and diff previews. [Workspace navigation](docs/workspace-navigation.md) · [Turn changes](docs/turn-changes.md)

Open **Source control** to review Git changes and bring a GitHub issue into a team. For **Browser Use**, ask in chat to open a local web app or an approved HTTPS page. Agent Lab opens a dedicated visible Edge window and returns the observed result to the conversation. [Git and GitHub issues](docs/user-guide.md#git-and-github-issues) · [Browser Use](docs/user-guide.md#browser-use)

Under **Tools** in the sidebar, open **MCP servers** to connect GitHub, Atlassian Jira and Confluence, or a custom remote MCP server. Discover available tools and choose which ones the role may use. External writes require approval for each call. [MCP setup](docs/mcp.md) · [Browser sign-in](docs/mcp-oauth.md)

Use **+ Create** under **Chat projects** in the sidebar to group conversations. Move an existing chat from its menu or open a new chat with that project selected. Each chat keeps its own history.

Open **Agents**, choose **Request Writer**, then select **Request checklists** to preview and learn workspace documents (Word, PDF, CSV or Excel). Choose **Draft a request**, describe what you need, then open **Audit** for an independent check against the learned documents. **Download** saves a readable HTML checklist with the requirements, your answers, source locations and outstanding items. [Prepare a request](docs/request-checklists.md)

## Pursue a delivery goal

Send `/goal` followed by the outcome and how to check it. Agent Lab keeps working through development, verification, the project's deployment and a post-deployment health check. Use `/goal --local` to finish at local verification. Long chats can continue with a compact working context while the full transcript stays available. [Using goals](docs/goals.md) · [Configure delivery](docs/goal-delivery.md)

## Guides

- [Apply the cumulative v0.13.4 migration ZIP with Copilot](docs/updates/v0.13.4.md)
- [Workspace, MCP and agent implementation plan](docs/implementation-plan-v0.11.md)
- [Understand General, role prompts and the context audit](docs/context-audit.md)
- [Browse the bundled Skills, upstream sources and licenses](docs/bundled-skills.md)
- [Customize the English role and shared prompts](docs/role-prompts.md)
- [Create, configure and export specialist agents](docs/agent-profiles.md)
- [Delegate work and prepare a release candidate](docs/agent-teams.md)
- [Transfer the three v0.8.0 milestones to an existing installation](docs/updates/v0.8.0.md)
- [Measure Agent Lab and VS Code Copilot with the offline coding benchmark](docs/offline-evaluation.md)
- [Apply a numbered text update using the existing Python](docs/text-updates.md)
- [Using chat, files and approvals](docs/user-guide.md)
- [Enable web search and get source links in chat](docs/web-search.md)
- [Import Skills from a Git repository, ZIP or folder](docs/skills.md#import-skill-folders)
- [Diagnosing a connection](docs/connections.md)
- [Run local project code on JupyterHub](docs/jupyterhub.md)
- [Update a customized installation with the v0.7.7 feature patch](docs/updates/v0.7.7.md)
- [Security](SECURITY.md) and [changelog](CHANGELOG.md)

Agent Lab is a single-user application. Scripts you approve run with your account's permissions.

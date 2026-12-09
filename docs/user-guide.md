# Agent Lab user guide

## Explore before connecting

On the connection page choose **Open workspace without a model** to browse files, edit code and explore registered Skills. The preview opens without contacting a model. Choose **Connect a model to chat** when you are ready to connect. Your unsent prompt stays in the workspace. Reload preserves this choice for the current browser session.

Agent Lab opens in light mode. Choose **Dark mode** or **Light mode** at the top right of either screen. The browser remembers your choice, and the file editor switches appearance with the rest of the workspace.

## Persistent goals

Send `/goal` followed by the intended outcome to pursue verification, deployment and post-deployment checks. `/goal --local` ends at verified local acceptance. The goal panel lets you pause and resume, and the context gauge records automatic compaction in long conversations. [Using goals](goals.md)

## Your workspace

Select the workspace folder in the sidebar to choose the working directory for every tab. The agent reads and edits files and launches local processes there. Reopen a folder to see its chats. [Choose a directory and navigate Files](workspace-navigation.md)

Use the top-left button to open the conversation sidebar. Choose **+ Create** under **Chat projects** to create a group. Choose a project before starting a new chat, or open the menu beside an existing chat and select **Move**. Search history using **All conversations** or select **Ungrouped** to find chats outside a project. Each conversation keeps its own messages and role.

Click Files to open the right coding pane. Choose a file from its explorer or use New file. Drag the vertical divider to resize the pane or the horizontal grip under **Workspace files** to give folders more room. Use Expand to give it the full main area, and Split view to return. Close coding space hides the pane completely and keeps unsaved drafts in memory. Reloading the page does not preserve unsaved drafts. Tool reads and newly created files do not automatically open the editor or interrupt chat. On a narrow screen, the coding pane covers the main area until closed.

Drag the right edge of the conversation sidebar to change its width. The top grip of the writing area changes its height. The grip on its right edge changes the width of both messages and the composer. Sizes are saved in this browser. Focus a grip and use the arrow keys for smaller adjustments, or double-click it or press Enter to restore its default.

**Skills** opens registered Skills in a side panel. Once a task starts, expand **Task output & changes** above the message field to see output, changes and events.

The editor supports tabs, syntax highlighting, line numbers, folding, search, undo and Ctrl+S. A dot means unsaved changes. Editable files must be UTF-8 text and at most 1 MB. Word, PDF and Excel files open a read-only document preview. Open **Agents**, choose **Request Writer** and select **Request checklists** to preview CSV content or learn a document for future requests. [Prepare and audit a checklist](request-checklists.md) Binary/protected files are rejected. If the file changed on disk, the app preserves your draft and reports a conflict. Reload from disk explicitly discards that draft after confirmation.

An unsent chat message stays with its conversation when you switch chats. Refreshing the same browser tab restores the draft. A new conversation also keeps its unsent message for the selected workspace and chat project. A successful submission clears the submitted text. A failed submission leaves the draft available to retry. Closing the browser tab ends its draft storage session.

The composer starts at the bottom and grows upward as you type. **Team chats** groups member conversations under their teams. Expand a team to open a member, or select the team name to see **Coordination**. Open **Team queue** in the header for **Assignments**, select a task to see its timeline, and use **Back to conversation** to return to your draft.

When an agent needs a decision, its reply shows the question and any answer choices it supplied. Select a choice or write your own answer, then choose **Send answer** to continue the task. **Decide later** keeps the question open. In a team, **Answer in chat** takes you back to the member who asked. The answered question stays in the conversation. **Send a correction** starts an editable follow-up. When an agent suggests another question, selecting it fills the composer so you can edit it before sending.

## Git and GitHub issues

Open **Source control** from the workspace sidebar. **Repository** shows the current branch, changes under the selected folder, recent commits, local branches and remotes. Use **Diff** to switch between staged and working tree changes. Ahead and behind counts use the local tracking ref. Inspection uses local Git objects and disables external content filters.

**GitHub Issues** loads the open and closed issues from the workspace's `origin`. Select an issue to open its description and comments immediately, or enter a full URL or number such as `#42` in the manual lookup. Choose **Back to issues** to return to the list. In a normal local chat, paste the Issue URL, ask “What is issue #42?”, or ask “What is this issue?” after opening one in the current workspace. The Harness reads the requested Issue and Activity shows the source it used or the observed access blocker.

For private repositories on GitHub.com, Agent Lab uses `GH_TOKEN` or `GITHUB_TOKEN` if configured. Otherwise it tries the installed GitHub CLI sign-in and the Git credential helper from the user's or system's Git configuration for a matching HTTPS origin. The account needs permission to read Issues and any required organization SSO authorization. Public GitHub.com issues can also be read anonymously. Use GitHub CLI to sign in to a GitHub Enterprise Server.

Review selected paths before staging, committing or switching branches. **Fetch** refreshes the local tracking information. A pull uses fast-forward updates. A push preview shows the feature branch and commits it would send. Refresh a stale preview after the ref or selected changes move. A successful push reports the actual remote commit. Use the same Git review tools in a local coding chat.

Choose a workspace team in the issue detail and select **Hand off to Team** to save the task. Reopen the same issue to update the source on that task. From the team board, use the cited Planner draft, approve the plan and start Coding. Older tasks that were linked to a conversation can still be opened from it.

<a id="computer-use"></a>

## Browser Use

The built-in Browser Use backend controls web content in a conversation's Edge session. The model receives `browser_use_open` and the applicable `browser_use_observe`, `browser_use_act`, `browser_use_wait` and `browser_use_download` tools. Its session API is `/api/sessions/{id}/browser-use`, with `/takeover`, `/resume` and `/stop` actions. The original `/computer-use` path and `computer_*` calls continue to reach the same browser backend. Stored grants and Activity receipt IDs retain their original names.

Native Computer Use would control operating-system windows and dialogs. A client can query `GET /api/sessions/{id}/desktop-use` to check the built-in backend. It currently reports `available: false` with reason `desktop_driver_unavailable`. When a web workflow reaches a native window, complete that step manually and send its visible result in the same chat.

In a local conversation, ask the agent to open a configured local app or provide the exact URL of an approved page. Approve the browser request in the tool card. For local apps and other managed pages, Agent Lab opens or reuses a dedicated visible Edge session. Use **Take control** for a manual step or **Stop browser** to close that managed session.

Ask for a specific visible result. For a localhost query, identify the query or filter, the result to verify, and a new workspace-relative filename if you want an export. Approve the shown browser actions. The agent can observe a changed result and save the requested file in the initiating workspace. On an authorized HTTPS site, open the known item in Edge and ask for the visible title and link.

For Jira, paste the issue URL and ask what the ticket is about or request a specific field, such as its status. Agent Lab verifies the requested content and provides the ticket link. For Confluence, paste the page URL and name the heading whose passage you need. If access is denied or the item is missing, the agent reports what Edge displays.

If either read needs sign-in, the original chat shows a waiting question. Finish the manual step in Edge, then reply **proceed** or select **Return to Agent**. Agent Lab reopens the requested item if sign-in lands on a dashboard. The service checks when the task window returns to the approved site while the model waits. You can leave and reopen the chat. If the browser window or service has closed, the question remains and the chat offers to open the requested page again. Select **Stop task** to cancel the pending read.

### Use a signed-in Edge work profile

On Windows, **Open in Edge** opens an HTTPS Jira ticket or Confluence page in a normal Edge window. Edge chooses the profile it normally uses for external links, including a primary work profile configured by your organization. If you have multiple profiles, use Edge's profile setting for external links, or set `work_edge_profile` in `config/execution.yaml` to the last folder name shown under **Profile path** in `edge://version`, for example `Profile 2`. Restart Agent Lab after changing its configuration. [Edge profile policy](https://learn.microsoft.com/en-us/deployedge/microsoft-edge-policies/edgedefaultprofileenabled)

The selected profile carries its existing site sessions and normal SSO behavior into the new window. Complete any sign-in Edge requests on the site. Agent Lab uses Windows accessibility to read the requested page in that window. Run Agent Lab in the same interactive Windows desktop session as Edge. For Confluence, provide the full page link and the heading to read. **Release Edge window** ends the Agent Lab connection and leaves Edge open. [Microsoft Edge accessibility](https://learn.microsoft.com/en-us/microsoft-edge/accessibility/)

Agent Lab uses the Playwright package in its existing Python environment and the installed Microsoft Edge browser. To let the agent open a local app by name, copy `config/browser_apps.yaml.example` to `config/browser_apps.yaml` and enter the app's name, existing working directory, loopback URL and Python launch arguments. Add `python` for an app-specific approved interpreter. Paths are absolute or relative to the Agent Lab checkout. Agent Lab uses the app's configured URL if it is already running and starts it from the preset when needed. The app keeps its own configuration and credentials.

If Playwright fails to import in an ordinary local chat, an agent with workspace read and command permissions checks the app preset, readable launch scripts and accessible Skills for an existing Python interpreter. Review the executable and original page in the approval card. Approving runs the browser worker under that interpreter for this session. A Windows launcher can supply a quoted absolute Python path. A simple `uv run` launcher can identify an existing adjacent project environment. Launch scripts are read as text.

When those candidates are exhausted and the service runs in a virtual environment, the chat can offer to install the browser extra's Playwright requirement there using that Python's pip configuration. The card identifies the package, interpreter and page. Approve once to install and retry the original task, or decline to stop. An environment managed outside Agent Lab can still supply its approved Python through `config/execution.yaml`. The operator completes any required browser sign-in in the dedicated window.

## Where chats are saved

Agent Lab stores the transcript in `.harness/runs.sqlite3` under the Agent Lab startup root. The default root is the directory where you start `python -m agent_harness`. An explicit `--root` selects a different root. Changing the folder in the workbench changes the workspace for file tools. It does not relocate this database. The database also holds run events, projects, learned reference passages and request checklists. Stop Agent Lab and back up the entire `.harness/` directory together with its SQLite sidecar files. Keep that backup private.

## Conversation

Click the agent name beneath the composer or type `/agent` to open the chooser. Pick another specialist to start a separate conversation. To carry the existing transcript into the next turn with a different agent, send the full command, such as `/agent coding`, in an idle standalone chat. The indicator beside Send shows the active agent's run state. When you reopen the chat, replies with a recorded agent show who handled that turn. [Chat and terminal commands](agent-commands.md)

Choose **Inspect agent** beside the name to see its local definition, tools and Skills. Workspace agents appear alongside built-in roles. For example, open the folder containing `.github/agents/` to see its Copilot roles. Save an edit and send the next message to use the updated instructions. [Find and edit an agent](agent-profiles.md)

Type a question or task, then Send or Ctrl+Enter. Examples:

- Explain the current project before changing it.
- Read the current file, fix the bug and run the relevant checks.
- Create a reusable Skill with a Python script that processes this input.

**Current file** starts unchecked for each chat. Select it to include the open file’s path in your message. The model may request the saved content if its tools allow it. The Skills panel attaches a Skill name as a chat reference. A slash Skill command loads the selected instructions for this turn. Type `/` for the current role's commands, or start with `/plan` or `/review` for a read-only turn. Send `/create skill` or `/create agent` with the outcome you want to create a reusable workflow or a new specialist.

Save open edits before starting a task that can change files. For a `/plan`, `/review` or chat-only turn, you can keep a draft open. File tools see the last saved version. While a task is running the editor is read-only. Independent conversations can read concurrently. Agent Lab serializes file writes and process execution in the workspace. Stop cancels the task and attempts to terminate its subprocess tree. File changes already made remain.

During a task, use **Current task** to send a correction to the active agent. Activity shows it queued and then applied to a model request. A correction expires any pending approval and prompts the agent to reconsider operations that have yet to start. Operations already completed keep their receipts. Choose **After success** to start a new turn when the current task succeeds. On a failed or stopped task, queued follow-ups are available as drafts. For a running goal, use **After success** or **Stop**. Start a new conversation for an unrelated job that needs its own history.

Use the model dropdown for a saved, usable connection. Use New conversation to start with fresh context. History is local and survives page reload and server restart. An interrupted task is marked interrupted on restart, never automatically replayed.

When a tool fails during an ordinary chat task, Agent Lab can check a prerequisite or try another available tool within the current permissions. For example, if a file has moved, it can list the directory and read the file at its new path. **Needs your input** keeps the question in the conversation. Reply there with the missing information or approval details. Protected actions still use the normal approval prompt. **Blocked** records the unresolved problem. Messages queued for **After success** stay available as drafts in either case.

For work that needs a verified result, the model can record the expected outcome and its completion conditions. The harness gives it the original request and receipts from actual tool results, including failures and actions that only opened or prepared a source. The model chooses the next step and identifies the evidence that supports the finished result. When an operator step is required, the waiting chat retains the recorded goal. **Task output & changes** shows when the task's evidence was checked.

In the Conversations sidebar, open the ▾ beside a standalone chat, choose **Delete** and confirm its title. This removes the conversation, its run activity, saved goal and context summary. Workspace files and deployment receipts are kept. For a team member, **Clear** removes its chat history from the sidebar. The member and shared board records stay available in Teams. Sending the member a new message starts fresh history. Stop related runs, pause an active goal and disconnect an attached JupyterHub kernel before clearing that chat.

### Adding information to a session

In ordinary chat, the agent can ask for a missing fact before taking action or after checking a failed operation. The question and original task are saved in the conversation. Reply in the same chat to continue. A reply can correct the task. A protected tool still uses its normal approval prompt.

Select **View earlier activity** on an answered question to inspect the tool calls and results that led to it. The **Activity** tab groups these records under **Before your reply** and shows the resumed run's events below. You can reopen the saved chat and inspect the same records.

Workbench clients can read `pending_input` from `GET /api/sessions/{session_id}`. A waiting question includes its originating `run_id`, the `objective` and the `question`. An idle or active chat with no pending question returns null. To submit information, use the existing local API authentication and send `POST /api/sessions/{session_id}/input` with a stable `message_id` and `content`.

| When the information arrives | What the client sends | Result |
| --- | --- | --- |
| Before starting an ordinary task | Omit `run_id`. | Saves a user note in this session. The next model request can use it. Saving alone starts no model call. |
| During an ordinary run | Include the active `run_id`. | Queues the information for the next safe step of that run. A superseded tool approval must be requested again. |
| While waiting for an answer | Include `pending_input.run_id`. | Saves the answer and starts a continuation in the same session. The response includes the continuation's `run_id`. A service restart preserves the pending question. |

Retry a submission with the same target, message ID and content to obtain its receipt. Refresh the session after a conflict with a stale question. Follow `input_requested` and `needs_input` in run activity, and poll the returned continuation for its result. The regular chat composer also accepts an ordinary reply. Explicitly targeting a question lets a client submit arbitrary text such as a path beginning with a slash.

## Product feedback

Send `/feedback` in the chat where the problem occurred to use the preceding task wording. Add a description after the command to report a new problem. Include what you expected, what you observed and how to repeat it. For a missing reminder, identify the event that should trigger it and the person who should receive it.

The draft records the original wording, category, expected behavior, observed evidence and a retry prompt. Use **Download issue draft** to save the English Markdown for review. After an upgrade, reopen the same chat with its original agent and choose **Use retry prompt** to edit or send the example again. The draft stays in your local chat until you share it.

## Team activity

To start a team in General, type your request in the ordinary composer or dictate it there with your operating system. For example, enter “Create a team to draft a one-page field guide from the workspace README. Have a second member review it, revise it if needed, and return the final text here.” Include the outcome you want the reviewer to check. Use **Open team** in the original chat to inspect its assignments and reviews, including after reopening the chat.

While a team works, the header shows who is running or waiting for approval, even when you are in another conversation. Select the indicator to open the team board. The progress bar counts completed tasks against all recorded team tasks. Open an active member’s chat to read its output or act on an approval. [Work with teams](agent-teams.md)

## Responses and model reasoning

Answers use paragraphs, headings, lists, tables and code blocks. Copy copies a code block as text; it does not run the code. HTML is sanitized, remote images are not loaded, and links are limited to HTTP(S) and mailto.

**Reasoning** shows a collapsed panel when the endpoint returns a separate `reasoning_content` or `reasoning` string. Select the heading to open that response's reasoning. If the endpoint omits this information, the app says so. Reasoning is stored locally with the conversation and can be present in exported activity.

This release sends asynchronous tasks and polls ordered events approximately every 700 ms. You can use the page while waiting. Each complete model reply is displayed after it arrives; there is no token streaming. Reasoning likewise appears after the complete reply.

Each model call shows **Thinking · seconds** while pending and **Model time · seconds** when the reply arrives. The saved time remains after reload. This is measured request time, including network, service queue/generation and retries; tools and approval waits are excluded. The service does not report its internal reasoning time separately. Failed or stopped requests are labelled accordingly. Older conversations without recorded timing do not receive invented values.

## Communication status

- Sending: submitting a request to the model.
- Request sent; waiting for the server: the request body was sent. This does not prove the model is actively generating; the service may queue or load a model.
- Response headers/body received: data arrived from the service.
- A named tool: reading, writing or running a local operation.
- Waiting for your approval: no protected operation starts until you approve.
- Ready / Failed / Stopped: the current task’s outcome.

Fast transitions may appear together in one polling batch. Activity retains their ordered record. The header shows the selected connection's last check. Green means a valid model reply arrived. Red means the last request or check failed. Click the status to check again. The visible idle workbench rechecks roughly every two minutes.

In **Task output & changes → Activity**, a tool request, its start and its returned result have separate entries. Expand one for its recorded details. When a tool fails, the following entries show the actual next attempt and its outcome. If a fact is missing, answer the question in the same chat to continue the interrupted task.

## Context circle

Click the circle near the composer for details.

When the endpoint reports input and output token usage and the model’s context capacity is known, the ring shows the last request’s input + output divided by capacity. Capacity comes from a confirmed setting or supported model-list metadata. This is not cumulative cost or billing usage.

When token counts or model capacity are unavailable, **Local** identifies the measured character usage against the local request limit. The ring starts gray before the first request for the selected connection. It fills green below 70%, yellow from 70%, and red from 90%.

Starting a new conversation reduces carried history. A configured local input limit stops an oversized task with an explicit error.

## Approvals, output and history

Choose the approval mode beside the model’s connection-test button below the composer. Hover over or focus the **!** for an explanation of the selected policy.

- **Ask for approval** asks before each agent file write and execution. Approve once applies to the pending operation.
- **Ask before running** lets the agent edit files through its file tools and asks before Python, commands or notebooks. At an execution prompt, Allow all for this conversation grants subsequent execution for this chat, across reloads and restarts.
- **Full access** allows agent edits and execution in this conversation without approval prompts. File and process rules still apply.

A selection overrides the project default for that conversation and clears any prior Allow all grant. The controls beside the model show when a grant is active. Require approval again removes the grant and returns to the selected policy. New conversations start with the project default. Decline stops the current run, and Stop cancels a running task.

After each new turn, look below the reply for the workspace path and the files added, modified or deleted. Expand a file to see the text diff. The card remains with the turn when you reopen the conversation. Local command changes are observed in the same workspace. [File change receipts](turn-changes.md)

Expand a tool card in the conversation to inspect its arguments and result. Completed and failed calls stay with the original turn when you reopen the chat. Expand **Task output & changes** for stdout, stderr and exit codes. **Changes** shows file diffs. **Activity** shows request phases, tool parameters and results, errors and usage. **Export activity** downloads the selected run’s events as `Agentlab-run-<run-id>.json`. It may contain source code, business data and model reasoning.

File path guards are not an operating-system sandbox. Approved programs run with the current user’s permissions. See SECURITY.md for the exact boundaries.

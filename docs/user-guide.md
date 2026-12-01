# BAT Agent Lab user guide

## Explore before connecting

On the connection page choose **Open workspace without a model**. Files, editing, folder selection and registered Skills are available immediately. The page clearly shows that no model is connected. Connect to chat opens settings later without discarding an unsent prompt. Reload preserves this choice for the current browser session. This is not fake/demo mode and makes no model requests.

## Persistent goals

Send `/goal` followed by the intended outcome to pursue verification, deployment and post-deployment checks. `/goal --local` ends at verified local acceptance. The goal panel lets you pause and resume, and the context gauge records automatic compaction in long conversations. [Using goals](goals.md)

## Your workspace

**Change folder** selects the working directory for every tab. The agent reads, edits and launches local processes from that directory. Each chat stays attached to its original workspace. [Choose a directory and navigate the Files pane](workspace-navigation.md)

The left sidebar shows the current workspace and searchable conversation history. Chat uses the main area. The top-left menu toggles the sidebar. Change folder opens one filesystem workspace at a time. Within it, choose **Create project** in the sidebar and give the group a name. Choose a project before starting a new chat, or use a chat's **Move** action to file an existing conversation. **All conversations** and **Ungrouped** help find older chats. Project membership only organizes the list. Each conversation keeps its own messages and role.

Click Files to open the right coding pane. Choose a file from its explorer or use New file. Drag the divider to resize the pane, use Expand to give it the full main area, and Split view to return. Close coding space hides the pane completely and keeps unsaved drafts in memory. Reloading the page does not preserve unsaved drafts. Tool reads and newly created files do not automatically open the editor or interrupt chat. On a narrow screen, the coding pane covers the main area until closed.

Skills opens registered Skills in a side panel. Activity and output below chat is collapsed by default; expand it for results, changes and events.

The editor supports tabs, syntax highlighting, line numbers, folding, search, undo and Ctrl+S. A dot means unsaved changes. Editable files must be UTF-8 text and at most 1 MB. Word, PDF and Excel files open a read-only document preview. Use **Request checklists** to preview CSV content or learn a document for future requests. [Prepare and audit a checklist](request-checklists.md) Binary/protected files are rejected. If the file changed on disk, the app preserves your draft and reports a conflict. Reload from disk explicitly discards that draft after confirmation.

## Where chats are saved

BAT stores the transcript in `.harness/runs.sqlite3` under the BAT startup root. The default root is the directory where you start `python -m agent_harness`. An explicit `--root` selects a different root. Changing the folder in the workbench changes the workspace for file tools. It does not relocate this database. The database also holds run events, projects, learned reference passages and request checklists. Stop BAT and back up the entire `.harness/` directory together with its SQLite sidecar files. Keep that backup private.

## Conversation

Open **New chat**, choose a role and select **Inspect agent** to see its local definition, configured tools and Skills. Compatible agents already in the open workspace appear alongside built-in roles. For example, open the folder containing `.github/agents/` to see its Copilot roles. Save an edit and send the next message to use the updated instructions. [Find and edit an agent](agent-profiles.md)

Type a question or task, then Send or Ctrl+Enter. Examples:

- Explain the current project before changing it.
- Read the current file, fix the bug and run the relevant checks.
- Create a reusable Skill with a Python script that processes this input.

Current file adds its path to the message. The model may request the saved content if its tools allow it. The Skills panel attaches a Skill name as a chat reference. A slash Skill command loads the selected instructions for this turn. Type `/` for the current role's commands, or start with `/plan` or `/review` for a read-only turn. Send `/create skill` or `/create agent` with the outcome you want to create a reusable workflow or a new specialist.

Save open edits before starting a task that can change files. For a `/plan`, `/review` or chat-only turn, you can keep a draft open. File tools see the last saved version. While a task is running the editor is read-only. Independent conversations can read concurrently. BAT serializes file writes and process execution in the workspace. Stop cancels the task and attempts to terminate its subprocess tree. File changes already made remain.

Use the model dropdown for a saved, usable connection. Use New conversation to start with fresh context. History is local and survives page reload and server restart. An interrupted task is marked interrupted on restart, never automatically replayed.

In the Conversations sidebar, choose **Delete** next to a standalone chat and confirm its title. This removes the conversation, its run activity, saved goal and context summary. Workspace files and deployment receipts are kept. For a team member, **Clear** removes its chat history from the sidebar. The member and shared board records stay available in Teams. Sending the member a new message starts fresh history. Stop related runs, pause an active goal and disconnect an attached JupyterHub kernel before clearing that chat.

## Responses and model reasoning

Answers use paragraphs, headings, lists, tables and code blocks. Copy copies a code block as text; it does not run the code. HTML is sanitized, remote images are not loaded, and links are limited to HTTP(S) and mailto.

Show model reasoning is a display preference. It reveals a collapsible panel only when the endpoint returns a separate reasoning_content or reasoning string. It does not enable hidden server features, request private thoughts or invent a trace. If the endpoint omits this information, the app says so. Reasoning is stored locally with the conversation and can be present in exported activity.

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

## Context circle

Click the circle near the composer for details.

When the endpoint reports input and output token usage and the model’s context capacity is known, the ring shows the last request’s input + output divided by capacity. Capacity comes from a confirmed setting or supported model-list metadata. This is not cumulative cost or billing usage.

When token counts or model capacity are unavailable, **Local** identifies the measured character usage against the local request limit. The ring starts gray before the first request for the selected connection. It fills green below 70%, yellow from 70%, and red from 90%.

Starting a new conversation reduces carried history. A configured local input limit stops an oversized task with an explicit error. The compact composer can be resized vertically using its corner handle.

## Approvals, output and history

Choose the approval mode in the footer.

- **Ask for approval** asks before each agent file write and execution. Approve once applies to the pending operation.
- **Approval for me** lets the agent edit files through its file tools and asks before Python, commands or notebooks. At an execution prompt, Allow all for this conversation grants subsequent execution for this chat, across reloads and restarts.
- **Full access** allows agent edits and execution in this conversation without approval prompts. File and process rules still apply.

A selection overrides the project default for that conversation and clears any prior Allow all grant. The sidebar shows when a grant is active. Require approval again removes the grant and returns to the selected policy. New conversations start with the project default. Decline stops the current run, and Stop cancels a running task.

After each new turn, look below the reply for the workspace path and the files added, modified or deleted. Expand a file to see the text diff. The card remains with the turn when you reopen the conversation. Local command changes are observed in the same workspace. [File change receipts](turn-changes.md)

Expand Activity and output to see stdout, stderr, exit codes and tool results. Export downloads the selected run’s event JSON. It may contain source code, business data and model reasoning.

File path guards are not an operating-system sandbox. Approved programs run with the current user’s permissions. See SECURITY.md for the exact boundaries.

# Working directories and the Files pane

Agent Lab uses one active working directory per running service. The **Workspace** card in the sidebar shows its folder name and path. Hover over the card to read a long path in full. The file editor, the agent's ordinary file tools and local processes all start from this directory. A command can specify a working subdirectory inside it. A conversation connected to JupyterHub uses its separately selected remote kernel and folder for execution.

## Choose a working directory

1. Select the **Workspace** card in the sidebar or **Change folder** in the Files pane.
2. Browse the directories on the computer running Agent Lab. Use **Up** to see the parent, **Back** to revisit the previous location, or the drive selector on Windows. You can also enter an absolute path. **Browse path** lists that location's subfolders.
3. Select **Confirm**. Agent Lab saves the chosen path for its next launch, refreshes the Files pane and opens a fresh chat draft. Finish or stop active work before switching.

A directory change applies to every browser tab using that Agent Lab service. Each tab refreshes its conversations and files. Unsaved editor changes and unsent composer text stay in that tab's memory under their original working directory. Switch back in the same tab to recover them. Save file edits before closing or reloading the tab.

## Navigate and edit files

- Open **Files**. The chevron beside a folder expands it in place. Selecting its name opens the folder. Use the path segments, **Up**, and **Back** to navigate.
- **Find a file** searches up to the first 500 files under the displayed directory. Open a subfolder to narrow the search. Ordinary browsing includes empty directories and offers **Show more** for directories with over 200 visible entries.
- Select a file to open it. **New file** starts with the current folder's relative path. **Save** or **Ctrl+S** writes to the current workspace and checks whether the file changed on disk. The editor also accepts **Cmd+S** on macOS.
- Browsing into a child folder changes the Files view. The sidebar continues to show the directory used for agent runs. Choose **Change folder** when you want to make that child the working directory.

## Reopen a conversation

Chats, including ungrouped General chats, belong to the working directory in which they were created. Reopen that folder to see its history, approvals, runs, team conversations and project groups.

On upgrade, Agent Lab uses existing team, chat-project, role or goal ownership to locate old chats. For other chats, it uses the last working directory recorded by a run. Conversations with no recorded folder are assigned once to the directory selected at upgrade. Each conversation keeps its original transcript and run records together.

## Pin an API request to the selected directory

Read `GET /api/workspace/state` with the normal local authentication header. It returns `workspace` and an opaque `workspace_revision`. Pass that revision as `X-BAT-Workspace-Revision` when listing files, saving editor changes, opening a new directory or submitting a run. If the selection changed in the meantime, Agent Lab returns HTTP 409 with `workspace_changed`. Reload the selection and let the operator choose where to apply the action. A stale write must be reviewed before it is resubmitted.

Use `GET /api/workspace/directory?path=src` to list one folder inside the workspace. The response includes its relative path, parent, immediate entries and an optional `next_offset`. For the explicit workspace chooser, `GET /api/workspace/folders?path=<absolute-path>` returns immediate subdirectories on the Agent Lab machine. `POST /api/workspace/open` commits the operator's choice. The browser sends the workspace revision with each workspace operation. Existing clients can use the same header for stale-tab protection.

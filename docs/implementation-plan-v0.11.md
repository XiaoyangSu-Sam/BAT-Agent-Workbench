# BAT Agent Lab v0.11 implementation plan

This release connects external knowledge tools, makes the selected workspace visible throughout a conversation, and lets people change and customize their working agent.

| Milestone | Implementation | Acceptance |
| --- | --- | --- |
| 1. Connect MCP servers | Add GitHub and Atlassian presets and custom Streamable HTTP endpoints. Discover tools from each configured server. Separate read and write permissions, require explicit approval for external changes, and keep credentials out of profiles and exports. | Exercise initialization, tool discovery, Jira and Confluence reads, GitHub reads, approved writes, denied writes and failed authentication with protocol fixtures. Check the official public endpoints separately. |
| 2. Pin the workspace | Bind each chat's file tools and local commands to its workspace. Show the same directory in Files, support folder navigation and provide an explicit action to select a new workspace. | Open two chats in different folders with identically named files. Verify that browsing, editing, command execution and reopening each chat resolve to the correct folder. |
| 3. Show changes after each turn | Observe workspace mutations, including edits made by local commands. Store a bounded per-run summary with paths, change types, text line counts and expandable diffs. Mark coverage limits and keep earlier dirty changes out of the summary. | Test edits, creations, deletions, repeated edits, a failed command that wrote a file, binary data, read-only turns and the transcript after reload. |
| 4. Work with specialist agents | Switch the current chat by command or terminal, keep delegation separate, import role YAML, bind installed Skills to personal roles and refresh the agent selector after a role is saved. | Keep a conversation across a switch, verify the selected role's actual tools and Skills, import a YAML role, and create a new role through General. |
| 5. Deliver the portable update | Ship an English migration guide and a cumulative GitHub download. Merge all runtime assets into the destination repository. | Stage the update on a previous release, commit it in a destination repo, and run tests from a fresh checkout with delivery materials unavailable. |

The destination keeps its own provider settings, credentials, chat history and private workspace agents. A live organizational sign-in and access to private repositories, Jira projects or Confluence spaces require the destination user's own account.

The integration follows the [GitHub MCP server](https://github.com/github/github-mcp-server), [Atlassian Rovo MCP documentation](https://support.atlassian.com/security-and-access-policies/docs/understand-atlassian-mcp-server/) and [MCP authorization specification](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization).

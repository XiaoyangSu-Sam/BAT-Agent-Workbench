# Use an agent in chat or from a terminal

The agent name below the composer shows who will answer the next message. Click it or type `/agent` to open the chooser. Choosing another profile starts a separate conversation. To keep working in an idle standalone chat with a different role, send the complete command, such as `/agent reviewer`, with **Send** or Ctrl+Enter. You can also select the role under **Agents** and choose **Use in this chat**. A team conversation shows its assigned seat.

| Chat command | Effect |
| --- | --- |
| `/agent list` | Lists the available IDs and descriptions in the open working directory. |
| `/agent status` | Shows the active profile and its preloaded Skills. |
| `/agent reviewer` | Selects Reviewer for future turns in this standalone conversation. Send the task in the following message. |
| `/agent use <id>` | Selects an exact ID, including an agent named `list` or `status`. |
| `/skill code-review Check the current changes.` | Includes this Skill's instructions in one turn when the active role permits it. |
| `/agent bind code-review` | Preloads that Skill in the active workspace Claude or YAML profile. Every chat using the profile reads it on its next turn. |
| `/agent unbind code-review` | Removes the Skill from that profile's preload list. |

An in-place switch keeps the conversation ID and its messages. Agent Lab applies the selected profile's instructions, model binding and tool permissions to the next turn and clears any **Allow all for this conversation** execution grant. The new active role persists across reloads. Status and list responses are local workbench controls. Team seats stay assigned to their members. To have General work with another agent while General continues the conversation, ask it to delegate a specific task. [Team conversations and delegation](agent-teams.md)

Finish active runs and outstanding approvals before an in-place switch. Complete or explicitly clear a paused or blocked goal in that conversation before assigning another role. The goal can also continue under its existing role while another chat uses the new agent.

## Create and reuse a personal agent

In General with a tool-enabled connection, send the following request.

```text
/create agent Create a workspace specialist named note-reviewer. It reviews project notes against their sources. Give it Read and Grep, preload code-review, and inherit my model connection.
```

General previews the definition, then saves it under the conversation's write approval policy. After the successful save, `note-reviewer` appears in the workspace agent picker. Send `/agent note-reviewer` in the same chat. You can also open **Agents**, choose the profile, and click **Use in this chat** or **Open chat**.

To customize it later, ask General to update `note-reviewer` and describe the behavior to keep or change. To update only its preloaded Skills, use the bind and unbind commands while that profile is active. An installed Skill or a workspace Skill can be selected by its unique folder ID or name. A Skill with spaces can be given as `/agent bind "Review notes"`. Preloading adds the Skill's instructions to the profile. Its existing tool permissions still bound what it can do. Built-in prompts can use a Skill for one turn. Create a named workspace profile when you want a reusable personal variant. [Skill installation and workspace folders](skills.md)

## Import a standalone YAML file

Choose **Agents → Open a local profile**, then select a `.yaml` or `.yml` file. For pasted YAML, choose **Standalone agent YAML** as its source format. Click **Preview**, inspect the mapped tools and Skills, then **Save agent**. A newly imported profile is saved as `.claude/agents/<id>.md` in the current workspace. A YAML definition already under `.claude/agents/` appears in the picker directly and can be edited in place.

```yaml
name: note-reviewer
description: Check project notes against their cited sources.
instructions: |
  Read the note and its references. Report unsupported statements with a short quotation.
tools: [Read, Grep]
skills: [code-review]
model: inherit
```

Use a lowercase `name` with letters, numbers or hyphens, a `description`, and exactly one instruction field named `instructions` or `system_prompt`. The optional `tools` field accepts Claude tool names such as `Read`, `Glob`, `Grep`, `Edit`, `Write`, `Bash` and `Skill`. An empty tool list gives the role zero tools. Omitting it selects the read-only default. Agent Lab also enforces supported Claude restrictions such as `disallowedTools` and `permissionMode: plan`, rejects unsupported metadata, and reports unmapped tools in the preview. `skills` accepts installed or workspace Skill names. `model` can inherit the chat connection or identify a configured model. Review the preview if the original file uses a different host's schema. [Profile compatibility and exports](agent-profiles.md)

## Use Bash or PowerShell

Start Agent Lab normally and leave it running. In a second terminal, use the same approved Python environment from the checkout or installed package. These commands use the working directory currently selected in the workbench.

```text
python -m agent_harness agent list
python -m agent_harness agent sessions
python -m agent_harness agent chat reviewer "Review the current notes."
python -m agent_harness agent select note-reviewer --session SESSION_ID
python -m agent_harness agent status --session SESSION_ID
python -m agent_harness agent chat --session SESSION_ID "Check the revised conclusion."
```

Replace `SESSION_ID` with the ID shown by `agent sessions`. A chat without a session ID opens a new conversation and prints its ID. A chat with a session ID uses that conversation's history. Supplying both an agent and an existing session selects that agent for future turns there. The terminal prints the run ID and assistant replies. If Agent Lab asks for approval, open that conversation in the workbench to approve or decline. Ctrl+C detaches the terminal while the workbench retains control of the run.

Use `python -m agent_harness agent --port 9000 list` for an Agent Lab server running on a different local port. The client obtains the current server's workbench token from its loopback page, or accepts it through the optional `BAT_HARNESS_TOKEN` environment variable. Requests carry the selected workspace revision. A workspace switch requires a new command. The client sends quoted messages through the normal chat API.

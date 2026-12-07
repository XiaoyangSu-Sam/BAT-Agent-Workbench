# Agent teams

Choose **Teams**, enter a project name and select the roles that should work together. Agent Lab creates one conversation per selected role, including General. Open a member conversation to talk directly to that agent. Each member keeps its own messages, model binding, execution target and approvals.

At team creation, a registered workspace agent can fill the Product Manager, Planner, Coding, Reviewer or Challenger slot. For example, assign a Python specialist to Coding and a project-specific product lead to Product Manager. The product lead delegates to the Coding slot, where the specialist's instructions, selected Skills, model binding and turn limit apply. The slot keeps its team workflow tools. Workspace tools must be allowed by both the specialist and the slot, so a Reviewer can inspect changes and submit evidence even when its source profile also declares a command runner. General and Agent Builder retain their built-in roles. Each bound run records the profile ID and source SHA256. If its definition becomes unavailable, restore the profile before starting that member.

A standalone General can also create a specialist with Agent Builder tools and immediately delegate to its role ID. On the first handoff or plan proposal, Agent Lab creates a separate team for that conversation and project. The team gets a new General member chat. Agent Lab shares the scoped assignment, results and team coordination messages. The original transcript stays in the standalone chat. A later handoff from the same standalone General in the same project reuses this team.

A standalone Product Manager can use the same workflow to send work directly to Coding. Its project team gets separate General and Product Manager member chats, with General available for plan approval.

## Deliver a change

From an ordinary General conversation, type a team request or use the operating system's dictation in the same composer, then send the text. Include the deliverable and any required acceptance checks. General can clarify missing criteria, discover roles and Skills, and assemble a named team with workspace specialists. Select **Open team** in the originating chat to inspect member conversations, assignments, reviews and corrections, including after a restart.

When a member needs information, their question can appear in the originating chat. Reply there or in the member chat to continue the same assignment. When you answer in the member chat, General automatically receives the resulting work or next question while the original conversation is still waiting. For text deliverables, a separate reviewer can read the saved assignment result, request a correction and check the revised result. Open the linked review assignments on the board to read the evidence.

1. Give General the user request and the observable acceptance conditions. General can ask the Product Manager or Planner to propose a plan. General can approve a plan within the agreed scope. A proposal that changes the approved scope or acceptance conditions waits for the user's **Approve proposed plan** action. An author can also flag a proposal that needs a user decision.
2. Ask General or the Product Manager to assign the approved work to Coding. Every assignment starts a model run in the recipient's conversation. A parent can wait for its child while the user opens a different member chat. A newly created workspace specialist can receive a handoff by role ID. The team board shows the prompt, recipient, actual run status, result and workspace revision when available.
3. Have Coding inspect the project, implement the change and run the applicable tests. For example, use the configured project interpreter with `-m unittest discover` or `-m pytest` through `run_command`. Agent Lab records the arguments, working directory, result, passing-test count and project revision. The count excludes skips and expected failures. A tested candidate requires at least one actual pass and matching file inventories immediately before and after verification.
4. Assign separate reviews to Reviewer and Challenger. Give each the completed Coding task ID. Each calls `inspect_changes` for the approved plan, changed files, available diffs and test receipts. The two roles can read source, compare an Agent Lab change by ID, and send feedback. Their workspace tools allow inspection only. Each records its own `pass` or `changes_requested` outcome and explains the evidence.
5. A change request posts the findings to Coding. General or the Product Manager can delegate a follow-up task with `follow_up_of` pointing to the original assignment. After Coding makes the correction, both reviewers inspect the new revision. This also applies to changes made through an editor or external process.
6. Select **Prepare release candidate**, or ask General to prepare it. Agent Lab produces a local PR draft in the team board when the selected Coding task has verified tests and two completed passing review runs on the same approved plan and current revision. The receipt includes changed files, the Coding run, verification event identifiers and the individual review run IDs. The team board creates the PR draft. To publish a verified revision through a configured pipeline and check it on the target, use a delivery goal. [Engineering goals](goals.md)

## Following work in the background

The workbench header shows current team activity across the selected workspace. Open its indicator to see the team that needs attention. In the board, **Team progress** shows the actual agent handling each active run, including a custom profile assigned to a seat. **Open chat** takes you to that member’s conversation for output or approval. Choose another team using **Current team**.

Open **Teams** or **Team queue** to inspect assignments in **Map** or **List** view. Select an assignment for its timeline, or use **Manage team** for membership, delegation, plans and release actions. **Recent activity** includes operator answers alongside team handoffs and results.

A member's open question offers **Answer in chat**. Sending an answer starts a new run for the same assignment and keeps the original sender, plan and task ID. The earlier run remains in the member's chat history. An execution or plan approval still requires its own approval action.

The bar counts successfully completed tasks out of all tasks recorded for that team. New assignments can increase the total. Failed, stopped and interrupted tasks are reported separately. A pending plan decision appears alongside the task status. You can keep writing a team message or inspecting a run while the board refreshes.

## Projects, changes and interruption

The selected local workspace determines which teams appear. Standalone conversations with a custom agent also belong to the project that defines it. Opening a different folder hides these conversations and teams. Returning to their folder restores them. Team tools can read the recent user and assistant text of explicitly joined teammates, plus their run references. Existing standalone chats retain their original transcripts and default to General. A specialist receives the prompt supplied by its dispatcher. Share the portion of the user request it needs.

Each conversation supports one active run. Other members can talk to the model and inspect files while a run waits for approval. Workspace writes and executable tools, including local commands and attached JupyterHub notebook operations, take the same mutation lock. The process releases that lock before the parent waits on a handoff. Approvals and execution grants belong to the actual recipient conversation. An execution denial also stops the enclosing delegation chain.

When a plan requires a user decision, the team can discuss it and read files. Agent Lab blocks Coding assignments and checks the decision again before starting each workspace write or execution, including previously queued operations. Operations that had already started can finish. Confirm the current plan from the team board to resume implementation. Submitting a revised proposal keeps the outstanding decision with the user.

Stopping a waiting parent stops the child it requested and its descendants. Independently started conversations keep their own run state. A restart marks unfinished runs as interrupted. Their task records and existing file modifications remain available for inspection. A user can initiate a fresh follow-up after checking the effect of any incomplete tools.

The initiating run and all of its model-directed descendants share the configured `max_steps` model-call budget. A shorter limit in a role profile applies to that role's own turn. A separately initiated user request has its own budget. Changes to global model settings, the workspace, JupyterHub connections and workbench Skill imports continue to require an idle runtime.

The revision covers the relative paths and SHA256 contents of regular project files visible to Agent Lab. Agent Lab skips links, sensitive files, Git metadata and the directories excluded by the workspace file tools. Remote kernel state sits outside this local inventory. A candidate receipt records the revision at the time it was prepared. Preparing it again checks current files, the selected Coding task and its evidence.

## Local API

The loopback API uses the same token as the rest of the workbench. Start a standalone role through `POST /api/sessions` with a `role_id`. Use the existing session run, approval and cancel routes for each member chat.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/teams` | List teams in the selected project. |
| `GET /api/teams/activity` | Return workspace-scoped task counts, active member runs and pending plan status for the workbench header and board. |
| `POST /api/teams` | Create a team with a name, a `role_ids` list and optional `role_profiles`, for example `{"coding":"python-engineer"}`. General is included. |
| `GET /api/teams/{team_id}` | Read member session IDs, assignments, messages, proposals, reviews and the most recent local draft. |
| `POST /api/teams/{team_id}/members` | Add an existing workspace role by `role_id` and return its team chat. |
| `POST /api/teams/{team_id}/tasks` | Dispatch a real run with `from_session`, `to_session`, `prompt` and an optional `follow_up_of` task ID. |
| `GET /api/teams/{team_id}/tasks/{task_id}` | Read the linked run, status and result for one assignment. |
| `POST /api/teams/{team_id}/messages` | Post `content` from a member session to the board or a specified `to_session`. |
| `GET /api/teams/{team_id}/members/{session_id}/chat` | Read a bounded recent transcript from a team member. |
| `POST /api/teams/{team_id}/plan/approve` | Confirm the current `plan_id` as the local user. |
| `POST /api/teams/{team_id}/release` | Prepare the local candidate for the supplied Coding `task_id`. |

The board exposes the assignment map as `role_profiles`. Its members and the session endpoints expose the workflow slot as `role_id` and the assigned workspace definition as nullable `profile_id`.

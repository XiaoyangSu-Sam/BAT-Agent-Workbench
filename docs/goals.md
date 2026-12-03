# Pursue an engineering goal

Start a conversation with General or a workspace role that can execute local commands. Give Agent Lab an observable outcome and an acceptance check. An ordinary one-off question can still be sent as a normal message.

```text
/goal Add a currency column to the export. Verify the existing CSV consumers and publish through the project's release pipeline. Confirm the deployed revision serves the new column.
```

Agent Lab keeps the objective, conversation, project, selected model and progress in the local database. The same goal can span multiple bounded model rounds. Agent Lab directs the agent to follow the project's build, review and CI requirements. A team can use its Planner, Coding, Reviewer and Challenger roles and existing reviewed-candidate workflow. Enforce required external CI and release checks in the project's configured pipeline. The model sees the objective again at each continuation, can use its existing tools and teammates, and checks its work against the original request. Closing the browser tab leaves the running Agent Lab service in control. Reopen the conversation to see the current phase or attend a pending approval.

| Command | Result |
| --- | --- |
| `/goal <outcome>` or `/goal --deploy <outcome>` | Pursue the outcome through development, verification, deployment and a post-deployment check. |
| `/goal --local <outcome>` | Pursue the outcome through local verification. |
| `/goal` or `/goal status` | Read the saved state without sending a model request. |
| `/goal pause` | Stop work and keep its objective and evidence. |
| `/goal resume` | Continue a paused or blocked goal in its original project. |
| `/goal clear` | Clear the goal for this conversation. The chat transcript remains available. |

For example, `/goal --local Fix the CSV rounding bug so the three supplied examples pass and the existing export tests stay green.` The goal panel shows the current phase, round and next step. The run's Events view records tool requests, returned results, approvals and goal updates.

## When the work is complete

The model must audit the requested outcome against observed evidence. The runtime also checks actual verification receipts for the current project revision. A delivery goal additionally requires a successful deployment and an independent health check that identifies the deployed revision. A release draft, a proposed command or an earlier build's results cannot satisfy those checks. A missing release target, denied operation or unresolved dependency remains visible. Pause or resolve the reported condition and resume the goal.

Configure existing project checks and release commands on the installation. The default deployment path asks for the named target. An operator can preauthorize a fixed release driver under the documented conditions for unattended work. Team members and goal runs retain their existing file, tool and execution permissions. [Delivery configuration and receipt format](goal-delivery.md)

## Long runs and restarts

Agent Lab automatically compacts the **working context** as it nears model or local input limits. It preserves the full transcript and stores a per-conversation checkpoint. The next request combines the current instructions, current goal, condensed evidence and recent turns. The visible chat, role, workspace and saved conversation ID are retained. Inspect `context_compacted` for the amount of history covered. [Context compaction](context-compaction.md)

A restarted service reconciles durable goal state. If a round was interrupted during an operation with unknown effects, inspect the reported state before resuming. Agent Lab remembers previously requested tool-call IDs across all runs for the same goal and stops a repeated ID before dispatch. For a deployment with an uncertain outcome, check the target's actual deployed revision before authorizing another attempt. An unavailable model, missing environment or repeated absence of progress produces a visible reason for stopping.

## Design references

The design follows Codex's thread-scoped goals, repeated completion checks, and working-history compaction. Agent Lab uses its own SQLite state and ordinary Chat Completions connection, and checks production delivery against local project evidence. [OpenAI guide to Goals](https://developers.openai.com/cookbook/examples/codex/using_goals_in_codex) · [Codex goal continuation source](https://github.com/openai/codex/blob/4e6aae20fa304789c20c721ff073c38a88133cab/codex-rs/ext/goal/templates/goals/continuation.md) · [Codex compaction implementation](https://github.com/openai/codex/blob/4e6aae20fa304789c20c721ff073c38a88133cab/codex-rs/core/src/compact.rs)

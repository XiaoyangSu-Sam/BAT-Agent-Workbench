---
name: create-agent
description: Create or update a reusable project agent with a purpose, instructions, tools, Skills and an optional model connection.
---

# Create an agent

Use the user's request after the command as the brief. If the brief is empty, ask in this chat what the specialist should do. If the user only requested a design, return a draft for review.

Use `list_agents` to check the proposed id. Use `list_skills` to verify exact Skill ids before including them. Draft an English, project-scoped Claude Code definition with a short lowercase id, an actionable description, working instructions, and the tools the specialist actually needs. Use a named model connection only when requested and available. Otherwise inherit the existing connection.

Call `preview_agent` on the proposed source. Inspect the mapped tools, Skills, model and warnings. If updating an existing custom role, obtain its source hash with `export_agent` and include `expected_sha256` in the preview. Keep the role's other settings. When asked to create or update it, pass the reviewed ticket to `save_agent` in this same run. Follow the conversation's approval policy.

Report the saved id and project-relative path returned by the tool. The role appears in the workspace picker as soon as it is saved. Tell the user they can send `/agent <id>` to use it for future turns in this standalone chat, select it in a new chat, or assign it to a team slot. Creating a profile keeps the current role until the user selects another.

---
name: create-agent
description: Create or update a reusable project agent with a purpose, instructions, tools, Skills and an optional model connection.
---

# Create an agent

Treat the words after the command as the job description. Once the job and expected result are clear, choose a short name, an output format and sensible defaults yourself. Keep the user's meaning in context. Avoid narrowing an everyday phrase to a specialized domain the user never mentioned. If two plausible meanings would produce materially different results, ask one short question about the difference. A request for a design or preview ends at the draft.

Write English instructions that say what input the role uses, how to do the job and what to return. Preserve the user's facts and identify missing information when it affects the result. The role inherits the current model unless a different configured connection was requested. Choose only capabilities required for this job. For pasted text and a chat reply, use `tools: []`. For reading a named workspace file, use `tools: [Read]`. Add Glob or Grep for discovery, and write or execution tools only for tasks that need them. Look up exact Skill ids with `list_skills` only when binding a relevant Skill.

For a new agent, call `create_agent` with `name`, `description`, `instructions` and `tools`. Agent Lab validates the fields and writes the project profile. If the name is already in use, choose another for a new role.

For a proposed draft or existing profile, use `preview_agent` with the native source and inspect the effective tools and warnings. For an update, export the original, preserve its other settings and include its current SHA256 as `expected_sha256`. Pass the successful preview's ticket to `save_agent` when the user requested the update.

The creation or update request authorizes saving under the conversation's normal write approval policy. Report creation only after a successful save. Return the saved id, its project-relative path and the exact `/agent <id>` command to start using it. If the save fails, tell the user what happened.

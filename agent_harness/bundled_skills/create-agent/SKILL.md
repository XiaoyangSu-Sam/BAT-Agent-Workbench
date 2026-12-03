---
name: create-agent
description: Create or update a reusable project agent with a purpose, instructions, tools, Skills and an optional model connection.
---

# Create an agent

Treat the words after the command as the job description. For a clear creation request, call `create_agent` in this turn. Choose a short name, an output format and sensible defaults yourself. Use the ordinary meaning in the setting the user described. Ask one short question only when a missing decision would materially change the job. A request for a design or preview ends at the draft.

Write concise English instructions for the person who will use this role next. Describe the input, the job and the requested output. For a source-based task, put the relevant fidelity checks in the saved instructions. Keep who did what, exact quantities and times, and the difference between requirements and suggestions. Distinguish finished, outstanding and unassigned work when extracting actions. A change of tone may change the wording while preserving these facts. Leave missing details unspecified. For creative work, say what the user wants the role to invent and which supplied constraints still apply. Examples are optional and must follow the same rules.

The role inherits the current model unless a different configured connection was requested. Omit the optional tools field for chat. Grant Read when the role opens a workspace file. Add Glob or Grep for discovery, and write or execution tools only for tasks that need them. Look up exact Skill ids with `list_skills` only when binding a relevant Skill.

For a new agent, call `create_agent` with `name`, `description` and `instructions`. Agent Lab validates the fields and writes the project profile. If the name is already in use, choose another for a new role.

For a proposed draft or existing profile, use `preview_agent` with the native source and inspect the effective tools and warnings. For an update, export the original, preserve its other settings and include its current SHA256 as `expected_sha256`. Pass the successful preview's ticket to `save_agent` when the user requested the update.

The creation or update request authorizes saving under the conversation's normal write approval policy. Report creation only after a successful save. Return the saved id, its project-relative path and the exact `/agent <id>` command to start using it. If the save fails, tell the user what happened.

---
name: create-skill
description: Turn a repeatable task into a local reusable Skill and register it in Agentlab.
---

# Create a Skill

Read the brief following the command. If the user sent the command alone, ask what repeatable task the Skill should handle and what result it should return. Work in the current conversation.

Use `list_skills` to find an existing match. Give a new Skill a concise lowercase hyphenated id. Write an English `SKILL.md` with YAML `name` and `description`, practical instructions, the expected inputs and output, and a way to check the result. Include scripts or references only when the task needs them. Use the destination's available tools and existing dependencies.

When the user asks for a draft, return its text. When asked to create or update a Skill, use `write_skill_file` for `SKILL.md` before adding any resources to that Skill. For an existing private Skill, read its current instructions or resource and pass that file's SHA256 when editing. Give an adaptation of a bundled Skill its own id. Normal conversation write and execution approvals apply.

Read back the registered Skill with `read_skill` and report its id, local path and an example slash invocation. Base the result on the returned registration status.

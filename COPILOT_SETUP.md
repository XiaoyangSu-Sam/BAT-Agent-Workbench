# Use Copilot with BAT Agent Lab

## Update an existing checkout

Place the migration ZIP in the destination BAT root. Give Copilot the following local instruction.

```text
Open this BAT checkout as the destination. Use the migration package at
.\BAT-Agent-migration-v0.11.0.zip as your source. Extract it into a fresh
sibling directory, read START-HERE.md there, and verify its local index
using the project's existing approved Python. Work entirely from the
supplied package and the destination files.

Identify the installed baseline and apply the relevant stages in order.
Stop BAT before applying. Preview each stage, create a separate backup,
and merge customized source in a staging directory. Move shared prompt
policy from context.py into tracked prompt files. Use config/prompts/ for
optional local overrides. Preserve private configuration, secrets, Skills,
workspace files, Python and saved conversations.
Exercise General, a specialist, slash creation, one-turn read-only modes,
and an existing chat. Include M4 for persistent goals and automatic context
handoff. Test a local goal and the delivery workflow on a disposable target.
Keep production deployment configuration under operator control.
Apply M5 for chat projects, history actions, document readers and downloadable
request checklists. If a history update was applied earlier, preview M5 and
inspect any overlapping paths. Keep all reader resources and licenses in
the destination repository. Test a draft and independent audit with a missing
requirement, download the checklist, and reopen it offline.

For v0.10.0 start at M6. Apply M6 for local agent discovery and editing.
Use temporary Claude, Codex and .github/agent.md profiles to check the chat picker,
inspect its tool and Skill settings, edit an original file and verify the
next model request. Keep personal agent definitions and Skills private.

For v0.10.1 start at M7. Apply M7 for pinned chat workspaces, the Files
tree, per-turn change receipts, agent switching, YAML imports, Skill binding
and MCP. Check a direct edit and a command edit after reopening a chat.
Exercise GitHub, Jira and Confluence with the packaged protocol fixtures.
Use only destination-approved accounts for live provider checks. Record which
checks used fixtures and which used the destination services.

Merge this transfer rule into the destination repository's AGENTS.md.
Commit the reviewed instructions and all required code, prompts, agent
profiles, Skills and resources, UI assets, configuration templates,
dependency declarations and tests through its normal review process.
Verify that commit in a fresh checkout with the ZIP, extracted package,
merge directory and source checkout unavailable.
Build if needed, start BAT, run the tests and exercise the migrated feature
using the destination's approved environment. Keep rollback backups separate.
Report the destination revision, applied stages, conflicts, results and
remaining destination checks.
```

The package includes the complete [local migration procedure](docs/updates/v0.11.0.md), change indexes, merge tools and rollback instructions.

## First setup

Read `AGENTS.md` and `docs/setup.md`. Check the project's existing Python with `scripts/check_environment.py`, start BAT, check `/health` and open the workspace. Use a disposable file to verify editor reads and writes. Enter credentials directly in the workbench. Run the saved connection's text and tool checks, and record which checks reached a real endpoint.

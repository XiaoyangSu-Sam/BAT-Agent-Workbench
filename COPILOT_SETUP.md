# Use Copilot with BAT Agent

## Update an existing checkout

Place the migration ZIP in the destination BAT root. Give Copilot the following local instruction.

```text
Open this BAT checkout as the destination. Use the migration package at
.\BAT-Agent-migration-v0.8.1.zip as your source. Extract it into a fresh
sibling directory, read START-HERE.md there, and verify its local index
using the project's existing approved Python. Work entirely from the
supplied package and the destination files.

Identify the installed baseline and apply the relevant stages in order.
Stop BAT before applying. Preview each stage, create a separate backup,
and merge customized source in a staging directory. Preserve local
instructions in context.py, configuration and secrets, private Skills,
workspace files, the Python environment, and saved conversations.
Move genuine local prompt policy to config/prompts/ as appropriate.
Exercise General, a specialist, slash creation, one-turn read-only modes,
and an existing chat. Report the applied stages, conflicts, tests and any
checks that require a configured model or an operator.
```

The package includes the complete [local migration procedure](docs/updates/v0.8.1.md), change indexes, merge tools and rollback instructions.

## First setup

Read `AGENTS.md` and `docs/setup.md`. Check the project's existing Python with `scripts/check_environment.py`, start BAT, check `/health` and open the workspace. Use a disposable file to verify editor reads and writes. Enter credentials directly in the workbench. Run the saved connection's text and tool checks, and record which checks reached a real endpoint.

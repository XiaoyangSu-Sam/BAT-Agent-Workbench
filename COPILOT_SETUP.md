# Use Copilot with Agent Lab

## Update an existing checkout

Place the downloaded migration ZIP in the destination repository root. Give Copilot the following instruction in VS Code.

```text
Use .\BAT-Agent-migration-v0.11.1.zip in this destination checkout to port Agent Lab v0.11.1. Work from the downloaded ZIP and local destination files. Read the destination AGENTS.md, inspect Git status and identify the installed version. Record the ZIP's SHA-256 and compare it with the release checksum when supplied. Extract to a fresh sibling directory and run the package verifier with the project's approved Python. Follow START-HERE.md and CHANGES.txt.

For v0.11.0 apply M8. For v0.10.1 apply M7 then M8. For older supported versions use the stage table. Stop the service, back up local data, preview each stage, and merge customizations in a separate staging directory. Keep a rollback backup per stage. Preserve existing connections, credentials, conversations, workspaces, personal agents, private Skills and local configuration.

Merge the shared code, prompts, agent and Skill definitions and resources, UI, configuration templates, dependency declarations and tests into tracked destination paths. Record this transfer rule in the destination AGENTS.md. Resolve all startup, imports and resource paths from this project and use its normal Git review and commit process.

Make the ZIP, extracted package, staging folder and source checkout unavailable. From a fresh checkout of the destination commit, use the approved environment to build if needed, run the tests, start Agent Lab and check /health for 0.11.1. Exercise the saved theme and layout, both agent-selection flows, team activity, Files and change receipts, MCP settings and request checklists using disposable data. Report the destination revision, stages, conflicts and results. Distinguish local fixtures from live destination services. After acceptance, remove transfer materials and keep rollback backups separately.
```

The package includes the local merge and rollback tools, stage inventories and verification steps. [v0.11.1 migration guide](docs/updates/v0.11.1.md)

## First setup

Read `AGENTS.md` and `docs/setup.md`. Check the project's existing Python with `scripts/check_environment.py`, start Agent Lab and check `/health`. Open a disposable workspace to verify editor reads and writes. Enter any required credentials directly in the workbench. Run the saved connection's text and tool checks and record which checks reached a real endpoint.

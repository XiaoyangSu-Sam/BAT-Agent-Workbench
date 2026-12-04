# Use Copilot with Agent Lab

## Update an existing checkout

Place the downloaded migration ZIP in the destination repository root. Give Copilot the following instruction in VS Code.

```text
Use .\BAT-Agent-migration-v0.11.4.zip and its checksum in the destination repository root to port Agent Lab v0.11.4. Work from those local files and the destination checkout. Read AGENTS.md, inspect Git status and identify the installed version. Compare SHA-256, extract to a fresh sibling directory, and verify it with the approved Python and package_tools.py. Follow START-HERE.md and CHANGES.txt.

For v0.11.3 apply M11. For v0.11.2 apply M10 and M11. Follow the included stage table for older versions. Stop the service, back up local state, preview each stage, and merge local customizations in a separate staging directory. Retain rollback backups separately. Preserve existing connections, credentials, conversations, workspaces, private profiles, private Skills and local configuration.

Merge the shared source, prompts, agent and Skill definitions and resources, UI assets, configuration templates, dependency declarations and tests into tracked destination paths. Document this rule in the destination AGENTS.md. Resolve startup, imports and resource paths from the destination project and use its normal Git review and commit process.

Make the ZIP, extracted files, staging directory and source checkout unavailable. From a fresh checkout of the destination commit, use its approved environment and configuration. Build if required, run scripts/check_environment.py and the full test suite, start Agent Lab and verify /health reports 0.11.4. Run a short chat, test rich and sparse model listings, reopen a saved connection, verify a legacy manual budget and try an optional output probe. Compare the reported scope, requested budget and actual generated tokens. Follow the applicable earlier stage acceptance steps when upgrading from older baselines. Report the target revision, stages, conflicts and verification results, identifying any live model checks. After acceptance, remove the transfer materials and retain the separate rollback backups.
```

The package includes the local merge and rollback tools, stage inventories and verification steps. [v0.11.4 migration guide](docs/updates/v0.11.4.md)

## First setup

Read `AGENTS.md` and `docs/setup.md`. Check the project's existing Python with `scripts/check_environment.py`, start Agent Lab and check `/health`. Open a disposable workspace to verify editor reads and writes. Enter any required credentials directly in the workbench. Run the saved connection's text and tool checks and record which checks reached a real endpoint.

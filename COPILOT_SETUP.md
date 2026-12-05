# Use Copilot with Agent Lab

## Update an existing checkout

Place the downloaded migration ZIP and its checksum together outside the destination checkout. Give Copilot their local directory and paste the following instruction into VS Code.

```text
Upgrade the destination Agent Lab repository to v0.13.2 offline using the local BAT-Agent-migration-v0.13.2.zip and its adjacent .sha256 file. Read the destination AGENTS.md, inspect Git status and verify the installed source version. Compare the archive SHA-256 before extracting it to a fresh sibling directory. Use the existing approved Python to run package_tools.py verify on the extracted directory. Read START-HERE.md and CHANGES.txt.

For v0.13.1, apply only stages/M15. For an older supported baseline, use the sequence in START-HERE.md. Work in a destination-owned development checkout. Use portable_update.py to preview each stage and review overlaps in a separate merge directory. Preview the resolved changes, then apply with a separate rollback backup for each stage. This is a source-only upgrade. Omit --database and leave production shutdown, runtime backups and restart to the operator.

Merge the shared source, prompts, agent and Skill definitions and resources, UI assets, configuration templates, dependency declarations and tests into tracked destination paths. Record this rule in the destination AGENTS.md and use its normal Git review and commit process. Preserve receiver-specific changes, config/model.yaml, credentials, private agents and Skills, workspaces, chats and runtime data in their usual stores. Use the installed approved environment for this upgrade.

Verify a fresh checkout of the destination commit with the ZIP, extraction, merge directory and source checkout unavailable. Use the approved Python, a disposable runtime root and a free loopback port. Run scripts/check_environment.py, confirm /health reports 0.13.2 and run the short current-tool and same-chat recovery checks in START-HERE.md. Leave the real application checks for the operator after the upgrade.

Report the destination commit, applied stages, conflicts, health version, observed results, skips and remaining operator checks. Keep the rollback backups separately. The transfer files can be removed after acceptance.
```

The package includes the local merge and rollback tools, stage inventories and verification steps. [v0.13.2 migration guide](docs/updates/v0.13.2.md)

## First setup

Read `AGENTS.md` and `docs/setup.md`. Check the project's existing Python with `scripts/check_environment.py`, start Agent Lab and check `/health`. Open a disposable workspace to verify editor reads and writes. Enter any required credentials directly in the workbench. Run the saved connection's text and tool checks and record which checks reached a real endpoint.

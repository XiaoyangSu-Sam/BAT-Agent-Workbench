# Use Copilot with Agent Lab

## Update an existing checkout

Place the downloaded migration ZIP in the destination repository root. Give Copilot the following instruction in VS Code.

```text
Port Agent Lab v0.12.0 into this destination repository using the local BAT-Agent-migration-v0.12.0.zip and its adjacent .sha256 file. Use the destination's approved environment and local files. Read AGENTS.md, inspect Git status and identify the installed version. Compare SHA-256, extract to a fresh sibling directory and run package_tools.py verify with the approved Python. Read START-HERE.md, CHANGES.txt and the applicable stage inventories.

Apply M12 from v0.11.4, or M11 then M12 from v0.11.3. For an older supported baseline, follow the included stage table. Stop Agent Lab, back up local configuration and stopped runtime state separately, and preview each stage. Resolve overlaps in a separate merge directory. Preserve the destination's model connections and credential references, chats, workspaces, private agents, private Skills and local settings.

Merge the shared source, prompts, agent and Skill definitions and resources, UI assets, configuration templates, dependencies and tests into tracked destination paths. Record this requirement in the destination AGENTS.md. Resolve startup, imports and resources from the destination checkout and use its normal Git review and commit process. Keep credentials and runtime data in the destination's usual stores.

From a fresh checkout of the destination commit, make the ZIP, extracted package, merge directory and source checkout unavailable. Build if required, run scripts/check_environment.py and the destination's test suite, then start Agent Lab and verify /health reports 0.12.0. Follow the feature checks in START-HERE.md with disposable data and approved connections. Report the destination commit, applied stages, conflicts and actual results, including any live endpoint or browser checks. Remove transfer materials after acceptance and retain the separate rollback backups.
```

The package includes the local merge and rollback tools, stage inventories and verification steps. [v0.12.0 migration guide](docs/updates/v0.12.0.md)

## First setup

Read `AGENTS.md` and `docs/setup.md`. Check the project's existing Python with `scripts/check_environment.py`, start Agent Lab and check `/health`. Open a disposable workspace to verify editor reads and writes. Enter any required credentials directly in the workbench. Run the saved connection's text and tool checks and record which checks reached a real endpoint.

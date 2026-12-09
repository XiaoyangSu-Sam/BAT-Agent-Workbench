# Use Copilot with Agent Lab

## Update an existing checkout

Extract the migration ZIP inside the destination repository and paste this instruction into Copilot.

```text
Upgrade the current Agent Lab checkout to v0.13.5. I have already extracted BAT-Agent-migration-v0.13.5.zip inside this repository. Find LOCAL-PACKAGE.json for v0.13.5, including nested, hidden, and Git-ignored folders. Read START-HERE.md and the destination AGENTS.md. Identify the active Agent Lab source root and installed version, and inspect the working tree and staging area.

Use the extracted files and the project's existing approved Python. Verify the package with `python package_tools.py verify .` from its extracted folder. For v0.13.4, use M18. For v0.13.3, use M17 then M18. For stock or hotfixed v0.13.2, use M16 through M18. For an older checkout, start at its matching stage. Use CHANGES.txt, each stage's UPDATE.json and numbered patches, and reference/ to merge missing changes into the destination's normal source and asset paths. Reconcile partial updates and conflicts against the actual files. Preserve existing behavior, local edits, staging, settings, credentials, runtime data, private agents, and Skills.

Work in place on the current branch using local inputs. Do not create backups, stash, switch branches, stage, commit, push, or create a pull request. Leave the migration changes unstaged and preserve all existing staged changes. I will test the application and commit it myself.

Check the affected files for conflicts, syntax, and import errors. Use approved dependencies for focused checks. Start Agent Lab from the integrated checkout with disposable runtime data and verify /health reports 0.13.5. Repair migration errors and rerun the affected checks. Report the changed paths, actual checks, and any remaining blocker after inspecting both the package and the destination.
```

See the [v0.13.5 migration guide](docs/updates/v0.13.5.md) for the release inventory and technical checks.

## First setup

Read `AGENTS.md` and `docs/setup.md`. Check the project's existing Python with `scripts/check_environment.py`, start Agent Lab and check `/health`. Open a disposable workspace to verify editor reads and writes. Enter any required credentials directly in the workbench. Run the saved connection's text and tool checks and record which checks reached a real endpoint.

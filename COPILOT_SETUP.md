# Use Copilot with Agent Lab

## Update an existing checkout

Extract the migration ZIP inside the destination repository and paste this instruction into Copilot.

```text
Upgrade this checkout to Agent Lab v0.13.3. I already extracted BAT-Agent-migration-v0.13.3.zip inside the repository. Find its LOCAL-PACKAGE.json (version 0.13.3), including nested and Git-ignored folders. Read START-HERE.md, the destination instructions, Git status and the installed version.

For v0.13.2, use stages/M16/UPDATE.json, including when Browser Hotfix 1 was applied in full or in part. For an older supported version, start at its matching stage in LOCAL-PACKAGE.json and work forward through M16. Use the listed patches and reference/ to merge the missing changes into the destination's own source, prompts, assets, dependency declarations and tests. Check each hunk against local behavior. Preserve the existing UI, company-specific edits, local configuration, credentials and runtime data. Keep all runtime paths independent of the extracted folder.

Work directly in the current checkout. Leave the Git index as found. Do not back up, stash, stage, commit, push or run portable_update.py. Check all affected files, including new ones, for unresolved conflicts, syntax and import errors. Use the approved environment for focused technical tests and any applicable frontend build. Start the app with disposable runtime data and verify /health reports 0.13.3. Fix migration errors and rerun affected checks. I will test the business workflows myself.

Report changes, reconciled overlaps, checks actually run and any remaining blocker. Ask only if a specific decision or missing input still blocks you after inspecting the local package and checkout.
```

See the [v0.13.3 migration guide](docs/updates/v0.13.3.md) for the release inventory and technical checks.

## First setup

Read `AGENTS.md` and `docs/setup.md`. Check the project's existing Python with `scripts/check_environment.py`, start Agent Lab and check `/health`. Open a disposable workspace to verify editor reads and writes. Enter any required credentials directly in the workbench. Run the saved connection's text and tool checks and record which checks reached a real endpoint.

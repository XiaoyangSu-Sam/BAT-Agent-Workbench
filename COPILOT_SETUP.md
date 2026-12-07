# Use Copilot with Agent Lab

## Update an existing checkout

Extract the migration ZIP inside the destination repository and paste this instruction into Copilot.

```text
Upgrade this checkout to Agent Lab v0.13.4. I have extracted BAT-Agent-migration-v0.13.4.zip in the repository. Find LOCAL-PACKAGE.json for version 0.13.4, including nested and Git-ignored folders. Read START-HERE.md, the destination AGENTS.md, the installed version and Git status.

For v0.13.3, use stages/M17/UPDATE.json and the numbered patches. If this checkout already includes the P0 development preview, compare each changed path with the patch and reference/ and merge only the missing changes. For earlier versions, begin with the applicable stage and continue through M17. Integrate all required source, prompts, Skills, assets, templates and tests into the destination's normal paths. Preserve company-specific behavior, local configuration, credentials, private data, all existing edits and staging.

Work directly in the checkout. Leave your changes unstaged. Do not create backups, stash, stage, commit or push. Use local inputs and the existing approved dependencies. Check for conflicts and syntax or import errors. Run focused technical checks, start the integrated application and verify /health reports 0.13.4. Repair migration errors and rerun affected checks. I will test the business workflows myself.

Report the paths changed, checks run and any blocker that remains after inspecting both the destination and the local package.
```

See the [v0.13.4 migration guide](docs/updates/v0.13.4.md) for the release inventory and technical checks.

## First setup

Read `AGENTS.md` and `docs/setup.md`. Check the project's existing Python with `scripts/check_environment.py`, start Agent Lab and check `/health`. Open a disposable workspace to verify editor reads and writes. Enter any required credentials directly in the workbench. Run the saved connection's text and tool checks and record which checks reached a real endpoint.

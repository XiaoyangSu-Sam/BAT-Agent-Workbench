# Development and documentation

## Current behavior

Agent Lab is a single-user local application with one active workspace. Conversation is the primary screen. History is searchable on the left. Files open only when requested, in a right pane that can resize, expand, or close without discarding open drafts.

The model writes a Python file with write_file or edit_file, then requests run_python_script to execute it with the configured interpreter. A displayed code block is not evidence that a file was created or executed. Report actual tool results, exit status and relevant output. Skills supply instructions and resources; their dependencies must be available to the interpreter that runs them. This release does not add a package installer or change Playwright setup.

Independent conversations can read the workspace and talk to the model concurrently. Agent Lab queues filesystem writes and local or Jupyter execution for the active workspace. A team records its assignments, approved plan, revision-specific reviews and local candidate in SQLite. [Team workflow](agent-teams.md)

New conversations inherit the project approval policy. An explicit selection applies only to that conversation and clears its earlier Allow all grant. A pending execution approval can grant Allow all when the policy permits it. The grant persists across reloads and restarts. Keep approval decisions in the runtime and outside model output or Skill instructions.

## Verify a model connection

For v0.11, follow the [implementation plan](implementation-plan-v0.11.md). In `scripts/`, run `workspace-navigation-smoke.cjs`, `slash-workbench-smoke.cjs`, `mcp-workbench-smoke.cjs` and `turn-changes-smoke.cjs` with the installed Playwright module path and project Python as arguments. The slash-command suite includes the specialist workflow. Each suite starts its own disposable server. Provider account access requires a separate operator sign-in.

To check a model connection before developing a new mode, run **Test connection** and **Test model and tools**, then try a multi-turn text exchange. For Nemotron deployments, see the [compatibility contract](nemotron-compatibility.md).

Long chats use automatic context compaction. A chat project groups conversations. The document library shares only deliberately learned material within the active workspace. [Compaction](context-compaction.md) · [Document retrieval and request audits](request-checklists.md)

## README rules

- Write public UI, source comments and documentation in English.
- Write the [README](../README.md) for people using Agent Lab. Near the top, direct coding agents to [AGENTS.md](../AGENTS.md) for repository instructions. Review the two files together when commands or entry points change.
- Keep the README focused on the product name, version, features, startup command and links to the guides.
- Put setup details, API contracts, architecture, validation and future plans in docs. Link them rather than duplicating long instructions.
- Prefer the existing project Python environment. Do not require a new environment or dependency sync for a source-only update.
- Describe tested behavior accurately. Distinguish local mock tests, actual subprocess execution and live service verification. Do not call planned features implemented or claim a service was tested without evidence.
- Use placeholders for configuration. Keep private addresses, credentials, conversations, workspace contents and machine-specific paths out of published documentation.

## Build the local migration ZIP

After committing the release manifest and sources, run `scripts/package_migration.py build . HEAD <empty-output-folder>` with the existing Python. The builder verifies the manifests of the release's stage revisions and produces a reproducible ZIP and SHA-256. M15 ends at v0.13.2. M16 merges v0.13.3 into stock or hotfixed v0.13.2 checkouts. M17 carries the v0.13.4 recovery, browser reads and team workflows. M18 adds the v0.13.5 task outcome and work Edge changes. Each archive includes `CHANGES.txt`, stage inventories, offline merge tools and the English `COPILOT.txt`. The [Copilot setup guide](../COPILOT_SETUP.md#update-an-existing-checkout) includes the same prompt.

## Release workflow

1. Inspect the current branch and local changes. Preserve unrelated work. Identify the prior release baseline.
2. Implement behavior, meaningful regression checks and matching documentation. Update version metadata together; keep dependency changes explicit.
3. Run Python tests and the local browser fixture. Check chat, editing, approvals, reload, workspace switching and narrow-screen layout. Rebuild bundled assets from web sources when they change.
4. Write a versioned guide in `docs/updates`. Link to the stage inventory or document how to print the exact file list from `stages/<stage>/UPDATE.json` and see additions, modifications and deletions in `CHANGES.txt`. Include the matching offline Copilot prompt.
5. Stage the reviewed source changes. To refresh the manifest and include a new guide, run `python scripts/package_release.py --refresh-manifest --include docs/updates/vX.Y.Z.md`, replacing `vX.Y.Z` with the release tag. Repeat `--include` for each intentionally added file. Review and stage `SOURCE-MANIFEST.json`, then run `python scripts/package_release.py` to build the release using the approved file list and verify the hashes. Keep deployment-specific material outside the repository.
6. Review the staged diff, publishing identity and secret scan. Commit and tag the tested source; publish only when authorized. Do not publish local state or private backups.

Keep deployment-specific prompts and working notes outside the release repository. Operators manage installed applications and their runtime backups separately.

Publish the cumulative ZIP and its checksum as assets on the versioned GitHub release. Download the published ZIP, compare its SHA-256 and verify the extracted package. For maintainer release validation, test the applicable stages on a disposable checkout of the previous public baseline, commit the transferred files there and run the acceptance checks in a fresh checkout isolated from all transfer inputs. For a receiving operator's in-place update, follow the [offline Copilot instructions](../COPILOT_SETUP.md#update-an-existing-checkout).

## Live Request Writer checks

From the checkout root run `python scripts/evaluation/writer_edits.py --config-root <installation> --output <new-report.json> --repeats 3` with the approved Python environment. Choose the connection with `--model-id` or use the configured default. The check sends fictional handover requests to that model and uses a disposable application database in the report directory. It checks selection by title, changing one answer, cancelling, reading without editing and downloading the saved result. The report includes each reply and each independently checked outcome. Model-backed checks run separately from the scripted browser fixtures.

To exercise creation and first use with a real model, set `BAT_TEST_MODEL_ENDPOINT` and `BAT_TEST_MODEL_ID` in the test environment and run `python -m pytest scripts/evaluation/test_specialist_first_use.py --basetemp=<new-test-directory>`. Inspect the saved profile, effective tools and the first reply alongside the input facts.

## Browser smoke check

Run `node scripts/connection-capabilities-smoke.cjs <path-to-installed-playwright-module> <path-to-existing-python>` for quick checks, source labels, automatic and manual budgets, optional probes and saving results. The fixture uses a disposable loopback endpoint.

From the repository root, run `node scripts/workbench-smoke.cjs <path-to-installed-playwright-module> <path-to-existing-python>`. The check starts a disposable workbench and model endpoint on loopback ports. Use the installed Chromium for that Playwright version. This covers the connection screen, theme persistence, composing a message, file edits and approvals.

Run `node scripts/agent-workbench-smoke.cjs <path-to-installed-playwright-module> <path-to-existing-python>` for role creation, native source inspection and editing, exports, team messaging and role-specific session history. To use the original single-argument commands, start `scripts/workbench_fixture.py` manually for each check. The native routing tests send requests to a disposable loopback model endpoint to inspect the actual role instructions, tools and Skill content.

The slash-command browser check starts Agent Lab and a scripted HTTP model on disposable loopback ports. Run `node scripts/slash-workbench-smoke.cjs <path-to-installed-playwright-module> <path-to-existing-python>` to exercise keyboard and mouse selection, role scope, one-turn modes and creation from chat.

Run `node scripts/layout-workbench-smoke.cjs <path-to-installed-playwright-module> <path-to-existing-python>` for panel sizing, saved dimensions, keyboard handles and narrow viewports. Run `node scripts/team-activity-smoke.cjs <path-to-installed-playwright-module> <path-to-existing-python>` for team progress and approvals across conversations.

Run `node scripts/team-clarification-smoke.cjs <path-to-installed-playwright-module> <path-to-existing-python>` for a team question, deferred and submitted answers, the resumed assignment and follow-up suggestions after a reload.

The slash-command check also learns a policy, saves a request, audits it from a fresh chat and opens the downloaded report offline. An optional third argument saves the fictional example HTML at a new output path. Run `node scripts/project-workbench-smoke.cjs <path-to-installed-playwright-module> <path-to-existing-python>` for project filters, moving conversations and transcript isolation.

Run `node scripts/goal-workbench-smoke.cjs <path-to-installed-playwright-module> <path-to-existing-python>` for the persistent goal and context-handoff check. The fixture runs a disposable release and independently reads its loopback endpoint. Add `--unattended` to exercise an operator-authorized target.

For an Agent Lab-driven change, follow the [local iteration guide and Computer Use proposal](harness-development.md).

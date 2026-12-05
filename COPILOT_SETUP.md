# Use Copilot with Agent Lab

## Update an existing checkout

Place the downloaded migration ZIP in the destination repository root. Give Copilot the following instruction in VS Code.

```text
Port all Agent Lab v0.13.1 changes into this destination repository. Use the downloaded local BAT-Agent-migration-v0.13.1.zip and its adjacent .sha256 file. Read AGENTS.md, inspect Git status and identify the installed version. Compare SHA-256, extract to a fresh sibling directory and run package_tools.py verify with the existing approved Python. Read START-HERE.md, CHANGES.txt and the applicable stage inventories.

Apply M14 from v0.13.0, M13 then M14 from v0.12.0, or follow the included table for an older baseline. Stop Agent Lab, back up private configuration and stopped runtime state separately, and preview each stage. Reconcile overlaps in a separate merge directory, including any earlier local Issue discovery patch or custom workbench UI. Preserve the destination's model connections, credential references, chats, Teams, workspaces, private agents, private Skills and local settings.

Merge the shared source, prompts, agent and Skill definitions and resources, UI assets, configuration templates, dependencies and tests into tracked destination paths. Record this requirement in the destination AGENTS.md. Resolve startup, imports and resources from the destination checkout and use its normal Git review and commit process. Keep credentials and runtime data in the destination's usual stores.

Verify from a fresh checkout of the destination commit with the ZIP, extracted package, merge directory and source checkout unavailable. Use the installed Python, Playwright and Edge and the destination's approved configuration. Start Agent Lab and confirm /health reports 0.13.1. Run one workbench smoke check and the focused Issue and tool-loop checks. Keep environment installation outside this migration.

Exercise this release's three workflows. In the revised workbench, expand a team, open a task or member and return to the original draft. In Source control, select an Issue once to see its description and hand it directly to a Team. Ask about the same Issue in a normal chat and confirm that Activity shows the matching read or attempted alternate route and the answer cites the observed source. From a normal chat request a known QueryBench query, approve the shown browser action and use Return to Agent if sign-in is requested. Compare one fresh observed result with the operator's expected value. When approved GitHub access is available, use the workspace's Issue #9 for the live Issue check.

Report the destination commit, applied stages, resolved conflicts and actual results. Record fixture checks separately from the target model, private GitHub and QueryBench checks. Remove the transfer materials after acceptance and retain the separate rollback backups.
```

The package includes the local merge and rollback tools, stage inventories and verification steps. [v0.13.1 migration guide](docs/updates/v0.13.1.md)

## First setup

Read `AGENTS.md` and `docs/setup.md`. Check the project's existing Python with `scripts/check_environment.py`, start Agent Lab and check `/health`. Open a disposable workspace to verify editor reads and writes. Enter any required credentials directly in the workbench. Run the saved connection's text and tool checks and record which checks reached a real endpoint.

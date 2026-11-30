# M2 · Coordinate a project team

Base [`ab67cddca41c1aa55e70fa3e28b36ec1a7ebcf74`](https://github.com/XiaoyangSu-Sam/BAT-Agent-Workbench/commit/ab67cddca41c1aa55e70fa3e28b36ec1a7ebcf74) → target [`8a66574db2acdeaf2559574fcff3a29b52f1b637`](https://github.com/XiaoyangSu-Sam/BAT-Agent-Workbench/commit/8a66574db2acdeaf2559574fcff3a29b52f1b637). This milestone has 33 numbered patches.

## Paste into Copilot

```text
Read the destination AGENTS.md and verify the milestone base and target. Preview the numbered diff using the current BAT Python. For conflicts, stage local originals outside the checkout and merge the intended changes into those copies. Preserve approved local integrations and settings. Stop BAT and apply the reviewed update with a fresh private backup. Transfer the team runtime. Use a disposable workspace and the existing model connection. Bind a registered specialist to the team’s Coding profile. Ask Product Manager to hand an approved plan to Coding, open the resulting member run, and return feedback from Reviewer and Challenger. Prepare the local release draft from their independent reviews and passing tests on the current revision. Confirm that a proposal changing acceptance conditions requires a user decision. Collect Team attempts and compare all four sources. Record the checks and distinguish offline fixture results from live observations. Keep private configuration and logs in the destination environment.
```

## Prepare and apply

Use a new transfer, backup and optional merge directory for each milestone. With one text file, copy `portable_update.py` and the milestone text outside the destination, then unpack. If your transfer already contains UPDATE.json and the numbered patches, go directly to preview.

```powershell
$BatPython = Read-Host "Full path to the existing BAT python.exe"
$Checker = Read-Host "Full path to portable_update.py"
$Transfer = Read-Host "New transfer folder for this milestone"
$Destination = Read-Host "Existing BAT checkout"
$Backup = Read-Host "New private backup folder"
$Text = Read-Host "Path to the milestone text file"
& $BatPython -X utf8 $Checker unpack $Text $Transfer
if ($LASTEXITCODE) { throw "Unpacking failed." }
& $BatPython $Checker preview $Transfer $Destination
if ($LASTEXITCODE) { throw "Preview failed." }
```

Stop BAT. When preview shows no conflicts, apply. If it reports a conflict, use the staged merge procedure in [the transfer guide](../TEXT-UPDATES.md) before running the apply command. Supply each reviewed file explicitly and keep the original destination untouched until apply.

```powershell
& $BatPython $Checker apply $Transfer $Destination --backup $Backup --database
if ($LASTEXITCODE) { throw "The update needs attention." }
Set-Location -LiteralPath $Destination
& $BatPython scripts/check_environment.py
& $BatPython -m pytest -q agent_harness/tests/test_agent_teams.py agent_harness/tests/test_agent_teams_workflow.py
& $BatPython -m pytest -q
```

For rollback, stop BAT, then run `& $BatPython $Checker rollback $Backup $Destination --database`. Roll back the milestones in reverse order.

## Checksums

- Bootstrap: `800fed357809a691e3145815fece8afa62b917a6a8e89b598194f1570f7010c9`
- UPDATE.json: `100812e4e2f9f314f13590eb29f3a5ef647ebdde50271448afc124a2854a2bea`
- M2.txt: `f73a5a1c7fc3829aeb2b57702e2e575dec631e6baa198be7956023be35a57c88`

## Numbered changes

- [001.patch](001.patch) · Modify `AGENTS.md`
- [002.patch](002.patch) · Modify `CHANGELOG.md`
- [003.patch](003.patch) · Modify `COPILOT_SETUP.md`
- [004.patch](004.patch) · Modify `README.md`
- [005.patch](005.patch) · Modify `SOURCE-MANIFEST.json`
- [006.patch](006.patch) · Modify `agent_harness/__init__.py`
- [007.patch](007.patch) · Modify `agent_harness/runtime/manager.py`
- [008.patch](008.patch) · Modify `agent_harness/server.py`
- [009.patch](009.patch) · Modify `agent_harness/static/agents.css`
- [010.patch](010.patch) · Modify `agent_harness/static/agents.js`
- [011.patch](011.patch) · Modify `agent_harness/static/app.js`
- [012.patch](012.patch) · Modify `agent_harness/static/index.html`
- [013.patch](013.patch) · Add `agent_harness/static/teams.js`
- [014.patch](014.patch) · Modify `agent_harness/static/ui.js`
- [015.patch](015.patch) · Modify `agent_harness/store.py`
- [016.patch](016.patch) · Add `agent_harness/team_revision.py`
- [017.patch](017.patch) · Add `agent_harness/team_routes.py`
- [018.patch](018.patch) · Add `agent_harness/team_tools.py`
- [019.patch](019.patch) · Add `agent_harness/teams.py`
- [020.patch](020.patch) · Add `agent_harness/tests/test_agent_teams.py`
- [021.patch](021.patch) · Add `agent_harness/tests/test_agent_teams_workflow.py`
- [022.patch](022.patch) · Add `agent_harness/tests/test_team_workbench_ui.py`
- [023.patch](023.patch) · Modify `docs/agent-profiles.md`
- [024.patch](024.patch) · Add `docs/agent-teams.md`
- [025.patch](025.patch) · Modify `docs/development.md`
- [026.patch](026.patch) · Modify `docs/existing-environment.md`
- [027.patch](027.patch) · Add `docs/updates/v0.8.0.md`
- [028.patch](028.patch) · Modify `pyproject.toml`
- [029.patch](029.patch) · Add `scripts/agent-workbench-smoke.cjs`
- [030.patch](030.patch) · Modify `scripts/check_environment.py`
- [031.patch](031.patch) · Modify `uv.lock`
- [032.patch](032.patch) · Modify `web/package-lock.json`
- [033.patch](033.patch) · Modify `web/package.json`

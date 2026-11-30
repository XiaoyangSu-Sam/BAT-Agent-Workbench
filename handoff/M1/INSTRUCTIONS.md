# M1 · Create role-specific agents

Base [`7b0bab4c09b8fa2abab6f78f06a3f45cad16bcef`](https://github.com/XiaoyangSu-Sam/BAT-Agent-Workbench/commit/7b0bab4c09b8fa2abab6f78f06a3f45cad16bcef) → target [`ab67cddca41c1aa55e70fa3e28b36ec1a7ebcf74`](https://github.com/XiaoyangSu-Sam/BAT-Agent-Workbench/commit/ab67cddca41c1aa55e70fa3e28b36ec1a7ebcf74). This milestone has 31 numbered patches.

## Paste into Copilot

```text
Read the destination AGENTS.md and verify the milestone base and target. Preview the numbered diff using the current BAT Python. For conflicts, stage local originals outside the checkout and merge the intended changes into those copies. Preserve approved local integrations and settings. Stop BAT and apply the reviewed update with a fresh private backup. Transfer specialist profiles. Start an Agent Builder conversation, ask for a read-only code navigator, inspect the tool and Skill bindings, and open the saved role in a fresh conversation. Export the same role to Claude Code, Codex and VS Code Copilot. Collect fresh standalone Coding attempts under the M0 protocol. Record the checks and distinguish offline fixture results from live observations. Keep private configuration and logs in the destination environment.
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
& $BatPython -m pytest -q agent_harness/tests/test_agent_profiles.py
```

For rollback, stop BAT, then run `& $BatPython $Checker rollback $Backup $Destination --database`. Roll back the milestones in reverse order.

## Checksums

- Bootstrap: `800fed357809a691e3145815fece8afa62b917a6a8e89b598194f1570f7010c9`
- UPDATE.json: `6aa555b17319e3c9c74a1013c9468d39b2327bfc40175bd96dc8e7ff29db2ca2`
- M1.txt: `f7ab610983fd737f0ca5b38a44ec19cd514e79f73e81a322e35e823845a43571`

## Numbered changes

- [001.patch](001.patch) · Modify `CHANGELOG.md`
- [002.patch](002.patch) · Modify `README.md`
- [003.patch](003.patch) · Modify `SOURCE-MANIFEST.json`
- [004.patch](004.patch) · Modify `agent_harness/__init__.py`
- [005.patch](005.patch) · Add `agent_harness/agent_formats.py`
- [006.patch](006.patch) · Add `agent_harness/agent_profiles.py`
- [007.patch](007.patch) · Add `agent_harness/agent_routes.py`
- [008.patch](008.patch) · Add `agent_harness/agent_tools.py`
- [009.patch](009.patch) · Modify `agent_harness/hub_routes.py`
- [010.patch](010.patch) · Modify `agent_harness/runtime/context.py`
- [011.patch](011.patch) · Modify `agent_harness/runtime/files.py`
- [012.patch](012.patch) · Modify `agent_harness/runtime/manager.py`
- [013.patch](013.patch) · Modify `agent_harness/runtime/paths.py`
- [014.patch](014.patch) · Modify `agent_harness/runtime/tools.py`
- [015.patch](015.patch) · Modify `agent_harness/runtime/turn.py`
- [016.patch](016.patch) · Modify `agent_harness/server.py`
- [017.patch](017.patch) · Add `agent_harness/static/agents.css`
- [018.patch](018.patch) · Add `agent_harness/static/agents.js`
- [019.patch](019.patch) · Modify `agent_harness/static/app.js`
- [020.patch](020.patch) · Modify `agent_harness/static/index.html`
- [021.patch](021.patch) · Modify `agent_harness/static/ui.js`
- [022.patch](022.patch) · Modify `agent_harness/static/workspace.js`
- [023.patch](023.patch) · Modify `agent_harness/store.py`
- [024.patch](024.patch) · Add `agent_harness/tests/test_agent_profiles.py`
- [025.patch](025.patch) · Add `docs/agent-profiles.md`
- [026.patch](026.patch) · Modify `pyproject.toml`
- [027.patch](027.patch) · Modify `scripts/check_environment.py`
- [028.patch](028.patch) · Modify `scripts/workbench-smoke.cjs`
- [029.patch](029.patch) · Modify `uv.lock`
- [030.patch](030.patch) · Modify `web/package-lock.json`
- [031.patch](031.patch) · Modify `web/package.json`

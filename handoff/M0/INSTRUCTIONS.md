# M0 · Benchmark the existing General agent

Base [`a2de71f947ced57f5641402a711b15277d076518`](https://github.com/XiaoyangSu-Sam/BAT-Agent-Workbench/commit/a2de71f947ced57f5641402a711b15277d076518) → target [`7b0bab4c09b8fa2abab6f78f06a3f45cad16bcef`](https://github.com/XiaoyangSu-Sam/BAT-Agent-Workbench/commit/7b0bab4c09b8fa2abab6f78f06a3f45cad16bcef). This milestone has 59 numbered patches.

## Paste into Copilot

```text
Read the destination AGENTS.md and verify the milestone base and target. Preview the numbered diff using the current BAT Python. For conflicts, stage local originals outside the checkout and merge the intended changes into those copies. Preserve approved local integrations and settings. Stop BAT and apply the reviewed update with a fresh private backup. Transfer the evaluation pack first. Keep the existing v0.7.7 runtime. List the 13 tasks and use docs/offline-evaluation.md to freeze real General and signed-in VS Code Copilot IDE attempts in separate workspaces before any runtime upgrade. Grade and retain the raw operator records and report. Record the checks and distinguish offline fixture results from live observations. Keep private configuration and logs in the destination environment.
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
& $BatPython scripts/evaluation/offline_eval.py list
& $BatPython -m pytest -q agent_harness/tests/test_offline_evaluation.py agent_harness/tests/test_portable_update.py
```

For rollback, stop BAT, then run `& $BatPython $Checker rollback $Backup $Destination --database`. Roll back the milestones in reverse order.

## Checksums

- Bootstrap: `800fed357809a691e3145815fece8afa62b917a6a8e89b598194f1570f7010c9`
- UPDATE.json: `86f26156bca98bf5eda57bd5f5d56ff86e246f64b3698b74c1c0694cccd09e8a`
- M0.txt: `206884ee3696efd50a960d4611370addc0271cf77a72dd1b2de6a9f515871bc1`

## Numbered changes

- [001.patch](001.patch) · Modify `.gitattributes`
- [002.patch](002.patch) · Modify `README.md`
- [003.patch](003.patch) · Modify `SOURCE-MANIFEST.json`
- [004.patch](004.patch) · Add `agent_harness/tests/test_offline_evaluation.py`
- [005.patch](005.patch) · Add `agent_harness/tests/test_portable_update.py`
- [006.patch](006.patch) · Add `docs/offline-evaluation.md`
- [007.patch](007.patch) · Add `docs/text-updates.md`
- [008.patch](008.patch) · Add `scripts/evaluation/SOURCES.md`
- [009.patch](009.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/book-store/checks.py`
- [010.patch](010.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/book-store/instructions.md`
- [011.patch](011.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/book-store/starter/book_store.py`
- [012.patch](012.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/bowling/checks.py`
- [013.patch](013.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/bowling/instructions.md`
- [014.patch](014.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/bowling/starter/bowling.py`
- [015.patch](015.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/dominoes/checks.py`
- [016.patch](016.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/dominoes/instructions.md`
- [017.patch](017.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/dominoes/starter/dominoes.py`
- [018.patch](018.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/grade-school/checks.py`
- [019.patch](019.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/grade-school/instructions.md`
- [020.patch](020.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/grade-school/starter/grade_school.py`
- [021.patch](021.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/list-ops/checks.py`
- [022.patch](022.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/list-ops/instructions.md`
- [023.patch](023.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/list-ops/starter/list_ops.py`
- [024.patch](024.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/phone-number/checks.py`
- [025.patch](025.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/phone-number/instructions.md`
- [026.patch](026.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/phone-number/starter/phone_number.py`
- [027.patch](027.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/pig-latin/checks.py`
- [028.patch](028.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/pig-latin/instructions.md`
- [029.patch](029.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/pig-latin/starter/pig_latin.py`
- [030.patch](030.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/simple-linked-list/checks.py`
- [031.patch](031.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/simple-linked-list/instructions.md`
- [032.patch](032.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/simple-linked-list/starter/simple_linked_list.py`
- [033.patch](033.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/transpose/checks.py`
- [034.patch](034.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/transpose/instructions.md`
- [035.patch](035.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/transpose/starter/transpose.py`
- [036.patch](036.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/wordy/checks.py`
- [037.patch](037.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/wordy/instructions.md`
- [038.patch](038.patch) · Add `scripts/evaluation/cases/aider-polyglot-python/wordy/starter/wordy.py`
- [039.patch](039.patch) · Add `scripts/evaluation/cases/multifile-regressions/receipt-export/checks.py`
- [040.patch](040.patch) · Add `scripts/evaluation/cases/multifile-regressions/receipt-export/instructions.md`
- [041.patch](041.patch) · Add `scripts/evaluation/cases/multifile-regressions/receipt-export/starter/amounts.py`
- [042.patch](042.patch) · Add `scripts/evaluation/cases/multifile-regressions/receipt-export/starter/export.py`
- [043.patch](043.patch) · Add `scripts/evaluation/cases/multifile-regressions/stock-reservation/checks.py`
- [044.patch](044.patch) · Add `scripts/evaluation/cases/multifile-regressions/stock-reservation/instructions.md`
- [045.patch](045.patch) · Add `scripts/evaluation/cases/multifile-regressions/stock-reservation/starter/orders.py`
- [046.patch](046.patch) · Add `scripts/evaluation/cases/multifile-regressions/stock-reservation/starter/reservations.py`
- [047.patch](047.patch) · Add `scripts/evaluation/cases/multifile-regressions/window-report/checks.py`
- [048.patch](048.patch) · Add `scripts/evaluation/cases/multifile-regressions/window-report/instructions.md`
- [049.patch](049.patch) · Add `scripts/evaluation/cases/multifile-regressions/window-report/starter/instants.py`
- [050.patch](050.patch) · Add `scripts/evaluation/cases/multifile-regressions/window-report/starter/report.py`
- [051.patch](051.patch) · Add `scripts/evaluation/catalog.json`
- [052.patch](052.patch) · Add `scripts/evaluation/grading.py`
- [053.patch](053.patch) · Add `scripts/evaluation/offline_eval.py`
- [054.patch](054.patch) · Add `scripts/evaluation/pydantic_report.py`
- [055.patch](055.patch) · Add `scripts/evaluation/python-LICENSE.txt`
- [056.patch](056.patch) · Add `scripts/evaluation/records.py`
- [057.patch](057.patch) · Add `scripts/evaluation/specs-LICENSE.txt`
- [058.patch](058.patch) · Add `scripts/evaluation/verify_submission.py`
- [059.patch](059.patch) · Add `scripts/portable_update.py`

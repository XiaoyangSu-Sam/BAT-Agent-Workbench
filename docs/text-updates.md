# Apply a text update on Windows

Use the same Python 3.11+ interpreter that already runs Agent Lab. The destination needs local files and a writable project folder. The numbered patches, checker and workbench run with existing software. Only the maintainer's `build` command uses Git.

1. Stop Agent Lab and save your edits. For a text-only handoff, copy the supplied checker into `portable_update.py` and the entire milestone text into a separate UTF-8 file such as `M0.txt`. Place both outside the project. Each milestone text contains its index, numbered patches and the required release sources. Use the existing Agent Lab interpreter to expand it.

```powershell
$BatPython = Read-Host "Full path to the existing Agent Lab python.exe"
$Checker = Read-Host "Full path to the copied portable_update.py"
$Expected = (Read-Host "Published SHA-256 for portable_update.py").Trim()
$Body = [IO.File]::ReadAllText($Checker).Replace("`r`n", "`n")
if (-not $Body.EndsWith("`n")) { $Body += "`n" }
[IO.File]::WriteAllText($Checker, $Body, [Text.UTF8Encoding]::new($false))
if ((Get-FileHash -LiteralPath $Checker -Algorithm SHA256).Hash -ne $Expected) { throw "The checker hash differs." }
$Milestone = Read-Host "Full path to the milestone text file"
$Transfer = Read-Host "Full path for a new transfer folder"
& $BatPython $Checker unpack $Milestone $Transfer
if ($LASTEXITCODE -ne 0) { throw "Check the milestone text." }
```

   `unpack` accepts common Windows text line endings and a UTF-8 BOM. It checks the index, filenames, part numbering and every patch checksum before creating the transfer folder. If you already have the individual files, use their folder as `$Transfer` and proceed from the verified checker. When copying a numbered part directly, preserve its final newline and all spaces in the patch.

2. Compare the extracted index with the published SHA-256. Choose a new, private backup folder outside the project and transfer directories. It can contain local source and conversations. Preview the effect on this checkout.

```powershell
$Expected = (Read-Host "Published SHA-256 for UPDATE.json").Trim()
if ((Get-FileHash -LiteralPath "$Transfer/UPDATE.json" -Algorithm SHA256).Hash -ne $Expected) { throw "The index hash differs." }
$Destination = Read-Host "Full path to the Agent Lab checkout"
$Backup = Read-Host "New private backup folder for this milestone"
& $BatPython $Checker preview $Transfer $Destination
if ($LASTEXITCODE -ne 0) { throw "Check the update files." }
```

3. A `ready` file matches the expected base. An `already applied` file matches the delivered version. If every row has one of these states, apply the update directly.

```powershell
& $BatPython $Checker apply $Transfer $Destination --backup $Backup --database
if ($LASTEXITCODE -ne 0) { throw "The update needs attention." }
```

4. If the preview lists a `conflict`, create a private merge folder outside the project, transfer and backup directories. The command copies the current destination version of each conflicting file into `files` under that folder. An already deleted local file starts absent. The live project remains available in its original state during review.

```powershell
$Merge = Read-Host "New private merge folder for this milestone"
& $BatPython $Checker stage $Transfer $Destination --merge-dir $Merge
if ($LASTEXITCODE -ne 0) { throw "Check the merge folder and transfer." }
```

   Use each conflicting path's numbered diff in `UPDATE.json` to merge the update into its copy under `$Merge/files`. Preserve local context handling, execution policies, Skills, model connections and project-specific integrations. To retain a local variant, leave its staged copy as it is. To resolve a file as deleted, remove its staged copy. To restore an absent file, create it at its staged path. Keep the merge folder and its contents private.

   Preview the resolutions. List each reviewed path once with `--merged` on the apply command. Replace the example path with the relative paths from your preview. Apply backs up the exact pre-update bytes before installing any reviewed change.

```powershell
& $BatPython $Checker preview $Transfer $Destination --merge-dir $Merge
if ($LASTEXITCODE -ne 0) { throw "Review the reported differences." }
& $BatPython $Checker apply $Transfer $Destination --merge-dir $Merge --merged agent_harness/runtime/context.py --backup $Backup --database
if ($LASTEXITCODE -ne 0) { throw "The update needs attention." }
```

   If a destination file changed during review, use a new staging folder and review the latest bytes. To repeat a completed apply, reuse its original merge folder, backup and reviewed paths. For a separate milestone, use fresh folders.

5. Run `& $BatPython "$Destination/scripts/check_environment.py"` and the milestone acceptance checks. The database option saves a consistent copy of the stopped SQLite database, including committed WAL content. The application performs its additive schema migration when next started. For a customized build, retain the upstream index as a reference and regenerate its local source manifest with the destination's established packaging procedure before redistribution.

To roll back this milestone, stop Agent Lab. The command verifies the destination and preserves later source edits by reporting conflicts. With `--database` it archives the current database in the backup before restoring the old schema and conversations. If only source needs restoring, omit that flag. Roll back multiple milestones newest first.

```powershell
& $BatPython $Checker rollback $Backup $Destination --database
```

## English prompt for the destination coding assistant

```text
Read the destination AGENTS.md. Use the fixed source revision and change index in this handoff. If the repository is unreachable, verify the checker, unpack the single milestone text and compare its extracted index with the published hash. Preview the transfer using the project's existing Python. Stage conflicts in a private merge folder outside the project. Edit and review its copies against the numbered diffs, preserving local features and credentials. Apply the explicit reviewed paths with a new private backup. Run the stated milestone checks and report actual results. Use the existing installed dependencies and frontend assets. Label offline fixture results and runs against the approved model endpoint and the actual VS Code Copilot Agent.
```

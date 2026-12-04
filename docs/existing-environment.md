# Update an existing Agent Lab installation

Download the cumulative `BAT-Agent-migration-v0.12.0.zip` and its SHA-256 file from the GitHub release. Place both files in the destination root. An installation on v0.11.4 applies M12. From v0.11.3, apply M11 followed by M12. Earlier supported baselines use the preceding stages in the same ZIP. Copilot works from the local package and the destination checkout. [GitHub download](https://github.com/XiaoyangSu-Sam/BAT-Agent-Workbench/releases/download/v0.12.0/BAT-Agent-migration-v0.12.0.zip) · [Stage selection and verification](updates/v0.12.0.md)

If you are applying a historical package, follow its included instructions. [v0.11.0](updates/v0.11.0.md) · [v0.10.0](updates/v0.10.0.md) · [v0.8.0](updates/v0.8.0.md) · [v0.7.7](updates/v0.7.7.md) · [v0.7.6](updates/v0.7.6.md)

A source clone or downloaded source tree can also supply files for the full-source update below. Merge the changes into the destination repository and commit them there. Run the final checks from a fresh checkout of that commit with the source tree, archive and staging directories unavailable.

## Before the update

Stop Agent Lab and save your edits. Back up the installation and local data outside the repository. Include `config/*.yaml`, custom Skills, workspace files and the complete stopped `.harness/` directory. SQLite may keep recent writes in files alongside the database. Check the release guide for schema changes before starting the new version.

## Apply the source changes

For an extracted release, follow the [deployment helper instructions](setup.md#update-or-replace-an-existing-folder). The helper verifies source hashes and previews changes before applying them.

For a manual update, review the changed-file list for the release and merge any local edits. Keep the runtime, bundled UI assets, package metadata and example configuration from the same version. Keep your active configuration, Python environment, Git settings, project instructions, workspace and custom Skills. Release hashes describe the original files and will differ for files that you customize.

## Check and start

From the updated source root, run both commands with the same Python 3.11+ interpreter.

```powershell
$BatPython = Read-Host "Full path to the project's python.exe"
& $BatPython scripts/check_environment.py
```

When the report shows `"ok": true`, start the server.

```powershell
& $BatPython -m agent_harness
```

If dependencies are missing or incompatible, use the [installation steps](setup.md). Open the [local workbench](http://127.0.0.1:8765) and run the [startup checklist](deployment-checklist.md). To roll back a release with a database change, stop the server and restore the previous source and its matching state backup.

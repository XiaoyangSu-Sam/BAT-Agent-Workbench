# Run Agent Lab for a user

Use this guide to configure, start or check an Agent Lab installation. Work from the destination checkout containing `pyproject.toml`, `agent_harness/` and `config/`. A chat can use a separate file workspace.

For a downloaded cumulative migration ZIP, use the [offline Copilot instructions](COPILOT_SETUP.md#update-an-existing-checkout).

## Check the environment

Use the project's approved Python 3.11 or later. From the checkout root, point `$AgentPython` to its full path and run the environment check.

```powershell
$AgentPython = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $AgentPython scripts/check_environment.py
```

Continue when the report shows `"ok": true`. Use the project's approved package source or local wheel directory for missing dependencies. See the [offline setup instructions](docs/setup.md).

## Configure the model

Reuse an approved connection when available. The workbench saves named connections and the selected default in `config/model.yaml`. For manual setup, copy `config/model.yaml.example` if the local file is missing. Set the endpoint and the provider's model ID in the chosen connection. Use an environment credential reference, such as `$LLM_API_KEY`, when the endpoint requires authentication. Keep credentials out of chat, command logs and Git.

On startup, Agent Lab migrates named connections from a legacy `config/environment.yaml` and preserves their IDs and credential references. Read the [configuration reference](docs/configuration-api.md) before editing a live configuration. For a transferred change, put its source, prompts and resources in the destination repository and verify a fresh checkout that runs independently of the transfer files. [Updating in place](docs/existing-environment.md)

## Start and verify

Start from the destination checkout and keep the server terminal open.

```powershell
& $AgentPython -m agent_harness --root .
```

From a second terminal, check the service. If the instance uses a custom port, pass `--port` during startup and use that port in the health URL.

```powershell
Invoke-RestMethod 'http://127.0.0.1:8765/health' | Select-Object status, version
```

Open the workbench and confirm the active workspace. Use **Test connection** for a live text request and **Test current model** for the checks supported by the selected model. Use `--demo` for a scripted offline check. [Connection diagnostics](docs/connections.md)

Report the checkout root, launch command, active workspace, service URL, observed version and the checks that ran. For a model failure, report whether the endpoint, model ID or credential availability needs attention. Stop temporary test instances with Ctrl+C.

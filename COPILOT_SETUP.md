# Set up BAT Agent with a coding assistant

Open the BAT Agent checkout in your editor. Give the assistant the following prompt.

```text
Read AGENTS.md and docs/setup.md. Check the project's Python interpreter
with scripts/check_environment.py. If dependencies are missing, identify
them and follow the installation steps for this environment.

Start BAT Agent, check /health and open the workspace without a model.
Use a disposable file to verify that the editor can open and save it.
Report the version and the checks you ran. Keep credentials, local
configuration, conversations and workspace data out of commits and logs.
```

Enter the endpoint, model ID and any API key directly in the workbench. **Test connection** checks a text reply. **Test model and tools** checks whether a saved model can call a tool and use its result. To update from v0.7.4, use the [v0.7.5 changed-file list and update prompt](docs/updates/v0.7.5.md).

To add JupyterHub execution to a customized v0.7.5 checkout, use the [v0.7.6 incremental update prompt](docs/updates/v0.7.6.md).

To add portable Skill import to a v0.7.6 checkout, use the [v0.7.7 Copilot prompt and checks](docs/updates/v0.7.7.md).

To transfer the coding comparison, specialist definitions and team runtime from v0.7.7, use the [v0.8.0 milestone prompts and changed-file index](docs/updates/v0.8.0.md). Each milestone has a numbered text bundle and a verified base revision.

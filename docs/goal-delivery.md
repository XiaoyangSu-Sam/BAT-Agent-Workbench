# Project verification and deployment for goals

`/goal --local <objective>` requires a successful check on the current checkout. `/goal <objective>` and `/goal --deploy <objective>` also require a deployment and a live health check. Agent Lab records each stage in its local SQLite database. The agent closes the goal after assessing the requested outcome against those receipts.

## Connect an existing release pipeline

1. Copy `config/delivery.yaml.example` to `config/delivery.yaml` in the Agent Lab installation. Enter the exact path of the checkout used by this goal as a key under `projects`. Relative project keys resolve from the Agent Lab installation directory. An absolute project path works as well.
2. Set `verify` to the project's acceptance or test command. A custom check returns zero only when the acceptance conditions pass. For a recognized pytest or unittest command, Agent Lab also looks for a positive number of passing tests in the output. Leave `verify` out to run a discovered Python suite with Agent Lab's configured interpreter. Configure an explicit verification command for another language or a project with custom discovery.
3. Set `target` to a stable, recognizable name. The name identifies the physical target across this Agent Lab installation. Give every checkout that publishes to the same endpoint the exact same name, including capitalization. Give separate environments distinct names. Set `deploy` to one invocation of your existing release entry point. Pass the full argument `{revision}` to label the deployed artifact or release in the target's own metadata. The pipeline must deploy the exact contents of the selected working tree, including any verified uncommitted source.
4. Set `health` to the command that checks the actual service. Have it exercise the required behavior, read the running revision from the target, and print one line in the form `BAT_DEPLOYED_REVISION=<observed revision>` to stdout. Return a nonzero exit code on a failed health check. Keep the revision line within the configured output limit. Agent Lab compares that value to the submitted revision.

For example, a service can expose its release metadata on an authenticated status endpoint. The release driver publishes the source fingerprint with the application. Its health command requests that endpoint, checks a representative feature and prints the fingerprint from the response. A general HTTP 200 response cannot establish which revision is running.

The arrays in the configuration file contain executable arguments. Agent Lab runs them from the selected project root with its existing process timeout, environment filtering and output limits. The whole first argument `{python}` selects Agent Lab's configured Python interpreter. The whole argument `{revision}` carries Agent Lab's source fingerprint. Other arguments are literal. Commands, target addresses and credentials belong in operator-controlled configuration or the deployment system. Use the release system's existing credentials and keep secret values out of command arguments and output.

The fingerprint covers Git HEAD when available and the contents of project files visible to Agent Lab, including new and uncommitted source. A project copied without its Git metadata still uses the file-content fingerprint. Git metadata, virtual environments, dependency directories, Agent Lab state, test caches, protected secret files and links are excluded from file traversal. Put build output outside the inspected source tree or in an existing excluded runtime directory. A detected source or policy change during a stage invalidates that result.

## Choose the deployment approval

By default, `approval: confirm` prompts for the fixed deployment target, revision and command. Verification and health checks follow the chat's execution approval settings.

For a target the operator has authorized for hands-off release, set `approval: preauthorized` and `driver_sha256` in the private configuration. The two commands below use the same external Python driver.

```yaml
deploy: ["{python}", "-I", "/approved-operations/release.py", "publish", "staging", "{revision}"]
health: ["{python}", "-I", "/approved-operations/release.py", "health", "staging"]
```

Use an absolute driver path appropriate to the host. The approved interpreter and reviewed driver must reside outside the editable checkout. Calculate the driver's SHA256 with `Get-FileHash -Algorithm SHA256` on Windows or `sha256sum` on Linux. Agent Lab checks that digest and starts the interpreter in isolated mode. Keep deployment routing, target checks and code loaded by the driver under operator control. The driver can invoke the existing release system using its fixed target and the selected checkout as input. The Agent Lab workspace file tools protect the installation's active delivery configuration. Processes still have the permissions of the OS account that runs Agent Lab.

An unattended submission requires a trusted chat or an existing chat execution grant. An **Always ask** chat continues to prompt. A confirmed deployment and an unattended deployment both record the authorization used for that submission. Selecting a remote JupyterHub target or a role without local command permission removes the local goal delivery tools.

## Inspect and recover a release

The activity stream shows the tool output, exit code and revision. Goal receipts persist across rounds, pauses and restarts. Agent Lab commits the dispatch record before starting the release process.

| Observed state | Next action |
| --- | --- |
| Verification failed or source changed | Inspect the failing command, repair the project and run verification on the current revision. |
| No target is configured | Add the matching checkout, target, deploy and health entries to the installation's private configuration, then resume the goal. |
| The deployment returned success | Run the live health check. Agent Lab uses the existing successful receipt to prevent a second submission of that revision. |
| The release was interrupted, timed out or returned a nonzero exit code after starting | Run the live health check against the attempted revision. A matching, healthy target reconciles the original dispatch. |
| The target is temporarily unavailable | Restore access and repeat the health check. A successful reconciliation avoids a duplicate release. |
| An uncertain release still fails the live check | Inspect the deployment system. If a fresh submission is warranted, verify the current source and approve `retry_goal_deployment` once. This action requires a new operator decision for every retry. |
| A confirmed release is unhealthy and needs a code fix | Repair the code, verify the new revision, deploy it and run the live check again. |
| Another checkout has an uncertain release on this target | Reconcile the submission from its original workspace and delivery configuration. Other checkouts can verify their own source while the target is pending. |
| Another checkout has released a new version to this target | Its release supersedes the earlier live health receipt. The earlier goal would need a fresh deployment and health observation to certify its version again. |

Agent Lab records a successful health observation at the time it runs. The configured release system owns ongoing service monitoring.

# Offline coding comparison

Run the established General workflow and VS Code Copilot on the same tasks before changing Agent Lab. Add standalone Coding and Team results when those builds are available. The scoring pack runs on Windows with Python 3.11 or newer, without Git, network access or additional packages. Agent Lab uses its configured model connection during generation. Copilot uses its actual signed-in IDE session. Grading only needs the frozen records and a trusted copy of the pack.

## Trial design

The `aider-polyglot-python` group contains ten Python exercises at revision `7e0611e77b54e2dea774cdc0aa00cf9f7ed6144f`, with 208 upstream unittest checks. The `multifile-regressions` group contains three small projects with 15 checks covering activity windows, stock reservations and receipt CSV exports. Report the groups separately. These single-prompt trials use a selected subset and a local protocol. Official Aider leaderboard scores use their own protocol. [Exercise provenance and licenses](../scripts/evaluation/SOURCES.md)

Use one new workspace and one fresh conversation for every combination of case, source and trial number. Keep the same Python version, prompt, time limit and access to local tools. Rotate the source order across cases. Prefer the same visible model for a model-controlled comparison. Record the visible model, client build, and any routing differences when comparing products as deployed. Use a token limit only when every participant exposes comparable aggregate token usage. A first sweep is 26 attempts for General and Copilot, or 52 attempts for all four sources.

| Source identifier | What to run |
| --- | --- |
| `bat-general` | For M0, use the unmodified v0.7.7 Agent Lab instance and its normal new conversation. Run these evaluation scripts from a separate folder. Later General builds may delegate. Record the build and observed child-run count. |
| `bat-coding` | Create a new standalone Coding role conversation on a build supporting role selection. |
| `bat-team` | Create a fresh project team with its coordinator, Product Manager, Planner, Coding, Reviewer and Challenger. Send the one prompt to its General coordinator. Record all delegated runs and each participating model if they differ. |
| `copilot-ide` | Open only the candidate folder in a new VS Code window, select the local GitHub Copilot coding agent in Chat, and start a new conversation. Record the VS Code and Copilot versions, visible model and agent mode. A separate API client cannot supply this IDE measurement. [VS Code agent documentation](https://code.visualstudio.com/docs/agents/run/agent-harnesses) |

## Prepare and start

Run from a checkout containing the pack, or copy the whole `scripts/evaluation` directory to the operator machine. Keep the pack, control records, other attempts, answer keys and reports outside each candidate workspace. If the candidate can use an unrestricted shell, use a separate OS account or the product's workspace sandbox with access only to its candidate folder. A workspace path alone cannot enforce file or network isolation. Disable external research for each participant.

```powershell
$Python = Read-Host 'Full path to the approved python.exe'
$Eval = (Resolve-Path '.\scripts\evaluation\offline_eval.py').Path
$Study = Read-Host 'Full path for evaluation data outside the Agent Lab checkout'
$Case = 'book-store'
$Source = 'bat-general'
$Trial = 1
$Key = "$Case-$Source-$Trial"
$Workspace = Join-Path $Study "workspaces\$Key"
$Attempt = Join-Path $Study "attempts\$Key"

& $Python $Eval list
& $Python $Eval prepare $Case $Source --trial $Trial --workspace $Workspace --attempt $Attempt --budget-seconds 900
$Prompt = [IO.File]::ReadAllText((Join-Path $Attempt 'prompt.txt')).TrimEnd()
```

`prepare` requires two new directories. The candidate receives `TASK.md`, the starter sources and a small `ATTEMPT.json` binding. The private tests and upstream reference implementations are absent from that folder. The same English prompt is written for every source. Copy `$Prompt` exactly, give no hints, and withhold private check results until every paired attempt is frozen. Approval clicks may authorize ordinary workspace operations. Keep approval policy consistent and include waiting time.

Open the candidate workspace in the producing tool and prepare the conversation before starting the timer. In Agent Lab use **Open folder** with the absolute candidate path. In VS Code use **File → Open Folder** and open the Copilot Chat panel. Choose the model or deployment before timing.

```powershell
& $Python $Eval start $Attempt
```

Send the prompt immediately. Stop at the first final response or the time limit, whichever comes first. Save all edits and stop outstanding work before capture. In Agent Lab Team the limit covers the coordinator, all children, retries, review, typing and approval waits. Use the same total elapsed allowance as a single agent. Set Agent Lab's execution step limit and any per-request token settings in the actual Agent Lab configuration and hold them fixed across Agent Lab trials where available. The evaluator's time and optional total-token budget are declarations for the whole attempt. Enforce the deadline in the client or with a stopwatch. Agent Lab's per-response maximum tokens is a separate setting.

## Drive Agent Lab through its local API

The Agent Lab UI is sufficient. To exercise the same real conversations through the API, run this PowerShell in an operator shell with the variables above. The example uses the local Agent Lab page's process token only in memory. Keep the existing provider credentials in Agent Lab.

```powershell
$BatUrl = 'http://127.0.0.1:8765'
$Html = (Invoke-WebRequest -UseBasicParsing -Uri "$BatUrl/").Content
$Token = [regex]::Match($Html, '<meta name="harness-token" content="([^"]+)"').Groups[1].Value
if (-not $Token) { throw 'Unable to read the local Agent Lab page token.' }
$Headers = @{ 'X-Harness-Token' = $Token; Origin = $BatUrl }
function Invoke-BatPost($Route, $Body) {
    $Json = [Text.Encoding]::UTF8.GetBytes(($Body | ConvertTo-Json -Compress -Depth 5))
    Invoke-RestMethod -Method Post -Uri "$BatUrl$Route" -Headers $Headers -ContentType 'application/json' -Body $Json
}

$null = Invoke-BatPost '/api/workspace/open' @{ path = $Workspace }
if ($Source -eq 'bat-team') {
    $Team = Invoke-BatPost '/api/teams' @{ name = $Key }
    $SessionId = ($Team.members | Where-Object role_id -eq 'general').id
} elseif ($Source -eq 'bat-coding') {
    $SessionId = (Invoke-BatPost '/api/sessions' @{ title = $Key; role_id = 'coding' }).id
} elseif ($Source -eq 'bat-general') {
    $SessionId = (Invoke-BatPost '/api/sessions' @{ title = $Key }).id
} else {
    throw 'Use the VS Code IDE for a copilot-ide attempt.'
}
# For this API route, start the timer here instead of using the earlier start command.
& $Python $Eval start $Attempt
if ($LASTEXITCODE -ne 0) { throw 'Unable to start this attempt.' }
$RunId = (Invoke-BatPost "/api/sessions/$SessionId/runs" @{ prompt = $Prompt }).run_id
$State = Invoke-RestMethod -Uri "$BatUrl/api/runs/$RunId" -Headers $Headers
$State.status
```

Poll `GET /api/runs/{id}?after={last_event_seq}` until the final status, advancing through all pages. Review requested approvals in Agent Lab. At the deadline call `POST /api/runs/{id}/cancel` and wait for the active writers to stop. For Team, inspect `GET /api/teams/{id}`, follow every delegated run, and capture the actual shared workspace. For usage, sum provider-reported `token_usage` events from each distinct run once, and count `tool_started` events. Context-size estimates cannot substitute for billed or reported token counts. Keep run IDs as private references. [Agent Lab API conventions](configuration-api.md)

## Freeze the submission at its source

Capture on the machine containing the edited workspace **before** copying files elsewhere. This preserves intentional deletions and newly created files. The output contains the full UTF-8 text snapshot and SHA256 digests, so later edits to the workspace cannot affect a regrade. Remove incidental binary build outputs from the candidate folder before delivery. Known IDE, Git and Python cache directories are ignored. Other hidden paths, binary files, links, ambiguous Windows names and oversized files fail validation. The limits are 128 files, 1 MiB each, 4 MiB total.

```powershell
& $Python $Eval capture $Attempt --workspace $Workspace
```

Supply known metadata on that same capture command. For example, append `--model $ModelLabel --client-version $BuildLabel --run-ref $RunId`. Add `--input-tokens`, `--output-tokens`, `--total-tokens`, `--tool-calls` or `--delegated-runs` only with observed values. An omitted value stays unknown. Client version, model and usage are operator-reported. Without an override the elapsed duration is the measured interval from `start` to `capture`. If copying or approvals after the final response delayed capture, add `--elapsed-seconds` with the send-to-stop stopwatch reading. The report labels this timing as operator supplied. Use `--stop-reason time_limit` or `token_limit` when applicable.

A model that returned with incorrect or missing edits still has a submission. Capture it normally. If the model endpoint or IDE service was unavailable, record a short nonsecret description with `--provider-error`. This creates an infrastructure record. Retry as a new trial. Capture refuses to overwrite a frozen submission. A broken transfer or mismatched marker also fails closed. To move a trial to a grading machine, copy its whole operator attempt directory byte for byte, including `plan.json`, `prompt.txt`, `start.json` and `submission.json`. Keep the original until the destination grades it. The digests detect accidental alterations and bind the task, source, prompt, timing and frozen bytes. Source/model labels rely on the operator's observation.

## Grade and compare

```powershell
$Records = @(Get-ChildItem -LiteralPath (Join-Path $Study 'attempts') -Directory | ForEach-Object FullName)
$Report = Join-Path $Study 'comparison-01'
& $Python $Eval grade @Records --output $Report --timeout 30
Get-Content -LiteralPath (Join-Path $Report 'report.md') -Encoding UTF8
```

Each record starts a fresh interpreter in a new temporary project tree. The grader loads only the pinned unittest module with the expected positive test count. Active tests, solution-import failures, timeouts, provider failures and damaged submissions have separate evidence in `report.json`. The verification timeout is independent of the model's time budget. Use a trusted candidate or an appropriate OS sandbox when executing its Python. The subprocess uses the permissions of the grading account.

`report.md` shows each source, paired trial outcomes and observed timing/usage. `report.json` also contains failure details, source changes, model and client metadata, per-case and submission hashes, and the Python/verification settings. Entries with matching case, trial, prompt, rubric and declared budgets qualify for paired counts. Missing submissions, infrastructure errors and unknown adherence to a declared token budget stay out of paired counts. A functional pass outside a declared budget appears as a raw pass and misses the budget-qualified win. Missing observations stay visible. Supplying both attempts with the same case/source/trial produces an infrastructure error.

A `grade` exit code of 0 means every submitted solution passed its functional checks, 1 means at least one solution failed, and 2 means there was an infrastructure or input error. Read the qualified-pass column for budget adherence. Use a new output directory to regrade the same frozen inputs.

## Compare workbench workflows across builds

Use `workbench_trials.py` to record a matched baseline and candidate for a Writer case, a General request, a Coding fix or a Team handoff. Use fresh chats, identical fictional fixtures and one approved model configuration for all roles in the pair. Keep the checks and any withheld examples in the operator directory. Use the same elapsed budget. For Writer, check the saved revision and download. For General, check the facts and obligations in the reply. For Coding, check the files and run the fixed acceptance case. For Team, check the assigned role, returned evidence and observed result in the originating chat.

Record the initiating role, exact prompts, check names and budget in one case file. Add fixture and verifier hashes when those inputs live in separate files. Reuse the file unchanged for both builds.

```json
{
  "id": "writer-download",
  "role": "request-writer",
  "prompts": ["Draft the fictional handover checklist from the learned guide."],
  "checks": ["saved_expected_answers", "download_reopened"],
  "budget_seconds": 120
}
```

Save each full run response as JSON, combining the `events` arrays from every page of `GET /api/runs/{id}`. Pass the initiating run first, then each follow-up or delegate run once. A completed run requires its own start and terminal events. Interrupted runs can have missing telemetry. Keep the raw JSON with the fictional test records. Determine each check from its independent artifact or observation. Use `null` for an unobserved check. Record whether the agent claimed completion, the follow-up count and the stopwatch elapsed time if measured. Preserve failed and timed-out runs. Start a fresh repetition for a retry.

```json
{
  "checks": {"saved_expected_answers": true, "download_reopened": false},
  "completion_claimed": true,
  "follow_ups": 0,
  "stop_reason": "completed",
  "elapsed_seconds": 18.4
}
```

From the candidate checkout, record both builds using the corresponding build label, settings root, observations and run exports. `stop_reason` also accepts `timeout`, `model_error`, `operator_stop` and `environment_error`. If an infrastructure failure prevented a run from starting, omit `--run` for that attempt.

```powershell
$Trial = '.\scripts\evaluation\workbench_trials.py'
& $Python $Trial record --case $CaseFile --observed $BaselineObservations --run $BaselineRun `
    --build $BaselineCommit --repeat 1 --config-root $BaselineSettings --output $BaselineRecord
& $Python $Trial record --case $CaseFile --observed $CandidateObservations --run $CandidateRun `
    --build $CandidateCommit --repeat 1 --config-root $CandidateSettings --output $CandidateRecord
& $Python $Trial compare $BaselineRecord $CandidateRecord
```

The comparison retains both observed outcomes, first-request success, unsupported completion claims and timing for each run. Provider-reported token totals include the number of usage events. Whole-workflow stopwatch time includes the operator's interactions. Per-run model and network time, approval waits and remaining time each describe that run. Team runs can overlap. The comparison verifies matching case and connection fingerprints. Keep labels and settings tied to the build and connection actually used.

## Optional Pydantic Evals view

With `pydantic-evals` already installed in a separate approved Python environment, run the adapter below. It replays the functional outcomes from the same JSON, excludes infrastructure errors from functional assertions, and prints separate groups. It makes no model request and disables trace export. The scoring CLI and Agent Lab application have no dependency on this package. [Pydantic Evals](https://ai.pydantic.dev/evals/)

```powershell
$EvalsPython = Read-Host 'Full path to the interpreter with pydantic-evals'
& $EvalsPython '.\scripts\evaluation\pydantic_report.py' (Join-Path $Report 'report.json')
```

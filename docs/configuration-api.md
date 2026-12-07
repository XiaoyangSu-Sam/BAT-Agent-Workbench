# Configuration and local API

## Configuration

Start from config/*.yaml.example. Real config/*.yaml, .harness/, .venv/ and workspace output are ignored by Git.

- `model.yaml` stores the `models` mapping keyed by connection ID and the selected `default_model`.
- execution.yaml sets the workspace, interpreter and limits.
- Optional `delivery.yaml` binds operator-owned verification, deployment and health commands to a specific workspace and target. [Delivery configuration](goal-delivery.md)

On startup, Agent Lab merges legacy named connections into `model.yaml` before removing their keys from `environment.yaml`. When both files contain a different connection with the same ID, the receiving installation's legacy entry keeps the ID and the `model.yaml` entry receives a `-model` suffix with a number if needed. The legacy selected default is retained when present. Other `environment.yaml` settings stay in place.

`LLM_ENDPOINT`, `LLM_MODEL` and `LLM_API_KEY` can supply a connection when `default` is absent. Old flat `model.yaml` files keep their environment overrides until `default` is saved as a named connection. `$NAME` and `${NAME}` refer to credential environment variables. `--demo` selects the scripted provider.

For an endpoint that accepts anonymous calls, use `api_key: ""`, omit the field or use a blank or null value. An explicit environment variable reference requires a nonempty value.

### Model fields

If a working curl request uses a custom path, select **Exact request URL** on the connection page or set `endpoint_mode: exact` in YAML. This sends the request to the supplied path, preserving its trailing slash and without appending `/v1/chat/completions`. The default `auto` mode retains base-URL expansion for existing connections. Use the exact model identifier from the working request. Custom URLs still need to accept Chat Completions JSON and return its response format. Model discovery is optional; a `/models` route is not guessed for a custom path.

| Field | Default | Meaning |
| --- | --- | --- |
| provider | openai_compatible | openai_compatible or explicit fake |
| endpoint | empty | Chat Completions endpoint/base URL |
| endpoint_mode | auto | auto expands API base URLs; exact preserves the supplied request path |
| model | nemotron | Deployment identifier; this is not a guarantee about model size |
| api_key | empty | Literal or environment reference; prefer references |
| temperature | 0.2 | 0–2 |
| timeout | 180 | Total time bound for each request attempt, seconds |
| connect_timeout | 10 | Connection timeout, seconds |
| max_retries | 2 | 0–5, only transient model requests |
| max_tokens | 4096 | Positive maximum requested in manual mode. A service or context limit may reduce the effective request. |
| auto_output | false in existing configurations | New connections in the workbench use automatic budgeting. Saved manual settings keep their existing value. |
| tool_mode | native | native, json or disabled |
| trust_env | true | Honor proxy/certificate environment |
| context_window | null | Optional confirmed model capacity, 1,024–10,000,000 tokens |
| preserve_tool_reasoning | null | Auto for the canonical Nemotron 3.5 Super VL model ID. Set true or false to override native tool continuation per connection. |

The saved capability report records the target, check time and available evidence for that deployment. Enter a manual context window only when you know the deployment capacity. A context window and an output ceiling are separate limits. The local context manager estimates the input and uses the effective output budget sent with the request. The endpoint's tokenizer determines actual usage. [Context compaction](context-compaction.md)

### Execution fields

| Field | Default | Meaning |
| --- | --- | --- |
| workspace_root | ./workspace | Workspace relative to app root, or absolute |
| python_executable | empty | Same Python as the server |
| timeout | 120 | Process timeout, seconds |
| max_steps | 24 | Maximum model/tool iterations per ordinary run or per goal round |
| goal_retry_delay | 2 | Seconds between active goal rounds, up to 3600 |
| max_context_chars | 120000 | Serialized messages and effective tool schemas, each counted once |
| max_output_chars | 16000 | Bounded process output |
| approval_mode | execution | execution, all or trusted |

execution approves process runs; all additionally approves writes; trusted automatically permits operations. The policy is configured by the user, not Skill text.

The user may allow all execution for one conversation at a pending execution approval. This SQLite-backed override survives reload/restart and is checked before every execution tool. It does not bypass write approvals under all. Revoking restores the project policy for future operations; it does not cancel an already running process. New and other conversations keep their own settings.

To remove a saved model, stop the server, back up `config/model.yaml`, remove the connection from `models`, choose a remaining `default_model` and restart.

## API conventions

The server binds only to localhost (default port 8765). All /api requests require the process’s X-Harness-Token from the served page and a same-origin request. It is a single-user local API, not an external authenticated service. Responses and pages are not cached.

Errors use {error:{code,message,stage,retryable,...}}. Validation errors never echo the submitted key. Connection errors may add http_status, request_id, checks and suggestions. Busy/conflicting operations use HTTP 409.

### Routes

| Method and route | Purpose |
| --- | --- |
| GET /health | Status and version |
| GET /api/config | Includes `web_search_provider` as `searxng`, `brave`, or null. Search credentials and the SearXNG URL stay on the server. |
| POST /api/models/test | Read available deployment metadata and test a draft using a short chat. Returns a capability report and a temporary check ID for this target. |
| POST /api/models/probe | On demand, submit the tested draft, check ID and selected output allowance. Returns an updated report and distinguishes the requested allowance from observed output usage. |
| POST /api/models/{id}/check | Probe a saved connection with a short chat request using its own settings |
| POST /api/models/discover | Discover model identifiers via sibling /models |
| POST /api/models | Save the connection and its matching checked capabilities, then make it the default. |
| POST /api/diagnostics/{id} | Chat + synthetic tool round-trip diagnostic |
| POST /api/diagnostics/{id}/vision | Test a saved native model with a generated image and an echo tool. Returns `vision_tools` and a status message. |
| GET /api/workspace/state | Current absolute working directory and opaque workspace revision. |
| GET /api/workspace/directory | Immediate children under a workspace-relative `path`, paged with `offset`. |
| GET /api/workspace/folders | Directory chooser on the Agent Lab machine. Accepts an absolute `path` and `offset`. |
| GET /api/workspace/tree | Recursive file search index and root, optionally under a workspace-relative `path`. |
| GET /api/workspace/file?path=... | Full UTF-8 document, SHA256, BOM/EOL |
| POST /api/workspace/file | Save {path,content,expected_sha256}; stale hash conflicts |
| POST /api/workspace/open | Persist existing absolute directory {path} |
| GET /api/skills | Registered catalog and warnings |
| GET /api/skills/{id} | Skill instructions and resource names |
| POST /api/skills/refresh | Refresh catalog while idle |
| GET/POST /api/projects | List project IDs and names in the active filesystem workspace or create one with `{name}`. |
| GET /api/agents | List built-in roles and compatible native files in the active workspace, including role tools, Skills and discovery warnings. |
| GET /api/agents/{id}/source | Open a role's original source, write destination and SHA256. Send the displayed workspace as a query parameter. |
| POST /api/agents/{id}/source/preview or /api/agents/{id}/source | Preview or save original-format edits using the observed workspace, source path and SHA256. [Profile API](agent-profiles.md#local-api) |
| GET/POST /api/sessions | List visible conversations, optionally filtering by `project_id` (empty selects ungrouped) or searching titles with `q`. Create with `{title,role_id?,approval_mode?,project_id?,workspace?}`. |
| POST /api/sessions/{id}/project | Move a conversation into the supplied `project_id`. Send `null` to move it back to Ungrouped. |
| GET /api/sessions/{id} | Messages, runs and `pending_input`. A waiting question includes `run_id`, `question` and `objective`. A single structured question can also include `options` for the answer and `follow_up_suggestions` for after the answer. Completed assistant messages may carry model-supplied follow-up prompts in `_suggestions`. |
| POST /api/sessions/{id}/input | Send `{message_id, content, run_id?}`. Omit the run ID to save an idle note, supply the active ID to supplement a running task, or supply the waiting ID to answer and receive a continuation run ID. Repeat the same ID and content when retrying. [Session input](user-guide.md#adding-information-to-a-session) |
| GET/POST /api/sessions/{id}/browser-use | Inspect or open the chat's managed browser. Its POST subroutes support takeover, resume and stop. The legacy `/computer-use` route remains an alias. |
| GET /api/sessions/{id}/desktop-use | Read native desktop availability. The built-in installation currently reports `available: false`. |
| DELETE /api/sessions/{id} | Delete an idle standalone conversation or clear the transcript of a team member. |
| GET/POST /api/knowledge/documents | List learned workspace documents and their freshness, or learn/refresh a reference using `{path}`. |
| GET /api/knowledge/preview | Read a supported workspace file by relative `path`; paginate with `start` and `limit`. |
| GET /api/knowledge/search | Look up learned passages with optional `query`, `path` and `offset`. Results include source locations and hashes. |
| GET /api/request-checklists | List saved requests, their revisions and effective audit status in this workspace. |
| GET /api/request-checklists/{id} | Read a draft and its audit. Writers save drafts and auditors record findings through their role-scoped model tools. |
| GET /api/request-checklists/{id}/download | Download a standalone HTML checklist containing the draft, evidence and current audit result. |
| POST /api/sessions/{id}/approval-mode | Set {approval_mode} for an idle conversation and clear its Allow all grant |
| POST /api/sessions/{id}/runs | Start a run with `{prompt,model_id}`. A regular prompt returns `run_id`. A `/goal` command returns `goal` and `run_id`, which can be null for a status or control action. |
| GET /api/sessions/{id}/goal | Return `{goal}` with the persisted objective, scope, status, phase, next step, reason, round count and run identity. `goal` is null when the conversation has no goal. |
| GET /api/runs/{id}?after=N | Status and up to 200 ordered events after sequence N |
| POST /api/runs/{id}/approval | {approval_id,approved,allow_all_execution:false}; true is valid only with approval of a pending execution tool |
| POST /api/sessions/{id}/execution-approval | {allow_all:false}; revokes the conversation override; cannot grant it |
| POST /api/runs/{id}/cancel | Stop task and supervised process |

The request library, preview and download routes accept an optional `workspace` query parameter containing the active absolute workspace reported by `/api/config`. The workbench sends this value so a second tab switching folders cannot direct a stale form into another workspace. A mismatch returns HTTP 409. Session creation accepts the same precondition in its JSON body.

Model input includes id, endpoint, endpoint_mode (auto/exact), model, auth_mode (none/env/session/saved), api_key_env, session_api_key, tool_mode, temperature, timeout, connect_timeout, max_retries, max_tokens, trust_env, optional context_window and optional preserve_tool_reasoning. The saved auth mode reuses the configured credential for the same id.

The saved-model check reports reply_status as complete or output_truncated. A truncated short probe with evidence of generated tokens establishes reachability. The unsaved connection test requires a complete text response.

Workspace edits, folder changes, connection changes/tests and Skill refresh are blocked during a running task. Task-local tools are sequential.

## Event and persistence contract

Events include run_started, context_prepared, context_usage, step, model_wait_started, model_wait_finished, model_request, communication, model_retry, model_response, token_usage, reasoning, assistant, tool_requested, approval_required, approval_policy_changed, approval_resolved, tool_started, tool_result, completed, error and cancelled. approval_required includes the tool kind. approval_policy_changed records granting the conversation execution override.

The first model step records `context_prepared` with `system_prompt_sha256`, `role_id`, `tool_mode`, `tool_names`, `tool_count`, `history_message_count`, `preloaded_skill_ids` and `requested_skill_id`. This event contains request metadata. The character limit is checked before model dispatch. [Inspect a run's role and system prompt](role-prompts.md#inspect-a-run)

Session lists include approval_mode (null means inherit the project default), allow_all_execution (0/1), and updated (latest run creation time or session creation time). Modes are all for Ask for approval, execution for Ask before running, and trusted for Full access. An explicit all selection requires approval for each protected operation. The upgrade adds a nullable approval_mode column and preserves prior conversation grants. Lists are ordered newest first and retain the 200-session limit.

Communication phases reflect HTTP transport observations; they do not prove remote compute activity. reasoning carries only endpoint-supplied text. token_usage is the most recent request’s reported usage, not a cumulative sum. Unknown metadata stays unknown.

model_wait_started includes step and started_at (Unix seconds); model_wait_finished includes step, elapsed_ms (monotonic request duration including retries), and outcome (received/failed/cancelled). Successful replies retain _model_elapsed_ms in local session metadata. Tools and approval waits are outside that measurement.

Session messages store reasoning and model timing as private local metadata. It is stripped from subsequent wire messages, as is usage metadata, to preserve Chat Completions compatibility. Reasoning is not used as executable tool input.

SQLite WAL state and pre-edit snapshots live in `.harness/`. Persisted data can contain user text, source, tool output and reasoning. Events redact known model credentials. On restart Agent Lab marks unfinished runs interrupted. An active goal at a recoverable boundary can continue under its previous run ID. When a tool outcome or approval is uncertain, the goal pauses for reconciliation. Missing native tool results receive a recorded unknown-outcome placeholder.

During a pending goal stage approval, the run response includes `pending_delivery_approval` with the approval ID, working directory and configured argument list. This live preview expires with the decision. The recorded approval event identifies the target, stage and revision.

`goal_round` and `goal_updated` expose durable progress to polling clients. `context_compacted` reports when Agent Lab shortened the model's working history. The full conversation remains available through the session route. [Goals and controls](goals.md) · [Context compaction](context-compaction.md)

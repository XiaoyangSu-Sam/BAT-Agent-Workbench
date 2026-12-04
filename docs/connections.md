# Model connections

## Endpoint and model

Agent Lab supports an OpenAI-compatible **Chat Completions** service. Endpoint may be a complete /v1/chat/completions URL, a /v1 base URL, or a host URL. A host URL receives /v1/chat/completions. Custom proxy prefixes are preserved.

The model name must match the deployment’s accepted identifier. Find models requests the sibling /models route (for example /v1/models) and presents up to 300 entries in a dropdown. Not every service provides this route. Failure to list models does not prove that chat is unavailable; type the known model name and test it.

For NVIDIA Nemotron 3.5 Super VL request fields, reasoning budgets and the tool round trip, see the [Nemotron compatibility guide](nemotron-compatibility.md).

## What the workbench can learn automatically

Enter the service address and any required credentials, then select the model. When a service has no model list, enter the deployment's model ID. **Test connection** uses deployment metadata when available and sends a short synthetic chat request. Unknown limits can remain blank.

| Result | How to use it |
| --- | --- |
| Deployment-reported context window or maximum output | Use the number for this endpoint and model. The context window covers both input and output. |
| Model catalog value | Use it as a reference. The deployment or selected routing provider can enforce a smaller limit. |
| Reported request parameters | These are the fields advertised by the service. Individually testing a field can show whether a request using it is accepted. Some gateways ignore optional fields. |
| Unknown capacity or parameters | Chat can proceed with a bounded working allowance. The operator can enter a known context window or a manual output budget. |
| Optional output probe | The result shows the allowance requested and the output tokens returned when the service supplies usage. A two-token answer to a request allowing 32,768 tokens verifies that particular request. The maximum remains unknown unless the service gives a ceiling. |

Use the optional tool or vision checks for an end-to-end test of those capabilities. An extra output probe requests a short reply with an allowance of 8,192 or 32,768 tokens. It runs only when selected. Review the allowance before sending it; reasoning and completion tokens can consume that budget. Cancel the check or change the target to discard an in-flight result. Changing the target requires a new test.

If a service rejects a chat request and gives an explicit deployment-wide output ceiling, Agent Lab saves the ceiling for later chats on the same connection and credential. A limit caused by one long prompt applies only to that request. After a deployment upgrade, use the optional probe to recheck an older rejection. An explicit new ceiling or actual generation above the older limit can revise that observation. A short successful reply alone leaves the older limit in place. Changing credentials requires fresh evidence.

With automatic output, Agent Lab first prepares the useful input under its local history limit. When the service reports a ceiling, ordinary chat can use it up to the estimated remaining space. A manual budget can narrow it further. For example, a 32,000-token window and an 8,000-token output ceiling permit an 8,000-token allowance when the prepared input leaves enough room. Short connection checks and internal summaries request smaller budgets. Existing connections keep their manual settings on upgrade.

In model settings, use **Add model**, give it a unique connection name, test the connection, then select **Save & use model**. Each connection has its own endpoint, model identifier, credentials, tool protocol and context limit. Select an existing entry and click **Use saved model**, or switch from the chat's model dropdown. The browser remembers the active connection. The next message sends the current conversation history to the newly selected endpoint. Start a new conversation when you want the other endpoint to receive fresh context.

Existing settings can be edited and tested before saving. See the configuration guide to remove a saved entry.

## API key is optional

- Blank key and blank environment-variable field: no Authorization header.
- Entered key: Bearer authentication; retained only in server memory until shutdown.
- Environment variable in Advanced settings: resolved on the server, never displayed in the page.
- An available in-memory key can be reused when editing that saved connection. Changing the endpoint clears this reuse choice.

Saved YAML contains a reference such as $LLM_API_KEY, not a newly entered key. After restart, either supply that variable or re-enter the key. If several saved services use different keys, give their environment variables distinct names. Legacy literal keys in existing YAML are accepted but are not shown to the browser.

The page is a model connection screen, not a multi-user login system.

## What Test connection proves

The quick check can read the service's model list and requests a short reply with at most 256 output tokens. A missing list still allows the chat check. An explicit incompatible parameter or output limit can trigger one targeted correction. A response that uses the entire allowance before producing a complete answer is labeled truncated when there is evidence of generation. This confirms reachability. A complete reply verifies text chat. Changing connection fields invalidates the previous test. Save the result to reuse it with this connection.

The result lists observations from that request, including network establishment, TLS where applicable, sending and receiving. It does not use ICMP ping: a server can block ping while its model API works. Network establishment may refer to a configured proxy, not a direct connection to the final host.

A chat test proves that the selected endpoint/model can answer chat. It does not prove tool calling works. In the workbench, Test model and tools sends a synthetic echo function and returns its result to the model. It never runs files or commands.

The header shows the latest result for the selected connection. Click it to send a short chat probe with the saved settings. The workbench also checks a newly selected connection and refreshes an old result roughly every two minutes while visible and idle. A valid response that reaches the short probe's output limit establishes reachability. Use **Test model and tools** for the tool round trip.

## Troubleshooting

| Result | What is known | What to do |
| --- | --- | --- |
| DNS error | Server name could not be resolved | Check the hostname and whether it resolves on the required network. |
| Connection refused | The connection was rejected | Check host, port and server process; a firewall can also reject a connection. |
| Timeout before connection | No connection completed in time | Check VPN, routing, firewall and proxy access. |
| Timeout after sending | No complete reply arrived | Server may be overloaded, queueing or loading a model; ask its owner or retry. |
| TLS error | Certificate validation failed | Check the clock and hostname. Set SSL_CERT_FILE to a trusted CA bundle for the endpoint. |
| Proxy error / HTTP 407 | Proxy access failed or needs authentication | Check proxy authentication and the NO_PROXY exceptions. |
| HTTP 401 | Credentials were not accepted | Check key, expiration and required authentication scheme. |
| HTTP 403 | Server or gateway denied access | Check VPN, IP allowlist, account/model permissions and gateway policy. It does not identify which one caused the denial. |
| HTTP 404 | Route or model was not found | Check full endpoint path and deployed model name. |
| HTTP 429 | Rate/quota restriction | Wait, reduce requests, or ask about quota. |
| HTTP 5xx | Service or gateway error | Ask the service owner to inspect availability/logs. |
| Redirect | Endpoint returned a redirect | Use the final API URL. Credentials are not forwarded through automatic redirects. |
| Invalid JSON/reply | Response was not compatible Chat Completions | Check whether the address points to a web login page or another API format. |
| Tools not observed | Chat worked but the expected tool exchange did not | Check the server’s tool parser/model; explicitly try JSON mode. |

VPN/IP rejection is only confirmed by infrastructure or service logs. The app does not claim to know VPN state from an HTTP status.

HTTP(S)_PROXY, ALL_PROXY, NO_PROXY and certificate environment settings are honored by default. TLS validation remains enabled. Change trust_env only if the endpoint can be reached without these environment settings. Keep API keys out of screenshots and issues.

## Tool compatibility

Native mode uses Chat Completions function tools. JSON mode is an explicit fallback for deployments without native tools. Chat only disables tools. The agent never executes an arbitrary code block from an answer.

A model may chat correctly yet fail to use tools reliably. Complete the [startup checklist](deployment-checklist.md) with the service you intend to use.

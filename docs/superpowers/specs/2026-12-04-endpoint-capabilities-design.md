# Endpoint capability checks and request budgets

Proposed release behavior for the model connection screen. The operator selected a quick check by default and additional probes on demand.

## Adding a connection

The user enters the endpoint and any required credentials, then selects a model or types its ID if listing is unavailable. **Test connection** reads available deployment metadata and sends a short synthetic chat request. The result lists the model, context window, maximum output per request and recognized request parameters. Each value carries its source. Missing limits are optional advanced fields. Chat can work with both fields blank.

Scope results to the endpoint, model ID and applicable deployment or route. A provider's model catalog may describe several backends. Report a model-wide claim as such until it applies to the selected route. Preserve working custom URLs and the existing manual connection path. Keep results from different connections separate, and mark earlier evidence stale when the target changes.

| What the workbench learns | What the user sees |
| --- | --- |
| The selected deployment declares its context window, output cap or supported parameters | The declared value or list, labeled **Reported by service**. Keep the context window and output cap separate. |
| A test returns a meaningful result, such as the randomized native tool round trip | **Verified** for that capability and that test. |
| A request with a particular parameter or output allowance returns a short answer | **Request accepted** with the tested value. Some gateways ignore optional fields. Report actual generated tokens separately when the service supplies usage. |
| The endpoint explicitly rejects a parameter, or states a numeric limit for this deployment | Report the specific rejection and its scope. An explicit numeric limit can supply the relevant ceiling. A generic error or timeout leaves the capability unknown. |
| Evidence is missing | **Not reported** or **Not tested**. An operator can supply a deployment value and see it labeled **Entered manually**. |

## Approaches

The chosen default uses a model listing or documented deployment metadata, followed by a short text check. Optional checks reuse the synthetic tool and vision tests and can try a bounded set of output allowances. This gives new users a quick result even when their service omits metadata. Automatically running the full probe set at every first connection would add latency and potential usage, while still leaving some ceilings unknowable.

For additional probing, show the requests and budget before starting and support cancellation. Use generated fixtures. Keep credentials on the configured service. Deep checks have no need for workspace files or the user's conversation. Incompatible length fields, uncertain routing and missing usage must remain visible in the result. The builder can choose the bounded probe sequence and provider-specific field mappings from the supported API contracts.

## Maximum capacity and the amount sent this turn

Keep claims with their source, date, units and scope. For conflicting ceilings of the same kind on the same route, show both, explain the discrepancy and use the lower credible ceiling until refreshed evidence resolves it. A smaller user budget always applies. Preserve a higher manual value, show its effective cap, and avoid sending the rejected value. An error about the remaining space for one prompt only constrains that request.

For ordinary chat, including chat that can call tools, assemble the relevant input first under the harness's working-input policy. Use the remaining space, allowing for token estimation, up to the deployment's effective output ceiling and any user cap. This makes the full supported output available automatically when the input fits. Keep a usable reply allowance when compacting a large input. For known short operations such as a connection probe or an internal summary, apply their smaller operation-specific budgets. The choice requires no prediction of whether a model will call a tool or answer. The number reserved by the context manager must agree with the allowance sent on the wire. Preserve the complete transcript locally.

The existing 131,072-token settings validator is a client policy. Allow an evidenced higher service ceiling through discovery, persistence, settings and request assembly, with finite positive integer validation. Leave unrelated execution limits such as the number of model steps unchanged. For a new connection with unknown limits, keep chat usable with a bounded working budget, or omit the optional output field when the identified API contract supports a service default. Label the working budget separately from the unknown maximum. Preserve an existing connection's explicit settings on upgrade.

## Release checks

- A rich deployment response populates capacities and parameters with their sources. A listing with only a model ID and a custom endpoint without a listing both allow a successful chat test.
- A gateway that accepts a large output allowance but returns two tokens shows the accepted allowance and two generated tokens, with maximum output still unknown. A rejected setting, bounded usage, timeout and cancellation produce distinct results.
- With a reported 32,000-token context window and an 8,000-token output limit, a short tool step can request less than 8,000. A long answer may request all 8,000 if the retained input fits. Runtime reservation, wire request and displayed budget agree.
- A change of model or route invalidates earlier tests. Existing manual values survive saving and reopening. Provider-reported limits and user-imposed budgets remain distinguishable.
- When the service declares 16,000 output tokens but explicitly enforces 8,000 for the selected route, display the discrepancy and apply 8,000. If the error describes remaining context for one long prompt, keep the connection-level output ceiling intact.
- Publish the automatic/manual distinction and an example alongside the connection setup guide. Verify with local fixtures and the browser flow; report separately which capabilities were exercised on a real deployment.

# Connect GitHub, Jira and Confluence

In the sidebar under **Tools**, open **MCP servers** to connect a remote Model Context Protocol server. Each connection starts with an empty tool selection. Agent Lab connects directly from your computer or JupyterLab terminal environment.

## Connect a service

| Provider | Endpoint selected by Agent Lab | Credential |
| --- | --- | --- |
| GitHub | `https://api.githubcopilot.com/mcp/` | A GitHub personal access token with access to the intended repositories. Browser sign-in requires a registered OAuth app. |
| Atlassian Jira and Confluence | `https://mcp.atlassian.com/v2/mcp?tools=all` | An Atlassian account email and scoped personal API token, browser sign-in, or a service-account bearer credential. |
| Custom HTTP server | Your server's HTTPS MCP endpoint | No authentication, a bearer token, or Basic email and token. A local test server can use HTTP on a loopback address. |

1. Select **Add server**, choose the provider, and enter a display name.
2. Choose an authentication method. For token authentication, enter the value in the masked field or name an environment variable already available to Agent Lab. For Basic authentication, supply the account email in the form or through its own environment variable. For browser authentication, save the server and choose **Sign in with browser**. [Browser OAuth setup](mcp-oauth.md)
3. Select **Test and discover tools**. This checks the MCP handshake and reads the server's tool catalog. The list depends on the account's permissions and the organization's settings.
4. Select the tools the agent needs and choose **Save tool selection**. The default view shows recognized read-only operations. To select a write or an unclassified tool, turn on **Show writes and unclassified tools**. The workbench shows **Ask each time** beside those tools.
5. Start a new turn with a tool-enabled model and an eligible agent. For example, ask General to read a particular Jira issue by key, fetch a Confluence page by ID, or look up an issue in a named GitHub repository. Include the site or repository when the account can access more than one.

The GitHub preset sends a PAT as a bearer credential. Choose the repository and the least permissions the task needs. Enterprise policies may govern PAT use and authorization. [GitHub's setup guide](https://docs.github.com/en/copilot/how-tos/copilot-in-your-ide/customize-copilot/extend-copilot-with-tools-and-context/set-up-the-github-mcp-server)

For a first Atlassian read, select `getAccessibleAtlassianResources` so the agent can find the site's `cloudId`. Select `getJiraIssue` for a Jira issue, or `getConfluenceContent` for a Confluence page. For search, select `searchJiraIssuesUsingJql` or `searchConfluence` if available. [Atlassian tool catalog](https://support.atlassian.com/atlassian-ai-gateway/docs/supported-tools)

Atlassian's single connection covers Jira and Confluence. For personal tokens, the organization administrator must enable API token authentication. Choose product scopes for the operations you need, such as Jira read access and Confluence read access. Agent Lab encodes the account email and token for Basic authentication. The provider's `tools=all` option exposes individual tool schemas so each tool can have its own selection and approval policy. [Atlassian authentication](https://support.atlassian.com/atlassian-ai-gateway/docs/configure-authentication-via-api-token/), [endpoint and flat catalog](https://support.atlassian.com/atlassian-ai-gateway/docs/get-started-with-the-atlassian-remote-mcp-server), [available tools and scopes](https://support.atlassian.com/atlassian-ai-gateway/docs/supported-tools)

## Role permissions and approvals

The model uses `mcp_list_tools` to find enabled tools for its role. It passes a returned server identifier and tool name to the same function to inspect the input schema. It can then use `mcp_read` for recognized reads or `mcp_write` to request approval for a single operation. The approval shows the server, tool, and arguments. Declining stops the run. A standing local execution grant or a trusted conversation still requires an individual decision for each remote write or unclassified operation.

General can request both kinds of operation. Other built-in roles with read access can use selected reads. An operator can grant an imported agent MCP access using the Agent Lab profile field `x-bat-mcp: read` or `x-bat-mcp: write`. A profile can use only the tools selected in the operator's local connections. [Agent profiles](agent-profiles.md)

The read classification comes from an explicit list of known GitHub or Atlassian operations on the preset endpoint. Agent Lab checks the tool's current availability and annotations before calling it. Custom servers and unrecognized names always require an individual approval. If a write loses its response, Agent Lab stops the run. Check the remote service before asking for another attempt.

## Credentials and connection lifetime

Saved connection names, endpoints, environment-variable names and tool selections live under the Agent Lab installation's private `.harness` directory. Tokens, manually entered account emails, browser access tokens and MCP session identifiers stay in the Agent Lab process. Restarting Agent Lab clears in-memory credentials. Environment-backed connections become available again when their variables are set before startup. Set secrets in the local environment or an approved secret manager. Keep them out of prompts, repository files and provider URLs.

Agent Lab excludes the configured token and email variables when it launches local processes, including commands, notebook workers and Git helpers.

Use **Update credential** to replace a manually entered value. **Clear in-memory credential** removes the process value, and Agent Lab resumes using a configured environment variable if available. **Remove server** clears its Agent Lab connection and grants. Removing a connection in Agent Lab leaves the provider-issued credential under the provider's account controls. Save a new connection to change an endpoint or authentication method.

Selected tool results are sent to the configured chat model and recorded in the conversation. Agent Lab forwards text and structured results, limits long responses and identifies other content types. It displays discovered tool descriptions as text.

## Protocol and troubleshooting

Agent Lab supports the Streamable HTTP handshake revisions `2025-11-25`, `2025-06-18` and `2025-03-26`. It negotiates a revision with `initialize`, sends `notifications/initialized`, follows `tools/list` cursors, and uses `tools/call` for invocation. Responses may be JSON or Server-Sent Events. Each operation has a bounded session lifetime. Agent Lab carries the negotiated protocol version and any assigned session ID and requests session termination when finished. Agent Lab supports tools through the POST endpoint. Stdio, legacy standalone SSE endpoints, and stateless-only servers using the 2026 protocol require a compatible gateway. [MCP Streamable HTTP specification](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

| What the workbench reports | What to check |
| --- | --- |
| Credential needed or access denied | Check the credential in the Agent Lab process, its scopes, organization policy and target site or repository. For an expired browser credential, sign in again. |
| Endpoint redirected | Enter the final HTTPS MCP endpoint directly. Agent Lab does not forward credentials through redirects. |
| Connected with no recognized reads | Check provider scopes and use the filter. For a custom server, enable the per-call approval option to see its tools. |
| Connection or permissions changed | Open the connection, discover again, save the selection, and start a new turn. In-flight approvals are bound to the previous selection. |
| Tools absent from chat | Confirm the credential is available, the selection was saved, the agent has MCP access, and the model connection has tool calling enabled. |

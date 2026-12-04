# Web search in Agent Lab chat

The `web_search` tool lets your selected model search the web and cite links in its answer. Agent Lab makes the search request using its existing Python environment. The server's settings apply to all saved model connections that use Native or JSON tools.

## Choose a provider

**SearXNG.** Use a SearXNG service with JSON output enabled. You need its full search URL. In the PowerShell window used to start Agent Lab, run:

```powershell
$env:BAT_SEARXNG_URL = Read-Host "Full SearXNG search URL, including /search"
```

SearXNG handles queries through its configured engines. Many public instances disable JSON output. [SearXNG Search API](https://docs.searxng.org/dev/search_api.html)

**Brave Search.** Alternatively, supply your Brave Search API subscription token as `BRAVE_SEARCH_API_KEY` in the server's environment. In PowerShell 7.1 or later you can enter it without showing it on screen:

```powershell
$env:BRAVE_SEARCH_API_KEY = Read-Host "Brave Search API key" -MaskInput
```

The model API key and the Brave subscription token serve different services. If both providers are configured, SearXNG remains primary. [Brave Web Search API](https://api-dashboard.search.brave.com/app/documentation/web-search/get-started)

## Enable an alternate provider

Set both provider variables and set `BAT_WEB_SEARCH_FALLBACK` to `1` before starting Agent Lab. This allows the same public query to be sent to Brave Search if SearXNG times out, is temporarily unavailable, or returns no usable sources. The model can also request Brave when the first results do not answer the question. Each configured provider receives a given query at most once per turn. Access denials and configuration errors are reported directly. Search approvals list the enabled providers.

## Try a search

1. Start or restart Agent Lab from that PowerShell window using your existing interpreter. Under model connection settings, expand **Web search** to see which provider Agent Lab detected. With neither variable set, the tool is off.
2. Open chat with a tool-enabled model and ask, “Search the web for the official Python pathlib documentation. Give me the link and explain what Path represents.”
3. Review the proposed query if prompted. Expand **Search the web** in the conversation to see sources and any attempts recorded for the configured alternate. Open a source to check the full page.

Search returns up to five matches. For a 403 from SearXNG, check JSON access with the operator. For a Brave authentication or quota error, check the search subscription.

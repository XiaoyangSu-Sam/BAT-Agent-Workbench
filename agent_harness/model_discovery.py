import asyncio
import json
import re
from urllib.parse import urlsplit, urlunsplit

import httpx

from .capabilities import EndpointCapabilities
from .connection_help import network_error, status_error
from .errors import HarnessError, redact


async def _model_listing(config, transport, timeout):
    p = urlsplit(config.url())
    path = p.path.rstrip("/")
    if not path.endswith("/chat/completions"):
        raise HarnessError("model_list_unavailable", "A model-list URL cannot be inferred from this custom request URL.",
            "configuration", suggestions=["Enter the model name from your working request and use Test connection. Model discovery is optional."])
    url = urlunsplit((p.scheme, p.netloc, path.removesuffix("/chat/completions") + "/models", "", ""))
    secret = config.secret()
    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=config.trust_env,
                                     transport=transport, follow_redirects=False) as client:
            async with asyncio.timeout(timeout):
                async with client.stream("GET", url, headers={"Authorization": "Bearer " + secret} if secret else {}) as response:
                    if response.status_code >= 300:
                        error = status_error(response)
                        error.details["request_id"] = redact(error.details.get("request_id", ""), [secret])
                        raise error
                    body = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=65536):
                        if len(body) + len(chunk) > 2 * 1024 * 1024:
                            raise ValueError("Oversize listing")
                        body.extend(chunk)
        data = json.loads(body)
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise ValueError("Invalid listing")
        return url, [item for item in data["data"] if isinstance(item, dict)
                     and isinstance(item.get("id"), str) and 0 < len(item["id"]) <= 200
                     and not (secret and secret in item["id"])]
    except (httpx.RequestError, TimeoutError) as exc:
        raise network_error(exc) from exc
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise HarnessError("model_list_unavailable", "This service did not return a usable model list.", "response",
            suggestions=["You can still enter the model name provided by your service owner and test the connection."]) from exc


def _positive(mapping, *names):
    return next((mapping[k] for k in names if type(mapping.get(k)) is int and mapping[k] > 0), None)


async def discover_models(config, transport=None):
    url, rows = await _model_listing(config, transport, 10)
    return {"models": [{"id": item["id"], "context_window": _positive(item, "context_length", "max_model_len", "context_window")}
                       for item in rows[:300]], "endpoint": url}


def _parameters(row, secret):
    values = row.get("supported_parameters")
    # A partial list cannot safely identify unsupported fields.
    if not isinstance(values, list) or len(values) > 256:
        return None
    if any(not isinstance(v, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,79}", v)
           or (secret and secret in v) for v in values):
        return None
    return list(dict.fromkeys(values))


async def deployment_capabilities(config, transport=None):
    evidence = EndpointCapabilities(endpoint=config.url(), model=config.model)
    try:
        _, rows = await _model_listing(config, transport, min(5, config.timeout))
    except HarnessError:
        return evidence
    matches = [row for row in rows if row["id"] == config.model]
    if len(matches) != 1:
        return evidence
    row = matches[0]
    target = urlsplit(evidence.endpoint)
    if any(row[key] not in (evidence.endpoint, target.path) for key in ("endpoint", "route") if key in row):
        return evidence
    context = _positive(row, "context_window", "context_length", "max_model_len")
    output = _positive(row, "max_output_tokens", "max_completion_tokens")
    params = _parameters(row, config.secret())
    aggregate = ("top_provider" in row or "providers" in row or target.hostname == "openrouter.ai"
                 or row.get("scope") in ("model", "catalog"))
    if not aggregate and row.get("scope") in ("deployment", "route"):
        evidence.context_window, evidence.max_output_tokens, evidence.supported_parameters = context, output, params
    else:
        # vLLM's max_model_len is the serving config's deployed context length.
        if not aggregate and (served_context := _positive(row, "max_model_len")) is not None:
            evidence.context_window = served_context
            context = _positive(row, "context_window", "context_length")
        provider = row.get("top_provider")
        if isinstance(provider, dict):
            output = output or _positive(provider, "max_completion_tokens")
            context = context or _positive(provider, "context_length")
        evidence.catalog_context_window, evidence.catalog_max_output_tokens = context, output
        evidence.catalog_supported_parameters = params
    return evidence

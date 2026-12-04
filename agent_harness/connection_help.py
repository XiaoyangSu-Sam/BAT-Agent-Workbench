"""Safe, actionable observations from the actual HTTP request, never ICMP guesses."""
import json
import re
import socket
import ssl
import httpx
from .errors import HarnessError

def network_error(exc):
    causes, item = [], exc
    while item is not None and len(causes) < 12:
        causes.append(item)
        item = item.__cause__ or item.__context__
    codes = {getattr(e, "errno", None) for e in causes}
    if any(isinstance(e, ssl.SSLError) for e in causes) or "CERTIFICATE_VERIFY_FAILED" in str(exc):
        return HarnessError("tls_error", "The server certificate could not be verified.", "tls",
            suggestions=["Check your computer clock and the endpoint hostname.",
                         "Set SSL_CERT_FILE to a trusted CA bundle for this endpoint."])
    if any(isinstance(e, socket.gaierror) for e in causes):
        return HarnessError("dns_error", "The server name could not be resolved.", "network",
            suggestions=["Check the endpoint spelling.", "Confirm that DNS can resolve the hostname from the network the server requires."])
    if isinstance(exc, httpx.ProxyError):
        return HarnessError("proxy_error", "The configured proxy could not complete the connection.", "network",
            suggestions=["Check the proxy URL and credentials.", "If the endpoint requires a direct connection, check its entry in NO_PROXY."])
    if codes & {61, 111, 10061}:
        return HarnessError("connection_refused", "The network connection was refused.", "network",
            suggestions=["Check the port and ask whether the model server is running.",
                         "A firewall may also reject a connection. This result alone does not identify which side refused it."])
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        stage = "network" if isinstance(exc, httpx.ConnectTimeout) else "response"
        return HarnessError("model_timeout", "The request timed out before a complete response arrived.", stage, True,
            suggestions=["Check VPN and network access if connecting never completed.",
                         "If the request was sent, the server may be busy or the model may be loading. Retry later."])
    return HarnessError("network_error", "A network connection could not be completed.", "network", True,
        suggestions=["Check the endpoint, VPN and proxy settings.", "Check the server's routing, firewall and IP allowlist requirements."])

def _error_payload(body):
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeError, RecursionError):
        return {}
    if not isinstance(payload, dict):
        return {}
    error = payload.get("error", payload.get("detail", payload))
    return error if isinstance(error, dict) else {"message": error}


def _context_overflow(error, text):
    codes = {str(error.get(k, "")).lower() for k in ("code", "type")}
    if not codes.intersection({"context_length_exceeded", "context_window_exceeded", "prompt_too_long",
                               "context_length_error", "exceed_context_size_error"}):
        if not re.search(r"maximum context length (?:is|of) [\d,]+ tokens|context (length|window) (is )?exceeded|"
                         r"(?:prompt|input) (?:is )?too (?:long|large)|"
                         r"exceeds (?:the |this model.s )?(?:maximum |available )?context (?:window|size|length)", text):
            return None
    size = re.search(r"maximum context length (?:is|of) ([\d,]+) tokens", text)
    try:
        window = int(size.group(1).replace(",", "")) if size else 0
    except ValueError:
        window = 0
    if not window and type(error.get("n_ctx")) is int:
        window = error["n_ctx"]
    return {"model_context_window": window} if 0 < window <= 10000000 else {}


_REQUEST_FIELD = r"\b(max_tokens|max_completion_tokens|temperature)\b"
_TOKEN_NUMBER = r"([0-9]+(?:,[0-9]{3})*)(?![0-9a-z]|[.,][0-9])"


def _output_rejection(error, text):
    field = re.search(_REQUEST_FIELD, text)
    parameter = error.get("param")
    if parameter is None:
        parameter = field[1] if field else None
    if parameter not in ("max_tokens", "max_completion_tokens", "temperature"):
        return None
    if (error.get("code") == "unsupported_parameter" or
        re.search(r"(?:unsupported|unrecognized|unknown) (?:request )?(?:parameter|field|argument)[: '\x22]*"
                  + re.escape(parameter) + r"\b|\b" + re.escape(parameter)
                  + r"\b['\x22 ]+(?:is )?(?:not supported|unsupported|unrecognized)", text)):
        if parameter == "temperature":
            return "model_parameter_unsupported", {"parameter": parameter}
        finding = {"output_parameter": parameter}
        replacement = re.search(r"\buse ['\x22]?(max_completion_tokens|max_tokens)['\x22]? instead\b", text)
        if replacement and replacement[1] != parameter:
            finding["suggested_parameter"] = replacement[1]
        return "output_parameter_unsupported", finding
    if parameter == "temperature":
        return None
    # Keep the quantity attached to a named field or to the model's output capacity.
    # Other numbers in errors commonly describe the request, context, or input size.
    constraint = r"(?:must be (?:at most|less than or equal to|<=)|cannot exceed|must not exceed)"
    ranges = (
        r"\b" + re.escape(parameter) + r"\b['\x22 :]*" + constraint + r"\s*" + _TOKEN_NUMBER,
        r"\binvalid [\x22']" + re.escape(parameter) + r"[\x22']: integer too large\. expected a value <=\s*" + _TOKEN_NUMBER,
        r"\b(?:this|the) model supports at most\s*" + _TOKEN_NUMBER + r"\s+(?:output|completion) tokens\b",
    )
    match = next((found for pattern in ranges if (found := re.search(pattern, text))), None)
    if not match or len(match[1]) > 20:
        return None
    limit = int(match[1].replace(",", ""))
    if re.search(r"context|\b(?:input|prompt|remaining|available|messages)\b|"
                 r"\b(?:this|the current) request\b", text):
        return "model_context_overflow", {"remaining_output_tokens": limit} if limit else {}
    if limit > 0:
        return "output_limit_rejected", {"output_parameter": parameter, "enforced_output_limit": limit}
    return None


def status_error(response, body=b""):
    status = response.status_code
    if status in (400, 413, 422) and body:
        error = _error_payload(body)
        message = error.get("message")
        text = message.lower() if isinstance(message, str) else ""
        overflow = _context_overflow(error, text)
        rejection = _output_rejection(error, text)
        details = {"http_status": status, "request_id": response.headers.get("x-request-id", "")[:120]}
        if overflow is not None or (rejection and rejection[0] == "model_context_overflow"):
            if rejection and rejection[0] == "model_context_overflow":
                details.update(rejection[1])
            return HarnessError("model_context_overflow", "The endpoint rejected the input context length.", "context",
                **details, **(overflow or {}),
                suggestions=["Check the model's deployed context window and Max output tokens."])
        if rejection:
            code, finding = rejection
            field = finding.get("output_parameter") or finding["parameter"]
            message = (f"The endpoint reported a limit of {finding['enforced_output_limit']} tokens for {field}."
                       if code == "output_limit_rejected" else f"The endpoint rejected the parameter {field} as unsupported.")
            return HarnessError(code, message, "model", **details, **finding)
    code, message, actions = {
        400: ("request_rejected", "The server rejected the request format or model settings.",
              ["Check the model name and whether this service supports Chat Completions."]),
        401: ("authentication_failed", "The server requires a valid API key.",
              ["Enter the correct key, or check that the configured key has not expired."]),
        403: ("access_denied", "The server or gateway denied access.",
              ["Check the service's network requirements, IP allowlists and model permissions.",
               "HTTP 403 does not prove that your IP was blocked or that VPN is disconnected."]),
        404: ("endpoint_not_found", "The endpoint route or requested model was not found.",
              ["Compare the endpoint and model name with a working request.",
               "For a custom request path, select Exact request URL so no path is appended. Model discovery is optional."]),
        407: ("proxy_authentication_required", "The proxy requires authentication.",
              ["Check the authentication settings for the configured proxy."]),
        429: ("rate_limited", "The service is limiting requests or has no available quota.",
              ["Wait and retry, or ask the service owner to check your quota."]),
    }.get(status, ("server_error" if status >= 500 else "request_rejected",
                 "The model service or gateway returned an error.",
                 ["Ask the service owner to check availability and server logs."]))
    if 300 <= status < 400:
        code, message, actions = "endpoint_redirect", "The endpoint redirected the request.", [
            "Use the final Chat Completions URL. Redirects are not followed with your credentials."]
    return HarnessError(code, message, "http", status in (408, 429, 500, 502, 503, 504),
        http_status=status, suggestions=actions,
        request_id=response.headers.get("x-request-id", "")[:120])

def trace_observation(name):
    # HTTPX trace info can contain headers; only these event names are retained.
    for suffix, phase, label in [
        ("connect_tcp.started", "connecting", "Opening a network connection"),
        ("connect_tcp.complete", "connected", "Network connection established"),
        ("start_tls.complete", "secured", "TLS handshake completed"),
        ("send_request_headers.started", "sending", "Sending the request"),
        ("send_request_body.complete", "processing", "Request sent; waiting for the server"),
        ("receive_response_headers.complete", "receiving", "Response headers received"),
        ("receive_response_body.complete", "received", "Response body received"),
    ]:
        if name.endswith(suffix):
            return {"phase": phase, "message": label}
    return None

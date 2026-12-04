"""Typed evidence retained for one model at its tested Chat Completions URL."""
from datetime import datetime, timezone
import hmac
import secrets
import time
from typing import Annotated, Literal

from pydantic import BaseModel, Field
from .errors import HarnessError


TokenCount = Annotated[int, Field(strict=True, gt=0)]


def checked_now():
    return datetime.now(timezone.utc).isoformat()


class OutputProbe(BaseModel):
    requested: TokenCount | None = None
    generated: Annotated[int, Field(strict=True, ge=0)] | None = None
    status: Literal["accepted", "rejected", "unsupported", "timeout", "inconclusive", "truncated", "skipped"]
    message: str
    checked_at: str = Field(default_factory=checked_now)


class EndpointCapabilities(BaseModel):
    endpoint: str
    model: str
    checked_at: str = Field(default_factory=checked_now)
    context_window: TokenCount | None = None
    max_output_tokens: TokenCount | None = None
    enforced_output_limit: TokenCount | None = None
    enforced_at: str | None = None
    supported_parameters: list[str] | None = None
    output_token_parameter: Literal["max_tokens", "max_completion_tokens"] | None = None
    rejected_parameters: list[Literal["max_tokens", "max_completion_tokens", "temperature"]] = Field(default_factory=list)
    catalog_context_window: TokenCount | None = None
    catalog_max_output_tokens: TokenCount | None = None
    catalog_supported_parameters: list[str] | None = None
    quick_probe: OutputProbe | None = None
    last_probe: OutputProbe | None = None

    def record_enforced_limit(self, error, field, requested):
        limit = error.details.get("enforced_output_limit")
        if (error.code != "output_limit_rejected" or error.details.get("output_parameter") != field
                or type(limit) is not int or requested is None or not 0 < limit < requested):
            return False
        self.enforced_output_limit = limit
        self.enforced_at = checked_now()
        return True

    def record_generated(self, probe):
        if (self.enforced_output_limit is not None and probe.generated is not None and probe.requested is not None
                and probe.status in ("accepted", "truncated") and self.enforced_output_limit < probe.generated <= probe.requested):
            self.enforced_output_limit = None
            self.enforced_at = checked_now()

    def retain_newer_enforcement(self, previous):
        prior_date = previous.enforced_at or (previous.checked_at if previous.enforced_output_limit is not None else "")
        current_date = self.enforced_at or (self.checked_at if self.enforced_output_limit is not None else "")
        if prior_date > current_date:
            self.enforced_output_limit = previous.enforced_output_limit
            self.enforced_at = prior_date

    def correct_quick_request(self, error, field, requested):
        if self.record_enforced_limit(error, field, requested):
            return True
        if error.code == "model_parameter_unsupported" and error.details.get("parameter") == "temperature":
            rejected = "temperature"
        elif (error.code == "output_parameter_unsupported" and error.details.get("output_parameter") == field
              and error.details.get("suggested_parameter") in ("max_tokens", "max_completion_tokens")):
            rejected = field
            self.output_token_parameter = error.details["suggested_parameter"]
        else:
            return False
        if rejected not in self.rejected_parameters:
            self.rejected_parameters.append(rejected)
        return True


class CapabilityChecks:
    """Short-lived receipts for drafts. Credentials never enter public evidence."""

    def __init__(self):
        self._key = secrets.token_bytes(32)
        self._entries = {}

    def target(self, connection_id, config):
        credential = hmac.digest(self._key, config.secret().encode(), "sha256")
        return connection_id, config.url(), config.model, config.trust_env, credential

    def issue(self, target, evidence):
        self.refresh_enforcement(target, evidence)
        if len(self._entries) >= 128:
            self._entries.pop(next(iter(self._entries)))
        check_id = secrets.token_urlsafe(32)
        self._entries[check_id] = (time.monotonic() + 3600, target, evidence)
        return check_id

    def refresh_enforcement(self, target, evidence):
        now = time.monotonic()
        for expires, binding, previous in self._entries.values():
            if binding == target and expires > now:
                evidence.retain_newer_enforcement(previous)

    def get(self, check_id, connection_id, config):
        entry = self._entries.get(check_id)
        if not entry or entry[0] <= time.monotonic():
            return None
        try:
            target = self.target(connection_id, config)
        except HarnessError:
            return None
        if entry[1] == target:
            self.refresh_enforcement(target, entry[2])
            return entry[2]
        return None

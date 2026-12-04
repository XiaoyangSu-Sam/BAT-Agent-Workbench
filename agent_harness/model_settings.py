import os
import re
import tempfile
import yaml
from pydantic import BaseModel, Field, field_validator
from typing import Literal
from .capabilities import EndpointCapabilities, checked_now
from .config import ModelConfig, read_yaml
from .errors import HarnessError

class ModelInput(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,60}$")
    endpoint: str = Field(min_length=1, max_length=4096)
    endpoint_mode: Literal["auto", "exact"] = "auto"
    model: str = Field(default="nemotron", min_length=1, max_length=200)
    auth_mode: Literal["none","env","session","saved"] = "none"
    api_key_env: str = Field(default="LLM_API_KEY", pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    session_api_key: str = ""
    tool_mode: Literal["native","json","disabled"] = "native"
    temperature: float = Field(default=0.2, ge=0, le=2)
    timeout: float = Field(default=180, gt=0, le=1800)
    trust_env: bool = True
    context_window: int | None = Field(default=None, ge=1024, le=10000000)
    connect_timeout: float = Field(default=10, gt=0, le=120)
    max_retries: int = Field(default=2, ge=0, le=5)
    max_tokens: int = Field(default=4096, gt=0)
    auto_output: bool = False
    capability_check_id: str | None = Field(default=None, max_length=256)
    preserve_tool_reasoning: bool | None = None
    create_only: bool = False

    @field_validator("max_tokens", mode="before")
    @classmethod
    def validate_budget(cls, value):
        return ModelConfig.reject_boolean_budget(value)

    @field_validator("endpoint", "model", mode="before")
    @classmethod
    def trim_text(cls, value):
        return value.strip() if isinstance(value, str) else value

def connection_config(value, settings=None):
    key = "" if value.auth_mode == "none" else "$"+value.api_key_env
    if value.auth_mode == "session" and not value.session_api_key:
        raise HarnessError("missing_credential", "Enter a session key or select another authentication mode.", "configuration")
    cfg = ModelConfig(endpoint=value.endpoint, model=value.model, api_key=key,
                      endpoint_mode=value.endpoint_mode,
                      tool_mode=value.tool_mode, temperature=value.temperature,
                      timeout=value.timeout, trust_env=value.trust_env, context_window=value.context_window,
                      preserve_tool_reasoning=value.preserve_tool_reasoning,
                      connect_timeout=value.connect_timeout, max_retries=value.max_retries, max_tokens=value.max_tokens,
                      auto_output=value.auto_output)
    cfg.url()
    if value.auth_mode == "session":
        cfg.api_key = value.session_api_key
    elif value.auth_mode == "saved":
        if settings is None:
            raise HarnessError("missing_credential", "Choose a saved connection first.", "configuration")
        saved = settings.model(value.id)
        if cfg.url() != saved.url():
            raise HarnessError("missing_credential", "Select credentials for the new endpoint.", "configuration")
        cfg.api_key = saved.api_key
    return cfg


def same_target(first, second):
    try:
        return (first.url(), first.model, first.trust_env, first.secret()) == (
            second.url(), second.model, second.trust_env, second.secret())
    except HarnessError:
        return False


def write_yaml(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            yaml.safe_dump(data, stream, sort_keys=False)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def remember_enforced_output(settings, model_id, snapshot, limit):
    """Remember an explicit deployment ceiling for the connection that received it."""
    current = settings.model(model_id)
    if not same_target(current, snapshot):
        return
    evidence = current.active_capabilities() or EndpointCapabilities(endpoint=current.url(), model=current.model)
    evidence.enforced_output_limit = limit
    evidence.enforced_at = checked_now()
    settings.bind_capabilities(current, evidence)
    settings.models[model_id] = current
    path = settings.root / "config/environment.yaml"
    try:
        data = read_yaml(path)
        entries = data.get("models", {})
        if not isinstance(entries, dict):
            raise ValueError("models must be a mapping")
        entry = entries.get(model_id)
        if entry is None and model_id == "default":
            path = settings.root / "config/model.yaml"
            data = read_yaml(path)
            entry = data
    except yaml.YAMLError as exc:
        raise ValueError("Unable to update model evidence in the configured YAML.") from exc
    if not entry:
        return
    disk = ModelConfig.model_validate(entry)
    if (disk.url(), disk.model, disk.trust_env) != (current.url(), current.model, current.trust_env):
        return
    entry["capabilities"] = evidence.model_dump()
    entry["capability_binding"] = current.capability_binding
    write_yaml(path, data)


def save_model(settings, value, *, capabilities=None):
    if value.create_only and value.id in settings.models:
        raise HarnessError("connection_exists", "Choose a unique connection name.", "configuration")
    cfg = connection_config(value, settings)
    previous_cfg = settings.model(value.id) if value.id in settings.models else None
    previous = previous_cfg.active_capabilities() if previous_cfg and same_target(previous_cfg, cfg) else None
    if capabilities is not None:
        if (capabilities.endpoint, capabilities.model) != (cfg.url(), cfg.model):
            raise HarnessError("stale_capability_check", "Test this endpoint and model again.", "configuration")
        capabilities = capabilities.model_copy(deep=True)
        if previous:
            capabilities.retain_newer_enforcement(previous)
        settings.bind_capabilities(cfg, capabilities)
    elif previous:
        settings.bind_capabilities(cfg, previous)
    path = settings.root / "config/environment.yaml"
    data = read_yaml(path)
    if not isinstance(data.get("models", {}), dict):
        raise HarnessError("invalid_configuration", "models must be a mapping.", "configuration")
    stored = cfg.model_dump()
    if value.auth_mode == "session":
        stored["api_key"] = "$" + value.api_key_env
    elif value.auth_mode == "saved":
        previous = data.get("models", {}).get(value.id)
        if previous is None:
            previous = read_yaml(settings.root / "config/model.yaml")
        stored["api_key"] = previous.get("api_key", "$LLM_API_KEY") if cfg.api_key else ""
    data.setdefault("models", {})[value.id] = stored
    data["default_model"] = value.id
    write_yaml(path, data)
    settings.models[value.id] = cfg
    settings.default_model = value.id

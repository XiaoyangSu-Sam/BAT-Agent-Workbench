import os
import hmac
import re
import sys
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
import yaml
from pydantic import BaseModel, Field, ConfigDict, field_validator
from typing import Literal
from .capabilities import EndpointCapabilities
from .capability_scope import scope_binding
from .errors import HarnessError
from .runtime.web_search import configured_search_provider, fallback_search_provider

class ModelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["openai_compatible", "fake"] = "openai_compatible"
    endpoint: str = ""
    endpoint_mode: Literal["auto", "exact"] = "auto"
    model: str = "nemotron"
    api_key: str = ""
    temperature: float = Field(default=0.2, ge=0, le=2)
    timeout: float = Field(default=180, gt=0, le=1800)
    connect_timeout: float = Field(default=10, gt=0, le=120)
    max_retries: int = Field(default=2, ge=0, le=5)
    max_tokens: int = Field(default=4096, gt=0)
    auto_output: bool = False
    capabilities: EndpointCapabilities | None = None
    capability_binding: str | None = None
    tool_mode: Literal["native", "json", "disabled"] = "native"
    trust_env: bool = True
    context_window: int | None = Field(default=None, ge=1024, le=10000000)
    preserve_tool_reasoning: bool | None = None

    @field_validator("max_tokens", mode="before")
    @classmethod
    def reject_boolean_budget(cls, value):
        if isinstance(value, bool):
            raise ValueError("The output allowance must be a positive token count.")
        return value

    def active_capabilities(self):
        evidence = self.capabilities
        if evidence is None or evidence.model != self.model or self.provider == "fake":
            return None
        try:
            url = self.url()
        except HarnessError:
            return None
        return evidence if evidence.endpoint == url else None

    def effective_context_window(self):
        evidence = self.active_capabilities()
        reported = evidence.context_window if evidence else None
        return min((n for n in (self.context_window, reported) if n is not None), default=None)

    def output_ceiling(self):
        evidence = self.active_capabilities()
        limits = (evidence.max_output_tokens, evidence.enforced_output_limit) if evidence else ()
        if not self.auto_output:
            limits = (*limits, self.max_tokens)
        return min((n for n in limits if n is not None), default=4096)

    def output_parameter(self):
        evidence = self.active_capabilities()
        if evidence is None:
            return "max_tokens"
        rejected = evidence.rejected_parameters
        if evidence.output_token_parameter and evidence.output_token_parameter not in rejected:
            return evidence.output_token_parameter
        parameters = evidence.supported_parameters
        if parameters is None:
            return "max_tokens" if "max_tokens" not in rejected else None
        return next((field for field in ("max_completion_tokens", "max_tokens")
                     if field in parameters and field not in rejected), None)

    def supports_native_tools(self):
        evidence = self.active_capabilities()
        return evidence is None or evidence.supported_parameters is None or "tools" in evidence.supported_parameters

    def continues_tool_reasoning(self):
        if self.tool_mode != "native":
            return False
        if self.preserve_tool_reasoning is not None:
            return self.preserve_tool_reasoning
        return self.model.lower() == "nvidia/nemotron-3.5-super-vl-120b-a12b"

    @field_validator("api_key", mode="before")
    @classmethod
    def normalize_empty_api_key(cls, value):
        # An empty YAML value is null; both forms mean no authentication.
        return "" if value is None else value

    def secret(self):
        value = self.api_key
        match = re.fullmatch(r"\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))", value)
        if match:
            key = match[1] or match[2]
            if not os.environ.get(key):
                raise HarnessError("missing_credential",
                    f"Environment variable {key} is unset. For no-auth endpoints set api_key to an empty string.",
                    "configuration")
            return os.environ[key]
        return value

    def url(self):
        try:
            p = urlsplit(self.endpoint.strip())
            if p.port == 0 or p.scheme not in ("http", "https") or not p.hostname or p.username or p.password or p.query or p.fragment:
                raise ValueError("Invalid endpoint")
        except ValueError as exc:
            raise HarnessError("invalid_endpoint", "Use an http(s) endpoint with a valid host and port, without URL credentials, query or fragment.", "configuration") from exc
        if self.endpoint_mode == "exact":
            return urlunsplit((p.scheme, p.netloc, p.path, "", ""))
        path = p.path.rstrip("/")
        if not path.endswith("/chat/completions"):
            path += "/chat/completions" if path.endswith("/v1") else "/v1/chat/completions"
        return urlunsplit((p.scheme, p.netloc, path, "", ""))

ApprovalMode = Literal["execution", "all", "trusted"]


class ExecutionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_root: str = "./workspace"
    python_executable: str = ""
    work_edge_profile: str = Field(default="", pattern=r"^(?:[A-Za-z0-9][A-Za-z0-9_. -]{0,79})?$")
    timeout: float = Field(default=120, gt=0, le=1800)
    max_steps: int = Field(default=24, ge=1, le=200)
    goal_retry_delay: float = Field(default=2.0, gt=0, le=3600)
    max_context_chars: int = Field(default=120000, ge=4000, le=2000000)
    max_output_chars: int = Field(default=16000, ge=1000, le=100000)
    approval_mode: ApprovalMode = "execution"

    def python(self):
        return self.python_executable or sys.executable

def read_yaml(path):
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8-sig")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must contain a YAML mapping")
    return data


MODEL_FILE = "config/model.yaml"
LEGACY_MODEL_FILE = "config/environment.yaml"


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


def read_model_layout(root):
    document = read_yaml(root / MODEL_FILE)
    environment = read_yaml(root / LEGACY_MODEL_FILE)
    legacy_keys = {"models", "default_model"}
    remainder = {key: value for key, value in environment.items() if key not in legacy_keys} if legacy_keys & environment.keys() else None
    named = environment.get("models", {})
    if not isinstance(named, dict):
        raise ValueError("environment.yaml models must be a mapping keyed by model id")
    if "models" in document:
        if not isinstance(document["models"], dict):
            raise ValueError("model.yaml models must be a mapping keyed by model id")
        if remainder is None:
            return document, None, False
        entries = dict(document["models"])
        reserved = set(entries) | set(named)
        default = document.get("default_model")
        for name, legacy in named.items():
            if name in entries and ModelConfig(**entries[name]) != ModelConfig(**legacy):
                # Keep the receiving installation's ID and retain its competing entry under a new ID.
                serial = 1
                while True:
                    suffix = "-model" if serial == 1 else f"-model-{serial}"
                    alias = str(name)[:60 - len(suffix)] + suffix
                    if alias not in reserved:
                        break
                    serial += 1
                entries[alias] = entries[name]
                reserved.add(alias)
                if default == name:
                    default = alias
            entries[name] = legacy
        data = {**document, "models": entries, "default_model": environment.get("default_model") or default}
        if "default" in named:
            data.pop("use_legacy_env_overrides", None)
        return data, remainder, True

    entries = {"default": document} if document else {}
    entries.update(named)
    data = {"default_model": environment.get("default_model"), "models": entries}
    if document and "default" not in named:
        data["use_legacy_env_overrides"] = True
    return data, remainder, remainder is not None


class Settings:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.models = {}
        self.default_model = None
        self.execution = ExecutionConfig()
        self.workspace_revision = uuid.uuid4().hex
        self.reload()

    def reload(self):
        try:
            self.execution = ExecutionConfig(**read_yaml(self.root / "config/execution.yaml"))
            data, remainder, migrate = read_model_layout(self.root)
            entries = dict(data["models"])
            if "default" not in entries or data.get("use_legacy_env_overrides"):
                single = dict(entries.get("default", {}))
                for env, key in [("LLM_ENDPOINT", "endpoint"), ("LLM_MODEL", "model")]:
                    if os.getenv(env):
                        single[key] = os.environ[env]
                if os.getenv("LLM_API_KEY"):
                    single["api_key"] = "$LLM_API_KEY"
                if single:
                    entries = {"default": single, **{key: value for key, value in entries.items() if key != "default"}}
            models = {key: ModelConfig(**value) for key, value in entries.items()}
            default = data.get("default_model") or next(iter(models), None)
            if os.getenv("AGENT_HARNESS_MODEL_PROVIDER") == "fake":
                models = {"demo": ModelConfig(provider="fake", model="offline-scripted-demo")}
                default = "demo"
            if default and default not in models:
                raise ValueError("default_model does not name a configured model")
            self.models, self.default_model = models, default
            if migrate:
                write_yaml(self.root / MODEL_FILE, data)
            if remainder is not None:
                write_yaml(self.root / LEGACY_MODEL_FILE, remainder)
        except Exception as exc:
            raise HarnessError("invalid_configuration", "Configuration is invalid; check YAML schema and field types.", "configuration") from exc

    @property
    def workspace(self):
        return (self.root / self.execution.workspace_root).resolve()

    @property
    def state_dir(self):
        return self.root / ".harness"

    def bind_capabilities(self, config, evidence):
        if evidence is not None and (evidence.endpoint, evidence.model) != (config.url(), config.model):
            raise HarnessError("stale_capability_check", "Test this endpoint and model again.", "configuration")
        config.capability_binding = scope_binding(config, self.state_dir, create=True) if evidence is not None else None
        config.capabilities = evidence
        return config

    def model(self, name=None):
        key = name or self.default_model
        if key not in self.models:
            raise HarnessError("model_not_configured", "Configure a model, or start with --demo.", "configuration")
        config = self.models[key].model_copy(deep=True)
        expected = None
        if config.capability_binding and config.active_capabilities() is not None:
            try:
                expected = scope_binding(config, self.state_dir)
            except HarnessError:
                pass  # An unavailable credential can be corrected from the settings screen.
        if expected is None or not hmac.compare_digest(expected.encode(), config.capability_binding.encode()):
            config.capabilities = config.capability_binding = None
        return config

    def public(self):
        def ready(model):
            try:
                if model.provider != "fake":
                    model.url()
                    model.secret()
                return True
            except HarnessError:
                return False
        models = []
        for name in self.models:
            model = self.model(name)
            models.append({**model.model_dump(exclude={"api_key", "capability_binding"}), "id": name,
                           "credential_configured": bool(model.api_key),
                           "credential_env": model.api_key.lstrip("$").strip("{}") if model.api_key.startswith("$") else "",
                           "ready": ready(model)})
        return {"models": models,
                "default_model": self.default_model,
                "web_search_provider": configured_search_provider(),
                "web_search_fallback_provider": fallback_search_provider(),
                "setup_required": not any(model["ready"] for model in models),
                "workspace": str(self.workspace), "workspace_revision": self.workspace_revision,
                "execution": self.execution.model_dump()}

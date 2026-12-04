"""Operator-configured launch presets for local browser applications."""
import asyncio
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .errors import HarnessError
from .runtime.processes import stop_tree, subprocess_environment


class LocalApp(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,59}$")
    url: str = Field(max_length=1500)
    cwd: str = Field(min_length=1, max_length=4096)
    python: str = Field(default="", max_length=4096)
    args: list[str] = Field(min_length=1, max_length=40)

    @field_validator("url")
    @classmethod
    def loopback(cls, value):
        parts = urlsplit(value)
        if (parts.scheme not in {"http", "https"} or parts.hostname not in {"localhost", "127.0.0.1", "::1"}
                or parts.username is not None or parts.password is not None or parts.port == 0):
            raise ValueError("Use a localhost HTTP or HTTPS URL.")
        return value


class LocalBrowserApps:
    def __init__(self, settings):
        self.settings = settings
        self.processes = {}
        self.lock = asyncio.Lock()

    def configured(self):
        path = self.settings.root / "config" / "browser_apps.yaml"
        if not path.is_file():
            return {}
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            apps = [LocalApp.model_validate(item) for item in data.get("apps", [])]
            by_name = {app.name: app for app in apps}
            if len(by_name) != len(apps):
                raise ValueError("Duplicate app names.")
            return by_name
        except (OSError, AttributeError, ValueError, TypeError, yaml.YAMLError):
            raise HarnessError("local_browser_app_config",
                               "Check config/browser_apps.yaml for a valid list of local app launch presets.", "browser") from None

    async def start(self, name):
        app = self.configured().get(name)
        if not app:
            raise HarnessError("local_browser_app_missing", "Choose a configured local application.", "browser")

        async with self.lock, httpx.AsyncClient(timeout=1.5, trust_env=False) as client:
            async def ready():
                try:
                    result = await client.get(app.url)
                    return result.status_code < 500
                except httpx.HTTPError:
                    return False

            if await ready():
                return {"name": name, "url": app.url, "status": "ready"}
            running = self.processes.get(name)
            if running is None or running.returncode is not None:
                cwd = (self.settings.root / app.cwd).resolve()
                python = str((self.settings.root / app.python).resolve()) if app.python else self.settings.execution.python()
                if not cwd.is_dir():
                    raise HarnessError("local_browser_app_directory", "The configured app directory does not exist.", "browser")
                options = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}
                try:
                    running = await asyncio.create_subprocess_exec(
                        python, *app.args, cwd=cwd, env=subprocess_environment(),
                        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL, **options,
                    )
                except (OSError, ValueError):
                    raise HarnessError("local_browser_app_launch", "Check the configured Python interpreter and launch arguments.",
                                       "browser") from None
                self.processes[name] = running
            deadline = asyncio.get_running_loop().time() + 8
            while asyncio.get_running_loop().time() < deadline:
                if running.returncode is not None:
                    raise HarnessError("local_browser_app_exit", f"The app exited with code {running.returncode}. Check its startup command.",
                                       "browser")
                if await ready():
                    return {"name": name, "url": app.url, "status": "ready"}
                await asyncio.sleep(0.3)
            return {"name": name, "url": app.url, "status": "starting"}

    async def close(self):
        async with self.lock:
            await asyncio.gather(*(stop_tree(process) for process in self.processes.values() if process.returncode is None))
            self.processes.clear()


def register_browser_app_routes(app, launchers):
    @app.get("/api/local-browser-apps")
    async def local_apps():
        return {"apps": [item.model_dump(include={"name", "url", "cwd"}) for item in launchers.configured().values()]}

    @app.post("/api/local-browser-apps/{name}/start")
    async def start_local_app(name: str):
        return await launchers.start(name)

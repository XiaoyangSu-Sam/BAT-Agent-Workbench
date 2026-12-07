"""Recovery of an operational browser in an operator-selected Python installation."""
import asyncio
import builtins
import os
import sys
from unittest.mock import AsyncMock
from types import SimpleNamespace
import venv

import pytest

from agent_harness.errors import HarnessError
from agent_harness.operational_browser import OperationalBrowser, OperationalBrowsers


def test_uv_launcher_reads_explicit_project_without_running_it(tmp_path):
    from agent_harness.browser_runtime import discover_browser_runtimes
    from agent_harness.runtime.files import FileTools

    runtime = tmp_path / "web project" / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    runtime.parent.mkdir(parents=True)
    runtime.touch()
    launcher = tmp_path / "start.cmd"
    launcher.write_text(f'uv run --project "{runtime.parents[2]}" python start.py\n', encoding="utf-8")
    found, inspected = discover_browser_runtimes(FileTools(tmp_path, tmp_path), [], None)
    assert found == {runtime: str(launcher)}
    assert inspected == ["start.cmd"]


def test_stop_interrupts_a_dependency_repair_before_browser_open():
    async def scenario():
        service = OperationalBrowsers()
        started = asyncio.Event()
        async def install(python):
            started.set()
            await asyncio.Event().wait()
        task = asyncio.create_task(service.install_for_page("chat", 0, SimpleNamespace(install=install), "python"))
        await started.wait()
        await service.stop("chat")
        with pytest.raises(HarnessError) as err:
            await task
        assert err.value.code == "computer_use_stopped"
        with pytest.raises(HarnessError):
            await service.install_for_page("chat", 0, SimpleNamespace(install=install), "python")
    asyncio.run(scenario())


def hide_server_driver(monkeypatch):
    original = builtins.__import__

    def unavailable(name, *args, **kwargs):
        if name == "playwright.async_api":
            raise ModuleNotFoundError("No module named 'playwright'", name="playwright")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", unavailable)


def test_engine_diagnoses_server_and_missing_configured_driver(tmp_path, monkeypatch):
    hide_server_driver(monkeypatch)
    env = tmp_path / "execution"
    venv.EnvBuilder(with_pip=False).create(env)
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    service = OperationalBrowsers(configured_python=str(python))

    async def run():
        with pytest.raises(HarnessError) as error:
            await service.open("chat", tmp_path, "http://localhost:1/", for_agent=True)
        assert error.value.code == "computer_use_blocked"
        assert sys.executable in str(error.value)
        assert str(python) in str(error.value)
        assert "playwright" in str(error.value).lower()
        assert "?" in str(error.value)
        assert not service.current("chat", tmp_path)

    asyncio.run(run())


@pytest.mark.parametrize("stage", ["dispatch", "readback"])
def test_observation_failure_after_browser_dispatch_marks_unknown_outcome(tmp_path, monkeypatch, stage):
    session = OperationalBrowser("chat", tmp_path, "http://localhost:1/")
    click = AsyncMock(side_effect=TimeoutError if stage == "dispatch" else None)
    monkeypatch.setattr(session, "approved_control", AsyncMock(return_value=(object(), None)))
    monkeypatch.setattr("agent_harness.operational_browser.perform_control_action", click)
    monkeypatch.setattr(session, "read", AsyncMock(side_effect=HarnessError("computer_use_blocked", "Page changed.")))
    with pytest.raises(HarnessError) as error:
        asyncio.run(session.act(1, "click", 1))
    assert error.value.code == "computer_outcome_unknown"
    click.assert_awaited_once()


def test_download_response_lost_after_click_needs_reconciliation(tmp_path, monkeypatch):
    session = OperationalBrowser("chat", tmp_path, "http://localhost:1/")
    monkeypatch.setattr(session, "require_control", AsyncMock())
    monkeypatch.setattr(session, "approved_control", AsyncMock(return_value=(object(), "")))
    click = AsyncMock()
    monkeypatch.setattr("agent_harness.operational_browser.perform_control_action", click)

    class LostDownload:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            raise TimeoutError

    session.page = SimpleNamespace(expect_download=lambda timeout: LostDownload())
    with pytest.raises(HarnessError) as error:
        asyncio.run(session.download(1, 1, "export.csv"))
    assert error.value.code == "computer_outcome_unknown"
    click.assert_awaited_once()


def test_configured_driver_reads_page_and_preserves_control(tmp_path, monkeypatch):
    python = os.environ.get("AGENT_LAB_TEST_BROWSER_PYTHON")
    if not python:
        pytest.skip("Set AGENT_LAB_TEST_BROWSER_PYTHON to a separate Python with Playwright and installed Edge.")
    hide_server_driver(monkeypatch)

    async def run():
        async def page(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            body = b"<title>Booking comparison</title><h1>Verified original request 137</h1>"
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n" + body)
            await writer.drain()
            writer.close()

        site = await asyncio.start_server(page, "127.0.0.1", 0)
        url = f"http://127.0.0.1:{site.sockets[0].getsockname()[1]}/"
        service = OperationalBrowsers(configured_python=python)
        try:
            result = await service.open("request", tmp_path, url, for_agent=True)
            assert result["state"] == "agent"
            assert result["runtime"]["source"] == "configured_execution_python"
            browser = service.current("request", tmp_path)
            assert "Verified original request 137" in (await browser.observe())["text"]
            assert (await browser.takeover())["state"] == "manual"
            assert (await browser.resume())["state"] == "agent"
            assert (await service.open("request", tmp_path, url, for_agent=True))["state"] == "agent"
            await service.stop("request")
            assert not service.current("request", tmp_path)
        finally:
            await service.close()
            site.close()
            await site.wait_closed()

    asyncio.run(run())

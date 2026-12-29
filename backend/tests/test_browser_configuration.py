"""Browser mode wiring without opening a window or contacting any site."""
import asyncio
import sys
from types import ModuleType

import pytest
from pydantic import ValidationError

from app.adapters.ashby import AshbyAdapter
from app.core.config import Settings, get_settings
from app.core.errors import AppError

EXPECTED_HEADLESS_ARGS = (
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--no-first-run",
    "--disable-background-networking",
    "--disable-extensions",
)


def _install_stub_playwright(monkeypatch, *, calls, cleanup, on_launch=None):
    class StubPage:
        def set_default_timeout(self, timeout):
            pass

        def on(self, event, handler):
            pass

        async def goto(self, url, wait_until="domcontentloaded"):
            return None

    class StubContext:
        async def route(self, pattern, handler):
            pass

        async def route_web_socket(self, pattern, handler):
            pass

        async def new_page(self):
            return StubPage()

        async def close(self):
            cleanup.append("context")

    class StubBrowser:
        async def new_context(self, **kwargs):
            if on_launch is None:
                raise RuntimeError("Stop before opening any page.")
            return StubContext()

        async def close(self):
            cleanup.append("browser")

    class StubChromium:
        async def launch(self, **kwargs):
            calls.append(kwargs)
            if on_launch is not None:
                await on_launch()
            return StubBrowser()

    class StubPlaywright:
        chromium = StubChromium()

        async def stop(self):
            cleanup.append("playwright")

    class StubPlaywrightCtx:
        async def start(self):
            return StubPlaywright()

    playwright = ModuleType("playwright.async_api")
    playwright.async_playwright = lambda: StubPlaywrightCtx()
    playwright_package = ModuleType("playwright")
    playwright_package.__path__ = []
    playwright_package.async_api = playwright
    monkeypatch.setitem(sys.modules, "playwright", playwright_package)
    monkeypatch.setitem(sys.modules, "playwright.async_api", playwright)


def test_browser_max_concurrency_setting_defaults_and_bounds():
    base = {
        "database_url": "postgresql://u:p@localhost/db",
        "secret_key": "x" * 40,
        "object_storage_endpoint": "http://localhost:9000",
        "object_storage_bucket": "resumes",
        "object_storage_access_key": "minioadmin",
        "object_storage_secret_key": "s" * 24,
    }
    assert Settings(**base).browser_max_concurrency == 2
    assert Settings(**base, browser_max_concurrency=1).browser_max_concurrency == 1
    assert Settings(**base, browser_max_concurrency=16).browser_max_concurrency == 16
    with pytest.raises(ValidationError):
        Settings(**base, browser_max_concurrency=0)
    with pytest.raises(ValidationError):
        Settings(**base, browser_max_concurrency=17)


def test_browser_performance_settings_defaults_and_bounds():
    base = {
        "database_url": "postgresql://u:p@localhost/db",
        "secret_key": "x" * 40,
        "object_storage_endpoint": "http://localhost:9000",
        "object_storage_bucket": "resumes",
        "object_storage_access_key": "minioadmin",
        "object_storage_secret_key": "s" * 24,
    }
    defaults = Settings(**base)
    assert defaults.browser_pool_enabled is True
    assert defaults.browser_pool_recycle_after == 50
    assert defaults.browser_block_media_assets is True
    assert defaults.browser_capture_screenshot is True
    assert defaults.ashby_fast_inspect_enabled is True

    assert Settings(**base, browser_pool_recycle_after=5).browser_pool_recycle_after == 5
    assert Settings(**base, browser_pool_recycle_after=500).browser_pool_recycle_after == 500
    with pytest.raises(ValidationError):
        Settings(**base, browser_pool_recycle_after=4)
    with pytest.raises(ValidationError):
        Settings(**base, browser_pool_recycle_after=501)


@pytest.mark.parametrize("headless", [True, False])
async def test_browser_mode_is_forwarded_and_cleanup_retained(monkeypatch, headless):
    settings = get_settings()
    monkeypatch.setattr(settings, "browser_automation_enabled", True)
    monkeypatch.setattr(settings, "browser_headless", headless)
    calls, cleanup = [], []
    _install_stub_playwright(monkeypatch, calls=calls, cleanup=cleanup)
    adapter = AshbyAdapter(None)
    with pytest.raises(AppError, match="Browser assistance stopped"):
        async with adapter.page("https://jobs.ashbyhq.com/1password/configuration-fixture"):
            pytest.fail("Startup must stop before page creation")
    assert calls[0]["headless"] is headless
    if headless:
        args = calls[0].get("args", [])
        for flag in EXPECTED_HEADLESS_ARGS:
            assert flag in args
    else:
        assert "args" not in calls[0] or calls[0]["args"] == []
    assert cleanup == ["browser", "playwright"]


async def test_concurrent_ashby_pages_respect_browser_max_concurrency(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "browser_automation_enabled", True)
    monkeypatch.setattr(settings, "browser_headless", True)
    monkeypatch.setattr(settings, "browser_pool_enabled", False)
    monkeypatch.setattr(settings, "browser_max_concurrency", 1)

    calls, cleanup = [], []
    active = 0
    max_active = 0

    async def on_launch():
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.02)

    _install_stub_playwright(monkeypatch, calls=calls, cleanup=cleanup, on_launch=on_launch)
    adapter = AshbyAdapter(None)
    url = "https://jobs.ashbyhq.com/1password/concurrency-fixture"

    async def run_one():
        nonlocal active
        async with adapter.page(url):
            await asyncio.sleep(0.02)
            assert active == 1
        active -= 1

    await asyncio.gather(run_one(), run_one())
    assert max_active == 1
    assert len(calls) == 2


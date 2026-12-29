"""Browser mode wiring without opening a window or contacting any site."""
import sys
from types import ModuleType

import pytest

from app.adapters.ashby import AshbyAdapter
from app.core.config import get_settings
from app.core.errors import AppError


@pytest.mark.parametrize("headless", [True, False])
async def test_browser_mode_is_forwarded_and_cleanup_retained(monkeypatch, headless):
    settings = get_settings()
    monkeypatch.setattr(settings, "browser_automation_enabled", True)
    monkeypatch.setattr(settings, "browser_headless", headless)
    calls, cleanup = [], []

    class StubBrowser:
        async def new_context(self, **kwargs):
            raise RuntimeError("Stop before opening any page.")

        async def close(self):
            cleanup.append("browser")

    class StubChromium:
        async def launch(self, **kwargs):
            calls.append(kwargs)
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
    adapter = AshbyAdapter(None)
    with pytest.raises(AppError, match="Browser assistance stopped"):
        async with adapter.page("https://jobs.ashbyhq.com/1password/configuration-fixture"):
            pytest.fail("Startup must stop before page creation")
    assert calls[0]["headless"] is headless
    assert cleanup == ["browser", "playwright"]

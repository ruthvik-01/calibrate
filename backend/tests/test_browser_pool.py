"""Unit tests for the warm per-event-loop BrowserPool and headless asset blocking."""
import asyncio
import sys
from types import ModuleType, SimpleNamespace

import pytest

from app.adapters.ashby import AshbyAdapter, chromium_launch_kwargs
from app.adapters.browser_pool import (
    close_all_browser_pools,
    close_browser_pool,
    get_browser_pool,
)
from app.core.config import get_settings


def _install_pool_stub(monkeypatch, *, fail_new_context_on: set[int] | None = None):
    state = {
        "launches": [],
        "contexts": [],
        "closed_contexts": [],
        "closed_browsers": [],
        "stopped_playwrights": 0,
        "browsers": [],
        "context_attempts": 0,
        "route_handlers": [],
    }
    fail_set = fail_new_context_on or set()

    class StubPage:
        def set_default_timeout(self, timeout):
            pass

        def on(self, event, handler):
            pass

        async def goto(self, url, wait_until="domcontentloaded"):
            return None

    class StubContext:
        def __init__(self, idx, browser_idx):
            self.idx = idx
            self.browser_idx = browser_idx
            self.closed = False

        async def route(self, pattern, handler):
            state["route_handlers"].append(handler)

        async def route_web_socket(self, pattern, handler):
            pass

        async def new_page(self):
            return StubPage()

        async def close(self):
            self.closed = True
            state["closed_contexts"].append(self.idx)

    class StubBrowser:
        def __init__(self, idx):
            self.idx = idx
            self.connected = True
            self.closed = False

        def is_connected(self):
            return self.connected and not self.closed

        async def new_context(self, **kwargs):
            state["context_attempts"] += 1
            if state["context_attempts"] in fail_set:
                raise RuntimeError("Simulated context failure")
            ctx = StubContext(len(state["contexts"]) + 1, self.idx)
            state["contexts"].append(ctx)
            return ctx

        async def close(self):
            self.closed = True
            self.connected = False
            state["closed_browsers"].append(self.idx)

    class StubChromium:
        async def launch(self, **kwargs):
            idx = len(state["launches"]) + 1
            state["launches"].append(kwargs)
            browser = StubBrowser(idx)
            state["browsers"].append(browser)
            return browser

    class StubPlaywright:
        chromium = StubChromium()

        async def stop(self):
            state["stopped_playwrights"] += 1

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
    return state


async def test_browser_pool_reuses_warm_browser_and_isolates_contexts(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "browser_pool_recycle_after", 10)
    state = _install_pool_stub(monkeypatch)
    pool = get_browser_pool()
    kwargs = chromium_launch_kwargs(settings)

    seen_contexts = []
    for _ in range(3):
        async with pool.context(settings, launch_kwargs=kwargs) as ctx:
            seen_contexts.append(ctx)
            assert not ctx.closed
        assert ctx.closed

    assert len(state["launches"]) == 1
    assert len({c.idx for c in seen_contexts}) == 3
    assert state["closed_contexts"] == [1, 2, 3]
    assert state["closed_browsers"] == []

    await close_all_browser_pools()
    assert state["closed_browsers"] == [1]
    assert state["stopped_playwrights"] == 1


async def test_browser_pool_recycles_after_threshold_and_defers_while_active(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "browser_pool_recycle_after", 2)
    state = _install_pool_stub(monkeypatch)
    pool = get_browser_pool()
    kwargs = chromium_launch_kwargs(settings)

    gate_a = asyncio.Event()
    gate_b = asyncio.Event()
    both_open = asyncio.Event()
    opened = 0

    async def hold(wait_event):
        nonlocal opened
        async with pool.context(settings, launch_kwargs=kwargs) as ctx:
            opened += 1
            if opened == 2:
                both_open.set()
            await wait_event.wait()
            return ctx.browser_idx

    task_a = asyncio.create_task(hold(gate_a))
    task_b = asyncio.create_task(hold(gate_b))
    await both_open.wait()

    # Release task A first: threshold (2) reached, but task B is still active so browser must NOT close yet.
    gate_a.set()
    await task_a
    assert state["closed_browsers"] == []

    # Release task B: active_contexts drops to 0 -> browser recycles cleanly.
    gate_b.set()
    await task_b
    assert state["closed_browsers"] == [1]
    assert state["stopped_playwrights"] == 1

    # Next acquire launches a fresh browser #2.
    async with pool.context(settings, launch_kwargs=kwargs) as ctx:
        assert ctx.browser_idx == 2
    assert len(state["launches"]) == 2
    await close_browser_pool()


async def test_browser_pool_recovers_from_disconnect_and_context_failure(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "browser_pool_recycle_after", 10)
    state = _install_pool_stub(monkeypatch, fail_new_context_on={2})
    pool = get_browser_pool()
    kwargs = chromium_launch_kwargs(settings)

    async with pool.context(settings, launch_kwargs=kwargs) as ctx1:
        assert ctx1.browser_idx == 1

    # 2nd context attempt raises -> broken browser #1 is torn down immediately.
    with pytest.raises(RuntimeError, match="Simulated context failure"):
        async with pool.context(settings, launch_kwargs=kwargs):
            pass
    assert state["closed_browsers"] == [1]
    assert state["stopped_playwrights"] == 1

    # 3rd context launches healthy browser #2.
    async with pool.context(settings, launch_kwargs=kwargs) as ctx2:
        assert ctx2.browser_idx == 2

    # Simulate unexpected crash/disconnect on browser #2.
    state["browsers"][1].connected = False
    async with pool.context(settings, launch_kwargs=kwargs) as ctx3:
        assert ctx3.browser_idx == 3

    assert len(state["launches"]) == 3
    await close_browser_pool()


async def test_headless_guard_blocks_media_assets_but_preserves_recaptcha_and_scripts(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "browser_automation_enabled", True)
    monkeypatch.setattr(settings, "browser_headless", True)
    monkeypatch.setattr(settings, "browser_pool_enabled", True)
    monkeypatch.setattr(settings, "browser_block_media_assets", True)
    state = _install_pool_stub(monkeypatch)

    adapter = AshbyAdapter(None)
    url = "https://jobs.ashbyhq.com/1password/asset-guard-fixture"

    async with adapter.page(url) as (_, gate):
        guard = state["route_handlers"][-1]
        authorized = []

        async def fake_authorize():
            authorized.append(True)

        gate.update(hosted=True, approved=True, authorize=fake_authorize)

        async def run_route(req_url, resource_type, method="GET"):
            actions = []
            route = SimpleNamespace(
                request=SimpleNamespace(url=req_url, method=method, resource_type=resource_type),
                abort=lambda: _record(actions, "abort"),
                fallback=lambda: _record(actions, "fallback"),
            )
            await guard(route)
            return actions

        # Images, media, and fonts on allowed hosts are aborted in headless mode.
        assert await run_route("https://assets.ashbyhq.com/logo.png", "image") == ["abort"]
        assert await run_route("https://fonts.gstatic.com/s/inter.woff2", "font") == ["abort"]
        assert await run_route("https://cdn.ashbyprd.com/intro.mp4", "media") == ["abort"]

        # Document, script, stylesheet, xhr, fetch remain allowed.
        for rtype in ("document", "script", "stylesheet", "xhr", "fetch"):
            assert await run_route("https://jobs.ashbyhq.com/1password/app.js", rtype) == ["fallback"]

        # reCAPTCHA Enterprise requests are NEVER blocked, even for image/font assets, and still call authorize().
        assert await run_route("https://www.gstatic.com/recaptcha/releases/abc/logo.png", "image") == ["fallback"]
        assert await run_route("https://www.google.com/recaptcha/enterprise.js", "script") == ["fallback"]
        assert len(authorized) == 2

    await close_browser_pool()


async def _record(bucket, action):
    bucket.append(action)


def test_browser_pool_is_isolated_per_event_loop(monkeypatch):
    settings = get_settings()
    state = _install_pool_stub(monkeypatch)
    kwargs = chromium_launch_kwargs(settings)

    async def use_and_return_pool():
        pool = get_browser_pool()
        async with pool.context(settings, launch_kwargs=kwargs):
            pass
        await close_all_browser_pools()
        return pool

    pool_1 = asyncio.run(use_and_return_pool())
    pool_2 = asyncio.run(use_and_return_pool())

    assert pool_1 is not pool_2
    assert len(state["launches"]) == 2
    assert state["closed_browsers"] == [1, 2]


async def test_browser_pool_cleans_up_playwright_on_launch_cancellation(monkeypatch):
    settings = get_settings()
    kwargs = chromium_launch_kwargs(settings)
    started = 0
    stopped = 0
    launch_attempt = 0
    launch_entered = asyncio.Event()
    never = asyncio.Event()

    class StubContext:
        async def close(self):
            return None

    class StubBrowser:
        def is_connected(self):
            return True

        async def new_context(self, **kw):
            return StubContext()

        async def close(self):
            return None

    class StubChromium:
        async def launch(self, **kw):
            nonlocal launch_attempt
            launch_attempt += 1
            if launch_attempt == 1:
                launch_entered.set()
                await never.wait()
            return StubBrowser()

    class StubPlaywright:
        chromium = StubChromium()

        async def stop(self):
            nonlocal stopped
            stopped += 1

    class StubPlaywrightCtx:
        async def start(self):
            nonlocal started
            started += 1
            return StubPlaywright()

    playwright = ModuleType("playwright.async_api")
    playwright.async_playwright = lambda: StubPlaywrightCtx()
    playwright_package = ModuleType("playwright")
    playwright_package.__path__ = []
    playwright_package.async_api = playwright
    monkeypatch.setitem(sys.modules, "playwright", playwright_package)
    monkeypatch.setitem(sys.modules, "playwright.async_api", playwright)

    pool = get_browser_pool()

    async def acquire_first():
        async with pool.context(settings, launch_kwargs=kwargs):
            pass

    task = asyncio.create_task(acquire_first())
    await launch_entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert started == 1
    assert stopped == 1

    # Subsequent acquire + pool.close() leaves zero leaked drivers.
    async with pool.context(settings, launch_kwargs=kwargs):
        pass
    await close_browser_pool()
    assert started == 2
    assert stopped == 2


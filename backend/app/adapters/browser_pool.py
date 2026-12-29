"""Per-event-loop warm headless Chromium pool.

Reuses a single headless Chromium browser process per event loop while issuing
a fresh, isolated ``BrowserContext`` for every job operation so cookies,
storage, and ``context.route()`` gates remain strictly isolated.
"""

from __future__ import annotations

import asyncio
import logging
import weakref
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

logger = logging.getLogger(__name__)

_POOLS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, BrowserPool] = weakref.WeakKeyDictionary()


def _is_connected(browser: Any) -> bool:
    """Safely check Playwright browser connectivity (tolerating test stubs without is_connected)."""
    fn = getattr(browser, "is_connected", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            return False
    return True


class BrowserPool:
    """Manages one warm Chromium process per event loop with isolated contexts."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._playwright: Any = None
        self._browser: Any = None
        self._launch_kwargs: dict[str, Any] | None = None
        self._uses: int = 0
        self._active_contexts: int = 0
        self._needs_recycle: bool = False

    async def _close_unlocked(self) -> None:
        """Close the pooled browser and Playwright driver. Caller must hold ``self._lock``."""
        browser = self._browser
        playwright = self._playwright
        self._browser = None
        self._playwright = None
        self._launch_kwargs = None
        self._uses = 0
        self._needs_recycle = False

        cleanup_errors = []
        for name, resource, method in (("browser", browser, "close"), ("playwright", playwright, "stop")):
            if resource is None:
                continue
            try:
                await asyncio.wait_for(getattr(resource, method)(), timeout=10)
            except Exception:
                cleanup_errors.append(name)
        if cleanup_errors:
            logger.warning("browser_cleanup_failed", extra={"extra_fields": {"resources": cleanup_errors}})

    @asynccontextmanager
    async def context(self, settings: Any, *, launch_kwargs: dict[str, Any]) -> AsyncIterator[Any]:
        """Acquire a fresh isolated ``BrowserContext`` from the warm Chromium process."""
        from playwright.async_api import async_playwright

        normalized_kwargs = dict(launch_kwargs)
        async with self._lock:
            if self._browser is not None:
                disconnected = not _is_connected(self._browser)
                should_recycle_idle = self._active_contexts == 0 and (
                    self._needs_recycle or self._launch_kwargs != normalized_kwargs
                )
                if disconnected or should_recycle_idle:
                    await self._close_unlocked()

            if self._browser is None:
                self._playwright = await async_playwright().start()
                try:
                    self._browser = await self._playwright.chromium.launch(**normalized_kwargs)
                except BaseException:
                    await asyncio.shield(self._close_unlocked())
                    raise
                self._launch_kwargs = normalized_kwargs
                self._uses = 0
                self._needs_recycle = False

            try:
                ctx = await self._browser.new_context(service_workers="block", accept_downloads=False)
            except Exception:
                self._needs_recycle = True
                if self._active_contexts == 0:
                    await self._close_unlocked()
                raise

            self._uses += 1
            self._active_contexts += 1
            if self._uses >= settings.browser_pool_recycle_after:
                self._needs_recycle = True

        try:
            yield ctx
        finally:
            try:
                try:
                    await asyncio.wait_for(ctx.close(), timeout=10)
                except Exception:
                    logger.warning("browser_cleanup_failed", extra={"extra_fields": {"resources": ["context"]}})
            finally:
                async with self._lock:
                    self._active_contexts = max(0, self._active_contexts - 1)
                    if self._active_contexts == 0 and (
                        self._needs_recycle or (self._browser is not None and not _is_connected(self._browser))
                    ):
                        await self._close_unlocked()

    async def close(self) -> None:
        """Close the pooled browser and Playwright instance cleanly."""
        async with self._lock:
            await self._close_unlocked()


def get_browser_pool() -> BrowserPool:
    """Return the shared ``BrowserPool`` bound to the currently running event loop."""
    loop = asyncio.get_running_loop()
    pool = _POOLS.get(loop)
    if pool is None:
        pool = BrowserPool()
        _POOLS[loop] = pool
    return pool


async def close_browser_pool() -> None:
    """Close and remove the ``BrowserPool`` bound to the currently running event loop."""
    loop = asyncio.get_running_loop()
    pool = _POOLS.pop(loop, None)
    if pool is not None:
        await pool.close()


async def close_all_browser_pools() -> None:
    """Close any ``BrowserPool`` bound to the current running event loop (safe for app shutdown)."""
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    for loop, pool in list(_POOLS.items()):
        if loop is running_loop:
            _POOLS.pop(loop, None)
            await pool.close()

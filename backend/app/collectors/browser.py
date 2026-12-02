"""Headless Chromium (Playwright): JS-only sites and screenshots.

- The User-Agent is the crawler's own (site_web.USER_AGENT), not a browser's.
- 30 s per page, at most 2 tabs.
- One browser at a time across all processes (Redis lock), so MAX_TABS is the global
  limit. Tasks run in the "browser" queue (worker with concurrency 1).
- Navigation keeps the per-host rate limit of the site crawler (rl:web:<host>).
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass

import redis
import redis.asyncio as aioredis
from playwright.async_api import Browser, BrowserContext, Page, async_playwright
from playwright.async_api import Error as PlaywrightError

from app.collectors.site_web import DOMAIN_DELAY, USER_AGENT, _wait_slot, host_key
from app.core.config import settings

MAX_TABS = 2
TIMEOUT_MS = 30_000
IDLE_MS = 5_000  # extra wait for XHR after DOMContentLoaded
VIEWPORT = {"width": 1280, "height": 900}
MAX_SHOT_HEIGHT = 6_000
SHOT_QUALITY = 80
LOCK_KEY = "browser:lock"
LOCK_TTL = 300  # a crashed holder blocks the browser at most this long


@dataclass
class Rendered:
    key: str
    url: str
    status: str  # ok | http_<code> | error
    final_url: str = ""
    html: str = ""
    error: str | None = None


@dataclass
class Shot:
    key: str
    url: str
    status: str  # ok | http_<code> | error
    data: bytes | None = None
    error: str | None = None


@contextlib.contextmanager
def browser_lock(wait: float = 300) -> Iterator[bool]:
    """Yields False if another process holds the browser longer than `wait` seconds."""
    r = redis.Redis.from_url(settings.REDIS_URL)
    lock = r.lock(LOCK_KEY, timeout=LOCK_TTL, blocking_timeout=wait)
    got = lock.acquire()
    try:
        yield bool(got)
    finally:
        if got:
            with contextlib.suppress(redis.exceptions.LockError):
                lock.release()
        r.close()


async def _goto(page: Page, url: str, r: aioredis.Redis) -> int:
    """Open `url`; HTTP status of the main document (0 if unknown)."""
    host = host_key(url)
    if host:
        await _wait_slot(r, host, DOMAIN_DELAY)
    resp = await page.goto(url, wait_until="domcontentloaded", timeout=TIMEOUT_MS)
    with contextlib.suppress(PlaywrightError):
        await page.wait_for_load_state("networkidle", timeout=IDLE_MS)
    return resp.status if resp is not None else 0


async def _run[T](
    items: list[tuple[str, str, str | None]],
    work: Callable[
        [BrowserContext, aioredis.Redis, str, str, str | None], Awaitable[T]
    ],
) -> list[T]:
    sem = asyncio.Semaphore(MAX_TABS)
    r = aioredis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
    try:
        async with async_playwright() as pw:
            browser: Browser = await pw.chromium.launch(headless=True)
            context = await browser.new_context(
                user_agent=USER_AGENT,
                viewport=VIEWPORT,  # type: ignore[arg-type]
                locale="ru-RU",
                extra_http_headers={"Accept-Language": "uz,ru;q=0.9,en;q=0.5"},
            )
            context.set_default_timeout(TIMEOUT_MS)

            async def guarded(key: str, url: str, sel: str | None) -> T:
                async with sem:
                    return await work(context, r, key, url, sel)

            try:
                return list(
                    await asyncio.gather(*(guarded(k, u, s) for k, u, s in items))
                )
            finally:
                await browser.close()
    finally:
        await r.aclose()


async def _render_one(
    ctx: BrowserContext, r: aioredis.Redis, key: str, url: str, _: str | None
) -> Rendered:
    page = await ctx.new_page()
    try:
        status = await _goto(page, url, r)
        if status >= 400:
            return Rendered(key, url, f"http_{status}")
        return Rendered(key, url, "ok", page.url, await page.content())
    except (PlaywrightError, TimeoutError) as e:
        return Rendered(key, url, "error", error=str(e).splitlines()[0][:200])
    finally:
        await page.close()


async def _shot_one(
    ctx: BrowserContext, r: aioredis.Redis, key: str, url: str, selector: str | None
) -> Shot:
    page = await ctx.new_page()
    try:
        status = await _goto(page, url, r)
        if status >= 400:
            return Shot(key, url, f"http_{status}")
        el = await page.query_selector(selector) if selector else None
        if el is not None:
            data = await el.screenshot(type="jpeg", quality=SHOT_QUALITY)
        else:
            height = await page.evaluate("document.documentElement.scrollHeight")
            clip = {"x": 0, "y": 0, "width": VIEWPORT["width"],
                    "height": max(1, min(int(height or 0), MAX_SHOT_HEIGHT))}  # fmt: skip
            data = await page.screenshot(
                type="jpeg",
                quality=SHOT_QUALITY,
                full_page=True,
                clip=clip,  # type: ignore[arg-type]
            )
        return Shot(key, url, "ok", data)
    except (PlaywrightError, TimeoutError) as e:
        return Shot(key, url, "error", error=str(e).splitlines()[0][:200])
    finally:
        await page.close()


def render_pages(items: list[tuple[str, str]]) -> list[Rendered]:
    """[(key, url)] -> rendered HTML after JavaScript."""
    return asyncio.run(_run([(k, u, None) for k, u in items], _render_one))


def screenshot_pages(items: list[tuple[str, str, str | None]]) -> list[Shot]:
    """[(key, url, css selector or None)] -> JPEG (the element, or the page up to 6000 px)."""
    return asyncio.run(_run(items, _shot_one))

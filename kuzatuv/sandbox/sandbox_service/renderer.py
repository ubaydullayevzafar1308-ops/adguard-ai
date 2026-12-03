"""Рендер страницы в Chromium (Playwright): открыть URL, ждать до 10 с, вернуть финальный URL, HTML, скриншот.

Ограничения песочницы (7.5, 10 ТЗ):

* загрузки файлов запрещены: ``accept_downloads=False`` + отмена события ``download``;
* формы не отправляются: песочница ничего не кликает и не заполняет; скрипт инициализации отключает
  ``form.submit()``/``requestSubmit()`` и событие ``submit``; запросы не-GET/HEAD/OPTIONS блокируются;
* всплывающие окна закрываются, диалоги (alert/confirm) отклоняются, service worker'ы запрещены;
* хосты ``*.example`` отдаются из каталога лендингов (перехват ``context.route``), без DNS;
* общий жёсткий таймаут 30 с на запрос — в ``server.py`` (``asyncio.wait_for``).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from .landings import LandingStore
from .policy import DEFAULT_LOCAL_ZONES, Action, decide

log = logging.getLogger("sandbox.renderer")

MAX_WAIT_SECONDS = 10.0
# Раздел 7.5 ТЗ: «открыть, ждать 10 с». По умолчанию ждём все 10 с (отложенный JS-редирект тоже ловится);
# досрочный выход — только если клиент явно передал idle_seconds < wait_seconds.
DEFAULT_IDLE_SECONDS = MAX_WAIT_SECONDS
MAX_HTML_CHARS = 2_000_000
VIEWPORT = {"width": 1280, "height": 800}
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 "
    "KuzatuvSandbox/1.0"
)

# Отключает отправку форм на странице (вызывается до любых скриптов страницы и в каждом фрейме).
NO_FORMS_SCRIPT = """
(() => {
  const block = function () {
    try { window.__kuzatuvBlockedForms = (window.__kuzatuvBlockedForms || 0) + 1; } catch (e) {}
  };
  HTMLFormElement.prototype.submit = block;
  HTMLFormElement.prototype.requestSubmit = block;
  document.addEventListener('submit', (e) => { e.preventDefault(); e.stopImmediatePropagation(); block(); }, true);
})();
"""


class RenderError(Exception):
    """Страницу не удалось открыть (DNS, отказ соединения, недопустимый ответ). Текст — на русском."""


@dataclass
class RenderResult:
    url: str
    final_url: str
    status: int | None
    title: str
    html: str
    html_truncated: bool
    screenshot_png_b64: str
    redirect_chain: list[str]
    blocked: list[dict[str, str]] = field(default_factory=list)
    downloads_blocked: list[str] = field(default_factory=list)
    elapsed_ms: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "final_url": self.final_url,
            "status": self.status,
            "title": self.title,
            "html": self.html,
            "html_truncated": self.html_truncated,
            "screenshot_png_b64": self.screenshot_png_b64,
            "redirect_chain": self.redirect_chain,
            "blocked": self.blocked,
            "downloads_blocked": self.downloads_blocked,
            "elapsed_ms": self.elapsed_ms,
        }


class Renderer(Protocol):
    ready: bool

    async def start(self) -> None: ...

    async def close(self) -> None: ...

    async def render(self, url: str, *, wait_seconds: float, idle_seconds: float) -> RenderResult: ...


class NavigationTracker:
    """Цепочка переходов главного фрейма и время последнего перехода (HTTP-редиректы, JS, meta refresh)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.chain: list[str] = []
        self.last_change = clock()

    def add(self, url: str) -> None:
        if not url or url.startswith(("about:", "data:")):
            return
        if not self.chain or self.chain[-1] != url:
            self.chain.append(url)
        self.last_change = self.clock()

    def touch(self) -> None:
        self.last_change = self.clock()


async def wait_until_settled(
    tracker: NavigationTracker,
    *,
    started: float,
    wait_seconds: float,
    idle_seconds: float,
    is_loaded: Callable[[], bool],
    sleep: Callable[[float], Any] = asyncio.sleep,
    step: float = 0.1,
) -> None:
    """Ждать «до wait_seconds»: досрочно, когда страница загружена и idle_seconds нет новых переходов.

    idle_seconds >= wait_seconds (умолчание DEFAULT_IDLE_SECONDS = 10) — ждать ровно wait_seconds («ждать 10 с»).
    """
    deadline = started + max(0.0, min(wait_seconds, MAX_WAIT_SECONDS))
    clock = tracker.clock
    while True:
        now = clock()
        if now >= deadline:
            return
        if is_loaded() and now - tracker.last_change >= idle_seconds:
            return
        await sleep(min(step, max(0.0, deadline - now)))


class PlaywrightRenderer:
    def __init__(
        self,
        landings: LandingStore,
        *,
        zones: tuple[str, ...] = DEFAULT_LOCAL_ZONES,
        block_trackers: bool = True,
        allow_external: bool = True,
        max_concurrency: int = 2,
    ) -> None:
        self.landings = landings
        self.zones = zones
        self.block_trackers = block_trackers
        self.allow_external = allow_external
        self._sem = asyncio.Semaphore(max_concurrency)
        self._pw: Any = None
        self._browser: Any = None
        self._lock = asyncio.Lock()
        self.ready = False

    async def start(self) -> None:
        async with self._lock:
            if self._browser is not None and self._browser.is_connected():
                self.ready = True
                return
            from playwright.async_api import async_playwright

            if self._pw is None:
                self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch(
                headless=True,
                args=["--disable-dev-shm-usage", "--disable-background-networking", "--no-first-run"],
            )
            self.ready = True
            log.info("Chromium запущен: %s", self._browser.version)

    async def close(self) -> None:
        self.ready = False
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:  # noqa: BLE001
                log.warning("Ошибка при закрытии браузера", exc_info=True)
            self._browser = None
        if self._pw is not None:
            await self._pw.stop()
            self._pw = None

    async def render(
        self, url: str, *, wait_seconds: float = MAX_WAIT_SECONDS, idle_seconds: float = DEFAULT_IDLE_SECONDS
    ) -> RenderResult:
        async with self._sem:
            if self._browser is None or not self._browser.is_connected():
                await self.start()
            return await self._render(url, wait_seconds=wait_seconds, idle_seconds=idle_seconds)

    async def _route(self, route: Any, blocked: list[dict[str, str]]) -> None:
        req = route.request
        decision = decide(
            req.url,
            req.method,
            zones=self.zones,
            block_trackers=self.block_trackers,
            allow_external=self.allow_external,
        )
        if decision.action is Action.LOCAL:
            local = self.landings.get(req.url)
            if local is None:
                await route.fulfill(
                    status=404, body="Не найдено", headers={"Content-Type": "text/plain; charset=utf-8"}
                )
            else:
                await route.fulfill(status=200, body=local.body, headers=local.headers)
            return
        if decision.action is Action.ABORT:
            blocked.append({"url": req.url[:500], "reason": decision.reason})
            await route.abort("blockedbyclient")
            return
        await route.continue_()

    async def _render(self, url: str, *, wait_seconds: float, idle_seconds: float) -> RenderResult:
        loop_clock = time.monotonic
        started = loop_clock()
        tracker = NavigationTracker(loop_clock)
        blocked: list[dict[str, str]] = []
        downloads: list[str] = []
        loaded = {"value": False}

        context = await self._browser.new_context(
            accept_downloads=False,
            service_workers="block",
            ignore_https_errors=True,
            java_script_enabled=True,
            viewport=VIEWPORT,
            user_agent=USER_AGENT,
            locale="uz-UZ",
        )
        try:
            await context.add_init_script(NO_FORMS_SCRIPT)
            await context.route("**/*", lambda route: self._route(route, blocked))
            page = await context.new_page()

            def on_request(request: Any) -> None:
                try:
                    if request.is_navigation_request() and request.frame == page.main_frame:
                        tracker.add(request.url)
                except Exception:  # noqa: BLE001 — фрейм мог уже отсоединиться
                    pass

            def on_frame_navigated(frame: Any) -> None:
                if frame == page.main_frame:
                    tracker.add(frame.url)
                    loaded["value"] = False

            def on_load(_: Any) -> None:
                loaded["value"] = True
                tracker.touch()

            def on_download(download: Any) -> None:
                if download.url[:500] not in downloads:
                    downloads.append(download.url[:500])
                asyncio.ensure_future(download.cancel())

            page.on("request", on_request)
            page.on("framenavigated", on_frame_navigated)
            page.on("load", on_load)
            page.on("download", on_download)
            page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.dismiss()))
            page.on("popup", lambda popup: asyncio.ensure_future(popup.close()))
            context.on("page", lambda p: None if p == page else asyncio.ensure_future(p.close()))

            nav_timeout_ms = int(max(1.0, min(wait_seconds, MAX_WAIT_SECONDS) + 5.0) * 1000)
            status: int | None = None
            try:
                response = await page.goto(url, wait_until="domcontentloaded", timeout=nav_timeout_ms)
                status = response.status if response is not None else None
            except Exception as exc:  # noqa: BLE001
                message = str(exc)
                if "Download is starting" in message or downloads:
                    if url[:500] not in downloads:
                        downloads.append(url[:500])
                    loaded["value"] = True
                else:
                    raise RenderError(f"Не удалось открыть страницу: {_short(message)}") from exc

            await wait_until_settled(
                tracker,
                started=started,
                wait_seconds=wait_seconds,
                idle_seconds=idle_seconds,
                is_loaded=lambda: loaded["value"],
            )
            html, title = await _snapshot(page)
            truncated = len(html) > MAX_HTML_CHARS
            if truncated:
                html = html[:MAX_HTML_CHARS]
            try:
                png = await page.screenshot(type="png", full_page=False, timeout=5000, animations="disabled")
            except Exception:  # noqa: BLE001
                log.warning("Скриншот не снят", exc_info=True)
                png = b""
            final_url = page.url if page.url and not page.url.startswith("about:") else url
            chain = tracker.chain or [url]
            if chain[-1] != final_url:
                chain.append(final_url)
            return RenderResult(
                url=url,
                final_url=final_url,
                status=status,
                title=title,
                html=html,
                html_truncated=truncated,
                screenshot_png_b64=base64.b64encode(png).decode("ascii"),
                redirect_chain=chain,
                blocked=blocked[:200],
                downloads_blocked=downloads,
                elapsed_ms=int((loop_clock() - started) * 1000),
            )
        finally:
            try:
                await asyncio.shield(context.close())
            except Exception:  # noqa: BLE001
                log.warning("Контекст не закрыт", exc_info=True)


async def _snapshot(page: Any) -> tuple[str, str]:
    """HTML и заголовок; если страница как раз уходит на новый адрес — короткий повтор."""
    last_exc: Exception | None = None
    for _ in range(5):
        try:
            return await page.content(), await page.title()
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            await asyncio.sleep(0.3)
    raise RenderError(f"Не удалось получить HTML страницы: {_short(str(last_exc))}")


def _short(message: str, limit: int = 300) -> str:
    first = message.strip().splitlines()[0] if message.strip() else "ошибка"
    return first[:limit]

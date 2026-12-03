"""Логика рендера без настоящего браузера: перехват запросов, ожидание, цепочка редиректов, загрузки, формы."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from sandbox_service.landings import LandingStore
from sandbox_service.renderer import (
    DEFAULT_IDLE_SECONDS,
    MAX_WAIT_SECONDS,
    NO_FORMS_SCRIPT,
    NavigationTracker,
    PlaywrightRenderer,
    RenderError,
    wait_until_settled,
)

PNG = b"\x89PNG\r\n\x1a\nfake"


# ------------------------------------------------------------------ фейки Playwright


class FakeRequest:
    def __init__(self, url: str, method: str = "GET", nav: bool = False, frame: Any = None) -> None:
        self.url, self.method, self._nav, self.frame = url, method, nav, frame

    def is_navigation_request(self) -> bool:
        return self._nav


class FakeRoute:
    def __init__(self, request: FakeRequest) -> None:
        self.request = request
        self.result: tuple | None = None

    async def fulfill(self, status: int, body: Any, headers: dict) -> None:
        self.result = ("fulfill", status, body, headers)

    async def abort(self, code: str) -> None:
        self.result = ("abort", code)

    async def continue_(self) -> None:
        self.result = ("continue",)


class FakeFrame:
    url = "about:blank"


class FakeDownload:
    def __init__(self, url: str) -> None:
        self.url = url
        self.cancelled = False

    async def cancel(self) -> None:
        self.cancelled = True


class FakeResponse:
    status = 200


class FakePage:
    def __init__(self, navs: list[str], *, goto_error: str | None = None, html: str = "<html></html>", download=None):
        self.navs, self.goto_error, self.html, self.download = navs, goto_error, html, download
        self.handlers: dict[str, list] = {}
        self.main_frame = FakeFrame()
        self.url = "about:blank"

    def on(self, event: str, fn) -> None:
        self.handlers.setdefault(event, []).append(fn)

    def emit(self, event: str, arg: Any) -> None:
        for fn in self.handlers.get(event, []):
            fn(arg)

    async def goto(self, url: str, wait_until: str, timeout: int):
        assert wait_until == "domcontentloaded"
        assert timeout <= 15000
        for nav in self.navs:
            self.emit("request", FakeRequest(nav, nav=True, frame=self.main_frame))
            # подресурс и запрос дочернего фрейма не попадают в цепочку
            self.emit("request", FakeRequest(nav + "style.css", nav=False, frame=self.main_frame))
            self.emit("request", FakeRequest("https://iframe.example/", nav=True, frame=object()))
            self.url = nav
            self.main_frame.url = nav
            self.emit("framenavigated", self.main_frame)
            self.emit("load", self)
            await asyncio.sleep(0)
        if self.download is not None:
            self.emit("download", self.download)
            await asyncio.sleep(0)
        if self.goto_error:
            raise Exception(self.goto_error)
        return FakeResponse()

    async def content(self) -> str:
        return self.html

    async def title(self) -> str:
        return "Sarlavha"

    async def screenshot(self, **kw) -> bytes:
        assert kw["full_page"] is False and kw["type"] == "png"
        return PNG


class FakeContext:
    def __init__(self, page: FakePage) -> None:
        self.page = page
        self.init_scripts: list[str] = []
        self.routes: list = []
        self.closed = False

    async def add_init_script(self, script: str) -> None:
        self.init_scripts.append(script)

    async def route(self, pattern: str, handler) -> None:
        self.routes.append((pattern, handler))

    async def new_page(self) -> FakePage:
        return self.page

    def on(self, event: str, fn) -> None:
        pass

    async def close(self) -> None:
        self.closed = True


class FakeBrowser:
    def __init__(self, page: FakePage) -> None:
        self.context = FakeContext(page)
        self.context_kwargs: dict | None = None

    def is_connected(self) -> bool:
        return True

    async def new_context(self, **kw) -> FakeContext:
        self.context_kwargs = kw
        return self.context


def make_renderer(landings_dir: Path, page: FakePage) -> tuple[PlaywrightRenderer, FakeBrowser]:
    renderer = PlaywrightRenderer(LandingStore(landings_dir))
    browser = FakeBrowser(page)
    renderer._browser = browser
    renderer.ready = True
    return renderer, browser


# ------------------------------------------------------------------ рендер


async def test_js_redirect_chain_and_safe_context(landings_dir: Path) -> None:
    start = "https://go.fastprofit.example/?aff=syn101"
    final = "https://fastprofit.example/start/"
    page = FakePage([start, final], html="<html>ym(97340218, 'init')</html>")
    renderer, browser = make_renderer(landings_dir, page)
    result = await renderer.render(start, wait_seconds=10, idle_seconds=0.05)

    assert result.final_url == final
    assert result.redirect_chain == [start, final]
    assert result.status == 200
    assert "ym(97340218" in result.html
    assert result.title == "Sarlavha"
    assert result.screenshot_png_b64
    assert result.elapsed_ms < 5000
    kw = browser.context_kwargs
    assert kw is not None
    assert kw["accept_downloads"] is False  # без загрузок
    assert kw["service_workers"] == "block"
    assert browser.context.init_scripts == [NO_FORMS_SCRIPT]
    assert browser.context.routes and browser.context.routes[0][0] == "**/*"
    assert browser.context.closed


def test_no_forms_script_blocks_submission() -> None:
    assert "HTMLFormElement.prototype.submit" in NO_FORMS_SCRIPT
    assert "HTMLFormElement.prototype.requestSubmit" in NO_FORMS_SCRIPT
    assert "preventDefault" in NO_FORMS_SCRIPT and "'submit'" in NO_FORMS_SCRIPT


async def test_download_event_is_cancelled(landings_dir: Path) -> None:
    download = FakeDownload("https://fastprofit.example/files/shartnoma.pdf")
    page = FakePage(["https://selftest.example/download/"], download=download)
    renderer, browser = make_renderer(landings_dir, page)
    result = await renderer.render("https://selftest.example/download/", wait_seconds=10, idle_seconds=0.05)
    await asyncio.sleep(0)
    assert download.cancelled
    assert result.downloads_blocked == [download.url]


async def test_navigation_to_file_download_is_reported(landings_dir: Path) -> None:
    url = "https://fastprofit.example/files/shartnoma.pdf"
    page = FakePage([], goto_error="Download is starting")
    renderer, browser = make_renderer(landings_dir, page)
    result = await renderer.render(url, wait_seconds=10, idle_seconds=0.05)
    assert result.downloads_blocked == [url]
    assert result.final_url == url
    assert browser.context.closed


async def test_navigation_error_raises_render_error_and_closes_context(landings_dir: Path) -> None:
    page = FakePage([], goto_error="net::ERR_NAME_NOT_RESOLVED at https://no-such.org/\n=== logs ===")
    renderer, browser = make_renderer(landings_dir, page)
    with pytest.raises(RenderError) as exc:
        await renderer.render("https://no-such.org/", wait_seconds=10, idle_seconds=0.05)
    assert "ERR_NAME_NOT_RESOLVED" in str(exc.value)
    assert "logs" not in str(exc.value)
    assert browser.context.closed


async def test_cancellation_closes_context(landings_dir: Path) -> None:
    page = FakePage(["https://selftest.example/hang/"])
    renderer, browser = make_renderer(landings_dir, page)
    task = asyncio.create_task(renderer.render("https://selftest.example/hang/", wait_seconds=10, idle_seconds=10))
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert browser.context.closed


# ------------------------------------------------------------------ перехват запросов


async def test_route_serves_landing_locally(landings_dir: Path) -> None:
    renderer = PlaywrightRenderer(LandingStore(landings_dir))
    blocked: list[dict] = []
    route = FakeRoute(FakeRequest("https://luckyspin-win.example/?ref=syn_kino_tv"))
    await renderer._route(route, blocked)
    assert route.result is not None and route.result[0] == "fulfill" and route.result[1] == 200
    assert b"ym(96170431" in route.result[2]
    assert route.result[3]["Content-Type"].startswith("text/html")
    missing = FakeRoute(FakeRequest("https://luckyspin-win.example/nope/"))
    await renderer._route(missing, blocked)
    assert missing.result is not None and missing.result[1] == 404
    assert blocked == []


async def test_route_blocks_post_and_trackers(landings_dir: Path) -> None:
    renderer = PlaywrightRenderer(LandingStore(landings_dir))
    blocked: list[dict] = []
    post = FakeRoute(FakeRequest("https://luckyspin-win.example/register", method="POST"))
    tracker = FakeRoute(FakeRequest("https://mc.yandex.ru/metrika/tag.js"))
    internal = FakeRoute(FakeRequest("http://postgres:5432/"))
    external = FakeRoute(FakeRequest("https://cdn.jsdelivr.net/npm/x.js"))
    for r in (post, tracker, internal, external):
        await renderer._route(r, blocked)
    assert post.result == ("abort", "blockedbyclient")
    assert tracker.result == ("abort", "blockedbyclient")
    assert internal.result == ("abort", "blockedbyclient")
    assert external.result == ("continue",)
    assert [b["url"] for b in blocked] == [
        "https://luckyspin-win.example/register",
        "https://mc.yandex.ru/metrika/tag.js",
        "http://postgres:5432/",
    ]


# ------------------------------------------------------------------ ожидание «до 10 с»


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += max(seconds, 0.001)


async def test_settle_returns_early_after_idle() -> None:
    clock = FakeClock()
    tracker = NavigationTracker(clock)
    tracker.add("https://a.example/")
    await wait_until_settled(
        tracker, started=clock(), wait_seconds=10, idle_seconds=3, is_loaded=lambda: True, sleep=clock.sleep
    )
    assert 103.0 <= clock.now < 103.5


async def test_settle_waits_full_10s_if_not_loaded_and_caps_wait() -> None:
    clock = FakeClock()
    tracker = NavigationTracker(clock)
    await wait_until_settled(
        tracker, started=clock(), wait_seconds=25, idle_seconds=1, is_loaded=lambda: False, sleep=clock.sleep
    )
    assert clock.now == pytest.approx(110.0, abs=0.2)


async def test_settle_full_wait_when_idle_equals_wait() -> None:
    clock = FakeClock()
    tracker = NavigationTracker(clock)
    await wait_until_settled(
        tracker, started=clock(), wait_seconds=10, idle_seconds=10, is_loaded=lambda: True, sleep=clock.sleep
    )
    assert clock.now == pytest.approx(110.0, abs=0.2)


async def test_settle_new_navigation_extends_wait() -> None:
    clock = FakeClock()
    tracker = NavigationTracker(clock)
    tracker.add("https://go.fastprofit.example/")
    started = clock()

    async def sleep(seconds: float) -> None:
        await clock.sleep(seconds)
        if abs(clock.now - 102.0) < 0.05:  # JS-редирект через 2 с
            tracker.add("https://fastprofit.example/start/")

    await wait_until_settled(
        tracker, started=started, wait_seconds=10, idle_seconds=3, is_loaded=lambda: True, sleep=sleep
    )
    assert 105.0 <= clock.now < 105.5
    assert tracker.chain == ["https://go.fastprofit.example/", "https://fastprofit.example/start/"]


def test_default_idle_is_full_10s_wait() -> None:
    """Раздел 7.5: «открыть, ждать 10 с» — по умолчанию без досрочного выхода."""
    assert MAX_WAIT_SECONDS == 10.0
    assert DEFAULT_IDLE_SECONDS == MAX_WAIT_SECONDS


async def test_settle_default_catches_redirect_delayed_over_3s() -> None:
    """С умолчаниями редирект через 7 с после загрузки ловится, ожидание длится все 10 с."""
    clock = FakeClock()
    tracker = NavigationTracker(clock)
    tracker.add("https://go.slow.example/")
    started = clock()

    async def sleep(seconds: float) -> None:
        await clock.sleep(seconds)
        if abs(clock.now - 107.0) < 0.05 and len(tracker.chain) == 1:  # отложенный JS-редирект через 7 с
            tracker.add("https://slow.example/landing/")

    await wait_until_settled(
        tracker,
        started=started,
        wait_seconds=MAX_WAIT_SECONDS,
        idle_seconds=DEFAULT_IDLE_SECONDS,
        is_loaded=lambda: True,
        sleep=sleep,
    )
    assert clock.now == pytest.approx(110.0, abs=0.2)
    assert tracker.chain == ["https://go.slow.example/", "https://slow.example/landing/"]


async def test_render_default_waits_full_10s(landings_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``render(url)`` без параметров передаёт в ожидание wait=10, idle=10."""
    import sandbox_service.renderer as renderer_mod

    seen: dict[str, float] = {}

    async def fake_settle(tracker, *, started, wait_seconds, idle_seconds, is_loaded, **kw):  # type: ignore[no-untyped-def]
        seen.update(wait_seconds=wait_seconds, idle_seconds=idle_seconds)

    monkeypatch.setattr(renderer_mod, "wait_until_settled", fake_settle)
    start = "https://go.fastprofit.example/"
    renderer, _ = make_renderer(landings_dir, FakePage([start], html="<html></html>"))
    await renderer.render(start)
    assert seen == {"wait_seconds": 10.0, "idle_seconds": 10.0}


def test_tracker_dedup_and_ignores_blank() -> None:
    t = NavigationTracker()
    for u in ["about:blank", "https://a.example/", "https://a.example/", "https://b.example/", "data:text/html,x"]:
        t.add(u)
    assert t.chain == ["https://a.example/", "https://b.example/"]

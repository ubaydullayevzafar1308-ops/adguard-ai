"""TmeClient: только t.me без авторизации, TME_MAX_RPM, задержка 0–3 с, пауза 60→120→300 на 429 (respx)."""

from __future__ import annotations

import asyncio

import httpx
import pytest
import respx

from kuzatuv.collector.client import (
    BACKOFF_429,
    RateLimiter,
    StopRequested,
    TmeClient,
    TmeHTTPError,
    TmeRateLimitedError,
)


class FakeTime:
    """Подмена часов и sleep: sleep двигает время, ничего не ждёт."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(round(seconds, 3))
        self.now += seconds


def _client(ft: FakeTime, **kw) -> TmeClient:  # type: ignore[no-untyped-def]
    kw.setdefault("jitter", lambda a, b: 0.0)
    return TmeClient(sleep=ft.sleep, clock=ft.clock, **kw)


@respx.mock
async def test_429_backoff_60_120_300_then_success(daryo_html: str) -> None:
    route = respx.get("https://t.me/s/daryo").mock(
        side_effect=[
            httpx.Response(429),
            httpx.Response(429),
            httpx.Response(429),
            httpx.Response(200, text=daryo_html),
        ]
    )
    ft = FakeTime()
    async with _client(ft) as c:
        html = await c.fetch_channel_page("daryo")
    assert html == daryo_html and route.call_count == 4
    assert [s for s in ft.sleeps if s >= 60] == [60.0, 120.0, 300.0]  # краулер ждёт


@respx.mock
async def test_429_level_resets_after_success_and_gives_up() -> None:
    respx.get("https://t.me/s/chan_a").mock(side_effect=[httpx.Response(429), httpx.Response(200, text="ok")])
    respx.get("https://t.me/s/chan_b").mock(return_value=httpx.Response(429))
    ft = FakeTime()
    async with _client(ft, max_429_retries=4) as c:
        await c.fetch_channel_page("chan_a")
        assert [s for s in ft.sleeps if s >= 60] == [60.0]
        ft.sleeps.clear()
        with pytest.raises(TmeRateLimitedError):
            await c.fetch_channel_page("chan_b")
    # после успеха эскалация начинается заново с 60; дальше 300 — потолок
    assert [s for s in ft.sleeps if s >= 60] == [60.0, 120.0, 300.0, 300.0]


@respx.mock
async def test_retry_after_header_respected_if_longer() -> None:
    respx.get("https://t.me/s/chan_a").mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "90"}), httpx.Response(200, text="ok")]
    )
    ft = FakeTime()
    async with _client(ft) as c:
        await c.fetch_channel_page("chan_a")
    assert [s for s in ft.sleeps if s >= 60] == [90.0]


@respx.mock
async def test_random_delay_0_3_seconds_before_each_request() -> None:
    respx.get("https://t.me/s/chan_a").mock(return_value=httpx.Response(200, text="ok"))
    calls: list[tuple[float, float]] = []

    def jitter(a: float, b: float) -> float:
        calls.append((a, b))
        return 2.5

    ft = FakeTime()
    async with _client(ft, jitter=jitter) as c:
        await c.fetch_channel_page("chan_a")
        await c.fetch_channel_page("chan_a")
    assert calls == [(0.0, 3.0), (0.0, 3.0)]
    assert ft.sleeps == [2.5, 2.5]


async def test_rate_limiter_sliding_window() -> None:
    ft = FakeTime()
    limiter = RateLimiter(3, clock=ft.clock, sleep=ft.sleep)
    for _ in range(3):
        await limiter.acquire()
    assert ft.sleeps == []
    await limiter.acquire()  # 4-й запрос в ту же минуту — ждём до конца окна
    assert len(ft.sleeps) == 1 and 60.0 <= ft.sleeps[0] <= 60.1
    with pytest.raises(ValueError):
        RateLimiter(0, clock=ft.clock, sleep=ft.sleep)


@respx.mock
async def test_tme_max_rpm_limits_all_requests_including_embed() -> None:
    respx.get(url__regex=r"https://t\.me/.*").mock(return_value=httpx.Response(200, text="ok"))
    ft = FakeTime()
    async with _client(ft, max_rpm=2) as c:
        start = ft.now
        await c.fetch_channel_page("chan_a")
        await c.fetch_embed("chan_a", 5)
        await c.fetch_channel_page("chan_a", before=5)  # третий запрос — уже следующая минута
        assert ft.now - start >= 60
        assert c.requests_made == 3


@respx.mock
async def test_urls_history_and_embed() -> None:
    page = respx.get("https://t.me/s/daryo", params={"before": "139798"}).mock(return_value=httpx.Response(200))
    embed = respx.get("https://t.me/daryo/139798", params={"embed": "1"}).mock(return_value=httpx.Response(200))
    ft = FakeTime()
    async with _client(ft) as c:
        await c.fetch_channel_page("@daryo", before=139798)
        await c.fetch_embed("daryo", 139798)
        with pytest.raises(ValueError):
            await c.fetch_channel_page("../etc")
    assert page.called and embed.called


@respx.mock
async def test_no_cookies_no_auth_headers() -> None:
    route = respx.get("https://t.me/s/chan_a").mock(
        return_value=httpx.Response(200, text="ok", headers={"Set-Cookie": "stel_ssid=abc; Path=/; Domain=t.me"})
    )
    ft = FakeTime()
    async with _client(ft) as c:
        await c.fetch_channel_page("chan_a")
        await c.fetch_channel_page("chan_a")
        assert len(c.http.cookies.jar) == 0
    for call in route.calls:
        assert "cookie" not in call.request.headers
        assert "authorization" not in call.request.headers


@respx.mock
async def test_transport_error_retried_once() -> None:
    ok = respx.get("https://t.me/s/chan_a").mock(side_effect=[httpx.ReadError("обрыв"), httpx.Response(200, text="ok")])
    respx.get("https://t.me/s/chan_b").mock(side_effect=httpx.ConnectError("нет сети"))
    ft = FakeTime()
    async with _client(ft) as c:
        assert await c.fetch_channel_page("chan_a") == "ok"
        assert ok.call_count == 2 and 5.0 in ft.sleeps
        with pytest.raises(httpx.ConnectError):
            await c.fetch_channel_page("chan_b")


@respx.mock
async def test_http_errors() -> None:
    respx.get("https://t.me/s/chan_a").mock(return_value=httpx.Response(500))
    ft = FakeTime()
    async with _client(ft) as c:
        with pytest.raises(TmeHTTPError):
            await c.fetch_channel_page("chan_a")


@respx.mock
async def test_fetch_image_only_from_telegram_cdn(png_bytes: bytes) -> None:
    cdn = respx.get("https://cdn4.telesco.pe/file/a.jpg").mock(return_value=httpx.Response(200, content=png_bytes))
    other = respx.get("https://evil.example/a.jpg").mock(return_value=httpx.Response(200, content=b"x"))
    respx.get("https://cdn4.telesco.pe/file/missing.jpg").mock(return_value=httpx.Response(404))
    ft = FakeTime()
    async with _client(ft) as c:
        assert await c.fetch_image("https://cdn4.telesco.pe/file/a.jpg") == png_bytes
        assert await c.fetch_image("https://evil.example/a.jpg") is None
        assert await c.fetch_image("http://cdn4.telesco.pe/file/a.jpg") is None  # только https
        assert await c.fetch_image("https://cdn4.telesco.pe/file/missing.jpg") is None
    assert cdn.call_count == 1 and not other.called


@respx.mock
async def test_image_on_tme_host_not_fetched_bypassing_tme_limiter(png_bytes: bytes) -> None:
    """Картинка с хоста t.me не качается через лимит картинок в обход TME_MAX_RPM/задержки/пауз на 429."""
    tme_img = respx.get("https://t.me/i/userpic/320/daryo.jpg").mock(
        return_value=httpx.Response(200, content=png_bytes)
    )
    sub_img = respx.get("https://www.t.me/a.jpg").mock(return_value=httpx.Response(200, content=png_bytes))
    ft = FakeTime()
    async with _client(ft) as c:
        assert not c.image_url_allowed("https://t.me/i/userpic/320/daryo.jpg")
        assert not c.image_url_allowed("https://www.t.me/a.jpg")
        assert c.image_url_allowed("https://cdn4.telesco.pe/file/a.jpg")
        assert await c.fetch_image("https://t.me/i/userpic/320/daryo.jpg") is None
        assert await c.fetch_image("https://www.t.me/a.jpg") is None
    assert not tme_img.called and not sub_img.called


@respx.mock
async def test_stop_interrupts_backoff() -> None:
    respx.get("https://t.me/s/chan_a").mock(return_value=httpx.Response(429))
    stop = asyncio.Event()
    c = TmeClient(stop=stop, jitter=lambda a, b: 0.0)
    task = asyncio.create_task(c.fetch_channel_page("chan_a"))
    await asyncio.sleep(0.2)
    stop.set()
    with pytest.raises(StopRequested):
        await asyncio.wait_for(task, 5)  # не ждём 60 с паузы
    await c.aclose()


def test_backoff_constants() -> None:
    assert BACKOFF_429 == (60.0, 120.0, 300.0)

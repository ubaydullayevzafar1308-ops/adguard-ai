"""Тик опроса: выбор каналов, лента + история ``?before=``, без дублей, 429, перепроверки и пропуски (respx)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import respx
from sqlalchemy import func, select

from kuzatuv.collector import poller, service
from kuzatuv.collector.client import TmeClient
from kuzatuv.collector.models import Post
from kuzatuv.core.events import POST_CAPTURED, POST_DELETED, OutboxEvent

SETTINGS = SimpleNamespace(tme_max_rpm=20, poll_hot_minutes=15, poll_cold_minutes=60)


class FakeTime:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(round(seconds, 3))
        self.now += seconds


def _client(ft: FakeTime, stop: asyncio.Event | None = None) -> TmeClient:
    return TmeClient(max_rpm=SETTINGS.tme_max_rpm, sleep=ft.sleep, clock=ft.clock, jitter=lambda a, b: 1.5, stop=stop)


async def _count(sessionmaker, model, *where) -> int:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s:
        stmt = select(func.count()).select_from(model)
        for w in where:
            stmt = stmt.where(w)
        return int((await s.execute(stmt)).scalar_one())


async def _add(sessionmaker, username: str, **kw) -> service.ChannelOut:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s, s.begin():
        ch, _ = await service.add_channel(s, username, **kw)
    return ch


@respx.mock
async def test_new_channel_page_history_images_and_no_duplicates(
    sessionmaker, blob_store, make_page, png_bytes
) -> None:  # type: ignore[no-untyped-def]
    await _add(sessionmaker, "syn_news", priority="hot")
    off = await _add(sessionmaker, "syn_off", priority="hot", enabled=False)
    main = respx.get(url__regex=r"^https://t\.me/s/syn_news$").mock(
        return_value=httpx.Response(200, text=make_page("syn_news", list(range(41, 61)), images=True))
    )
    hist1 = respx.get("https://t.me/s/syn_news", params={"before": "41"}).mock(
        return_value=httpx.Response(200, text=make_page("syn_news", list(range(21, 41)), images=True))
    )
    hist2 = respx.get("https://t.me/s/syn_news", params={"before": "21"}).mock(
        return_value=httpx.Response(200, text=make_page("syn_news", list(range(1, 21)), images=True))
    )
    cdn = respx.get(url__regex=r"https://cdn4\.telesco\.pe/file/.*").mock(
        return_value=httpx.Response(200, content=png_bytes)
    )
    disabled = respx.get(url__regex=r"https://t\.me/s/syn_off.*").mock(return_value=httpx.Response(200))
    respx.get(url__regex=r"https://t\.me/syn_news/\d+").mock(return_value=httpx.Response(500))

    ft = FakeTime()
    stats = poller.TickStats()
    async with _client(ft) as client:
        polled = await poller.poll_due_channels(
            sessionmaker, settings=SETTINGS, stop=asyncio.Event(), client=client, stats=stats
        )
    assert polled == 1
    assert main.call_count == 1 and hist1.call_count == 1 and hist2.call_count == 1  # история ?before=
    assert not disabled.called  # выключенный канал не опрашивается
    assert cdn.call_count == 60 and stats.created == 60
    assert await _count(sessionmaker, Post) == 60
    assert await _count(sessionmaker, OutboxEvent, OutboxEvent.type == POST_CAPTURED) == 60
    assert 1.5 in ft.sleeps  # случайная задержка перед запросом
    async with sessionmaker() as s:
        ch = await service.get_channel_by_username(s, "syn_news")
        assert ch is not None and ch.last_polled_at is not None and ch.subscribers == 12_500
        assert (await service.get_channel(s, off.id)).last_polled_at is None  # type: ignore[union-attr]
        posts = await service.list_posts(s, channel="syn_news", limit=100)
        assert all(len(p.media) == 1 for p in posts)

    # канал опрошен только что — в следующий тик (через минуту) его нет в очереди
    async with _client(ft) as client:
        assert await poller.poll_due_channels(sessionmaker, settings=SETTINGS, stop=asyncio.Event(), client=client) == 0

    # повторный опрос тех же сообщений (прошло > 15 мин): дублей нет, картинки заново не качаются
    async with sessionmaker() as s, s.begin():
        await service.mark_polled(s, ch.id, datetime.now(UTC) - timedelta(minutes=16))
    async with _client(ft) as client:
        assert await poller.poll_due_channels(sessionmaker, settings=SETTINGS, stop=asyncio.Event(), client=client) == 1
    assert main.call_count == 2 and hist1.call_count == 1  # с прошлым опросом сомкнулись — история не нужна
    assert cdn.call_count == 60
    assert await _count(sessionmaker, Post) == 60
    assert await _count(sessionmaker, OutboxEvent, OutboxEvent.type == POST_CAPTURED) == 60


@respx.mock
async def test_catch_up_history_when_many_new_posts(sessionmaker, blob_store, make_page) -> None:  # type: ignore[no-untyped-def]
    ch = await _add(sessionmaker, "syn_news", priority="hot")
    async with sessionmaker() as s, s.begin():
        await service.ingest_page_html(s, "syn_news", make_page("syn_news", [1, 2, 3]), datetime.now(UTC))
    respx.get(url__regex=r"^https://t\.me/s/syn_news$").mock(
        return_value=httpx.Response(200, text=make_page("syn_news", list(range(30, 50))))
    )
    hist = respx.get("https://t.me/s/syn_news", params={"before": "30"}).mock(
        return_value=httpx.Response(200, text=make_page("syn_news", list(range(10, 30))))
    )
    hist2 = respx.get("https://t.me/s/syn_news", params={"before": "10"}).mock(
        return_value=httpx.Response(200, text=make_page("syn_news", list(range(1, 10))))
    )
    respx.get(url__regex=r"https://t\.me/syn_news/\d+").mock(return_value=httpx.Response(500))
    ft = FakeTime()
    async with _client(ft) as client:
        await poller.poll_channel(sessionmaker, client, ch)
    assert hist.called and hist2.called
    assert await _count(sessionmaker, Post) == 49


@respx.mock
async def test_poll_waits_on_429(sessionmaker, blob_store, make_page) -> None:  # type: ignore[no-untyped-def]
    await _add(sessionmaker, "syn_news")
    respx.get(url__regex=r"^https://t\.me/s/syn_news$").mock(
        side_effect=[httpx.Response(429), httpx.Response(429), httpx.Response(200, text=make_page("syn_news", [1, 2]))]
    )
    respx.get("https://t.me/s/syn_news", params={"before": "1"}).mock(return_value=httpx.Response(200, text=""))
    ft = FakeTime()
    async with _client(ft) as client:
        polled = await poller.poll_due_channels(
            sessionmaker, settings=SETTINGS, stop=asyncio.Event(), client=client, rechecks=False, gaps=False
        )
    assert polled == 1
    assert [s for s in ft.sleeps if s >= 60] == [60.0, 120.0]
    assert await _count(sessionmaker, Post) == 2


@respx.mock
async def test_persistent_429_ends_tick_without_crash(sessionmaker, blob_store) -> None:  # type: ignore[no-untyped-def]
    await _add(sessionmaker, "syn_news")
    respx.get(url__regex=r"https://t\.me/s/syn_news.*").mock(return_value=httpx.Response(429))
    ft = FakeTime()
    stats = poller.TickStats()
    async with _client(ft) as client:
        polled = await poller.poll_due_channels(
            sessionmaker, settings=SETTINGS, stop=asyncio.Event(), client=client, stats=stats
        )
    assert polled == 0 and stats.errors == 1
    assert [s for s in ft.sleeps if s >= 60] == [60.0, 120.0, 300.0, 300.0]


@respx.mock
async def test_broken_channel_does_not_stop_others(sessionmaker, blob_store, make_page) -> None:  # type: ignore[no-untyped-def]
    await _add(sessionmaker, "syn_broken")
    await _add(sessionmaker, "syn_good")
    respx.get(url__regex=r"https://t\.me/s/syn_broken.*").mock(return_value=httpx.Response(500))
    respx.get(url__regex=r"^https://t\.me/s/syn_good$").mock(
        return_value=httpx.Response(200, text=make_page("syn_good", [1]))
    )
    ft = FakeTime()
    stats = poller.TickStats()
    async with _client(ft) as client:
        polled = await poller.poll_due_channels(
            sessionmaker,
            settings=SETTINGS,
            stop=asyncio.Event(),
            client=client,
            stats=stats,
            rechecks=False,
            gaps=False,
        )
    assert polled == 2 and stats.errors == 1
    assert await _count(sessionmaker, Post) == 1
    async with sessionmaker() as s:
        broken = await service.get_channel_by_username(s, "syn_broken")
        assert broken is not None and broken.last_polled_at is not None  # не долбим каждый тик


async def test_stop_before_start_polls_nothing(sessionmaker) -> None:  # type: ignore[no-untyped-def]
    await _add(sessionmaker, "syn_news")
    stop = asyncio.Event()
    stop.set()
    ft = FakeTime()
    async with _client(ft, stop) as client:
        assert await poller.poll_due_channels(sessionmaker, settings=SETTINGS, stop=stop, client=client) == 0


@respx.mock
async def test_rechecks_and_gap_checks_in_tick(sessionmaker, blob_store, make_page, make_embed) -> None:  # type: ignore[no-untyped-def]
    pub = datetime.now(UTC) - timedelta(hours=2)
    ch = await _add(sessionmaker, "syn_news")
    async with sessionmaker() as s, s.begin():
        await service.ingest_page_html(
            s, "syn_news", make_page("syn_news", [10, 12], start=pub, step_minutes=1), pub + timedelta(minutes=5)
        )
        await service.mark_polled(s, ch.id, datetime.now(UTC))
    # пост 10 удалён (точка 1 ч наступила), пост 12 на месте, пропуск 11 — не найден
    e10 = respx.get("https://t.me/syn_news/10", params={"embed": "1"}).mock(
        return_value=httpx.Response(200, text=make_embed("syn_news", 10, status="not_found"))
    )
    e12 = respx.get("https://t.me/syn_news/12", params={"embed": "1"}).mock(
        return_value=httpx.Response(200, text=make_embed("syn_news", 12, published_at=pub + timedelta(minutes=2)))
    )
    e11 = respx.get("https://t.me/syn_news/11", params={"embed": "1"}).mock(
        return_value=httpx.Response(200, text=make_embed("syn_news", 11, status="not_found"))
    )
    ft = FakeTime()
    stats = poller.TickStats()
    async with _client(ft) as client:
        polled = await poller.poll_due_channels(
            sessionmaker, settings=SETTINGS, stop=asyncio.Event(), client=client, stats=stats
        )
    assert polled == 0  # каналов к опросу нет, но перепроверки идут
    assert e10.called and e12.called and e11.called
    assert stats.rechecks == {"deleted": 1, "ok": 1} and stats.gaps == {"deleted": 1}
    async with sessionmaker() as s:
        posts = {p.message_id: p for p in await service.list_posts(s, channel="syn_news")}
    assert posts[10].deleted_to is not None and posts[10].deleted_from is not None
    assert posts[11].is_stub and posts[11].deleted_from == posts[10].published_at
    assert posts[11].deleted_to == posts[12].published_at
    assert posts[12].deleted_to is None
    assert await _count(sessionmaker, OutboxEvent, OutboxEvent.type == POST_DELETED) == 2


async def test_worker_tick_uses_real_poller(sessionmaker, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Воркер подхватывает kuzatuv.collector.poller.poll_due_channels (контракт M0)."""
    from kuzatuv.workers.collector import CollectorWorker

    calls: list[object] = []

    async def fake(sm, *, settings, stop):  # type: ignore[no-untyped-def]
        calls.append(settings)
        return 0

    monkeypatch.setattr(poller, "poll_due_channels", fake)
    w = CollectorWorker(sessionmaker=sessionmaker)
    assert await w.tick() == 0 and len(calls) == 1

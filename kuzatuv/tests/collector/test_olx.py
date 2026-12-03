"""Поток OLX: разбор без данных продавца, отсутствие дублей, остановка при отказе сайта."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from kuzatuv.collector import olx, sources
from kuzatuv.collector.models import Channel, Post
from kuzatuv.core.events import OutboxEvent

from .conftest import PNG_1PX

CDN = "https://frankfurt.apollo.olxcdn.com:443/v1/files/abc-UZ/image;s={width}x{height}"


def offer(offer_id: int = 62000001, **kw: Any) -> dict[str, Any]:
    return {
        "id": offer_id,
        "url": f"https://www.olx.uz/d/obyavlenie/kapsula-ID{offer_id}.html",
        "title": "Ozdiruvchi kapsula",
        "description": "1 oyda -12 kg!<br />Batafsil: https://t.me/slim_uz_shop",
        "created_time": "2026-12-01T09:00:00+05:00",
        "status": "active",
        "params": [{"key": "price", "value": {"value": 150000, "currency": "UZS", "label": "150 000 сум"}}],
        "photos": [{"link": CDN}, {"link": "https://evil.example/x.jpg"}],
        "user": {"id": 777123, "name": "Aziza Karimova"},
        "contact": {"name": "Aziza Karimova", "phone": True},
        "location": {"city": {"name": "Кибрай"}, "region": {"name": "Ташкентская область"}},
        "map": {"lat": 41.38684, "lon": 69.45953},
        **kw,
    }


class FakeOlx:
    """Ответы OLX без сети; ``pages`` — очередь ответов списка объявлений."""

    def __init__(self, *pages: httpx.Response) -> None:
        self.pages = list(pages)
        self.requests: list[httpx.Request] = []
        self.slept: list[float] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host.endswith("olxcdn.com"):
            return httpx.Response(200, content=PNG_1PX, headers={"content-type": "image/png"})
        return self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)

    def client(self) -> olx.OlxClient:
        return olx.OlxClient(max_rpm=1000, sleep=self.sleep, transport=httpx.MockTransport(self))


def page(*offers: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"data": list(offers)})


@pytest.fixture(autouse=True)
def _olx_in_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sources.CATALOG, "olx", ("OLX", "Объявления", True))


def test_parse_drops_seller_data() -> None:
    post = olx.parse_offer(offer())
    assert post is not None
    stored = " ".join([post.text_raw, post.html, *post.links, *post.mentions])
    for personal in ("Aziza", "Karimova", "777123", "Кибрай", "Ташкентская", "41.38684"):
        assert personal not in stored
    assert "1 oyda -12 kg!\nBatafsil" in post.text_raw and "Цена: 150 000 сум" in post.text_raw
    assert post.links[0].startswith("https://www.olx.uz/d/obyavlenie/") and "slim_uz_shop" in post.mentions
    assert post.image_urls == [CDN.replace("{width}x{height}", "1000x1000")]  # чужой сайт картинок не берём
    assert post.has_reklama_mark  # объявление — реклама по определению, «без пометки» к нему не относится


@pytest.mark.parametrize(
    "bad", [{"status": "removed"}, {"url": "https://olx.uz.evil.example/a"}, {"title": "", "description": ""}]
)
def test_parse_skips_unusable(bad: dict[str, Any]) -> None:
    assert olx.parse_offer(offer(**bad)) is None


async def test_poll_saves_once(sessionmaker, blob_store) -> None:  # type: ignore[no-untyped-def]
    fake = FakeOlx(page(offer(62000001), offer(62000002)))
    async with fake.client() as client:
        first = await olx.poll_olx(sessionmaker, client=client, queries=["ozdiruvchi", "капсулы"])
        second = await olx.poll_olx(sessionmaker, client=client, queries=["ozdiruvchi"])
    assert (first.created, second.created) == (2, 0)
    async with sessionmaker() as s:
        channels = (await s.execute(select(Channel).order_by(Channel.username))).scalars().all()
        posts = (await s.execute(select(Post))).scalars().all()
        events = await s.scalar(
            select(func.count()).select_from(OutboxEvent).where(OutboxEvent.type == "post.captured.v1")
        )
    # отдельный выключенный канал на объявление: сборщик Telegram его не опрашивает
    assert [(c.username, c.source, c.enabled) for c in channels] == [
        ("olx-62000001", "olx", False),
        ("olx-62000002", "olx", False),
    ]
    assert len(posts) == 2 and all(len(p.media) == 1 and p.has_reklama_mark for p in posts) and events == 2


@pytest.mark.parametrize(
    "refusal",
    [httpx.Response(403), httpx.Response(200, text="<html>captcha</html>", headers={"content-type": "text/html"})],
)
async def test_refusal_stops_poll(sessionmaker, blob_store, refusal: httpx.Response) -> None:  # type: ignore[no-untyped-def]
    fake = FakeOlx(refusal)
    async with fake.client() as client:
        report = await olx.poll_olx(sessionmaker, client=client, queries=["a", "b", "c"])
    assert report.blocked and len(fake.requests) == 1  # не повторяем и не обходим


async def test_429_waits_and_retries(sessionmaker, blob_store) -> None:  # type: ignore[no-untyped-def]
    fake = FakeOlx(httpx.Response(429), page(offer()))
    async with fake.client() as client:
        report = await olx.poll_olx(sessionmaker, client=client, queries=["ozdiruvchi"])
    assert report.created == 1 and 60.0 in fake.slept


async def test_switched_off_source_makes_no_requests(sessionmaker) -> None:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s, s.begin():
        await sources.set_source(s, "olx", False, "inspector")
    fake = FakeOlx(page(offer()))
    async with fake.client() as client:
        await olx.poll_olx(sessionmaker, client=client, queries=["ozdiruvchi"])
    assert fake.requests == []


def test_seed_queries_are_valid() -> None:
    queries = olx.load_queries()
    assert 5 <= len(queries) <= 30 and all(3 <= len(q) <= 60 for q in queries)


# --------------------------------------------------------------------------- подключение к сборщику


async def test_olx_in_streams_and_not_among_channels(  # type: ignore[no-untyped-def]
    sessionmaker, blob_store, client, inspector_headers
) -> None:
    fake = FakeOlx(page(offer(62000001)))
    async with fake.client() as olx_client:
        await olx.poll_olx(sessionmaker, client=olx_client, queries=["ozdiruvchi"])
    rows = {r["code"]: r for r in (await client.get("/v1/sources", headers=inspector_headers)).json()}
    assert rows["olx"]["available"] and rows["olx"]["enabled"] and rows["olx"]["posts_last_day"] == 1
    assert rows["olx"]["last_checked_at"] and rows["telegram"]["posts_last_day"] == 0
    assert rows["telegram"]["channels"] == 0
    assert (await client.get("/v1/channels", headers=inspector_headers)).json() == []
    posts = (await client.get("/v1/posts", headers=inspector_headers)).json()
    items = posts if isinstance(posts, list) else posts["items"]
    assert items[0]["permalink"].startswith("https://www.olx.uz/d/obyavlenie/")


async def test_olx_polled_by_its_own_job() -> None:
    from kuzatuv.workers.collector import OLX_JOB_ID, CollectorWorker

    job = CollectorWorker().build_scheduler().get_job(OLX_JOB_ID)
    assert job is not None and job.trigger.interval.total_seconds() == olx.poll_interval_minutes() * 60

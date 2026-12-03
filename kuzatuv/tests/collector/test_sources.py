"""Потоки: выключатель действительно останавливает сбор, а не только меняет вид на экране."""

from __future__ import annotations

import asyncio

from kuzatuv.collector import poller, service
from kuzatuv.core.config import get_settings


async def test_switches_api(client, inspector_headers, admin_headers) -> None:  # type: ignore[no-untyped-def]
    rows = {r["code"]: r for r in (await client.get("/v1/sources", headers=inspector_headers)).json()}
    assert rows["telegram"]["enabled"] and rows["sites"]["enabled"]
    assert not rows["instagram"]["available"] and not rows["instagram"]["enabled"]

    off = {"enabled": False}
    assert (await client.patch("/v1/sources/telegram", json=off)).status_code == 401
    assert (await client.patch("/v1/sources/telegram", json=off, headers=admin_headers)).status_code == 403
    assert (await client.patch("/v1/sources/instagram", json=off, headers=inspector_headers)).status_code == 409
    assert (await client.patch("/v1/sources/nope", json=off, headers=inspector_headers)).status_code == 404
    res = await client.patch("/v1/sources/telegram", json=off, headers=inspector_headers)
    assert res.status_code == 200 and res.json()["enabled"] is False


async def test_telegram_off_stops_polling(sessionmaker, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.collector import sources

    polled: list[str] = []

    async def fake_poll(sm, tme, channel, **kw) -> None:  # type: ignore[no-untyped-def]
        polled.append(channel.username)

    monkeypatch.setattr(poller, "poll_channel", fake_poll)
    async with sessionmaker() as s, s.begin():
        await service.add_channel(s, "some_news", source="seed", priority="hot")
        await sources.set_source(s, "telegram", False, "inspector")

    async def tick() -> None:
        await poller.poll_due_channels(
            sessionmaker, settings=get_settings(), stop=asyncio.Event(), rechecks=False, gaps=False
        )

    await tick()
    assert polled == []
    async with sessionmaker() as s, s.begin():
        await sources.set_source(s, "telegram", True, "inspector")
    await tick()
    assert polled == ["some_news"]

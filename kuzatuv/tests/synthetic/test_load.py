"""``load(session)`` — загрузка синтетики через service-функции collector/graph (для ``make demo``)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest


class FakeCollector(ModuleType):
    def __init__(self) -> None:
        super().__init__("kuzatuv.collector.service")
        self.channels: dict[str, dict[str, Any]] = {}
        self.pages: list[tuple[str, str, datetime]] = []

        self.updates: list[tuple[int, dict[str, Any]]] = []

    async def add_channel(self, session, username, source, priority, title=None, subscribers=None, *, enabled=True):
        created = username not in self.channels
        self.channels.setdefault(
            username,
            {
                "id": len(self.channels) + 1,
                "source": source,
                "priority": priority,
                "title": title,
                "subscribers": subscribers,
                "enabled": enabled,
            },
        )
        ch = self.channels[username]
        return SimpleNamespace(id=ch["id"], username=username, enabled=ch["enabled"]), created

    async def update_channel(self, session, channel_id, changes):
        self.updates.append((channel_id, dict(changes)))
        for ch in self.channels.values():
            if ch["id"] == channel_id:
                ch.update(changes)
                return SimpleNamespace(id=channel_id, enabled=ch["enabled"])
        return None

    async def ingest_page_html(self, session, username, html, fetched_at):
        self.pages.append((username, html, fetched_at))
        return {"username": username, "new": html.count("data-post=")}


class FakeGraph(ModuleType):
    def __init__(self) -> None:
        super().__init__("kuzatuv.graph.service")
        self.rows: list[dict] = []

    async def import_blocked_domains(self, session, rows):
        self.rows.extend(rows)
        return {"accepted": len(rows), "rejected": []}


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> tuple[FakeCollector, FakeGraph]:
    collector, graph = FakeCollector(), FakeGraph()
    monkeypatch.setitem(__import__("sys").modules, "kuzatuv.collector.service", collector)
    monkeypatch.setitem(__import__("sys").modules, "kuzatuv.graph.service", graph)
    return collector, graph


async def test_load_uses_services(synth, generated, manifest, fakes) -> None:
    collector, graph = fakes
    session = object()
    result = await synth.load(session, generated["out"])
    assert result["channels"] == 20 and result["channels_created"] == 20 and result["pages"] == 20
    assert set(collector.channels) == {c["username"] for c in manifest["channels"]}
    assert all(c["source"] == "seed" and c["priority"] == "hot" for c in collector.channels.values())
    # синтетика не должна попадать под настоящий краулер: все каналы @syn_… отключены
    assert all(c["enabled"] is False for c in collector.channels.values())
    assert result["channels_disabled"] == 0 and collector.updates == []
    assert collector.channels["syn_kino_tv"]["subscribers"] == 48210
    assert sum(r["new"] for r in result["ingest"]) == len(manifest["posts"])
    fetched = {p[2] for p in collector.pages}
    assert len(fetched) == 1 and fetched.pop().tzinfo is not None
    assert graph.rows == manifest["blocked_domains"]
    json.dumps(result)

    again = await synth.load(session, generated["out"])
    assert again["channels_created"] == 0


async def test_load_disables_existing_enabled_synthetic_channel(synth, generated, fakes) -> None:
    """Канал syn_…, оставшийся включённым от прежней загрузки, отключается через update_channel."""
    collector, _ = fakes
    old, created = await collector.add_channel(object(), "syn_kino_tv", "seed", "hot", enabled=True)
    assert created and old.enabled is True
    result = await synth.load(object(), generated["out"])
    assert result["channels_disabled"] == 1
    assert collector.updates == [(old.id, {"enabled": False})]
    assert all(c["enabled"] is False for c in collector.channels.values())


async def test_load_without_graph(synth, generated, fakes, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(FakeGraph, "import_blocked_domains")
    result = await synth.load(object(), generated["out"])
    assert "пропущен" in result["blocked_domains"]
    assert result["pages"] == 20


def test_demo_contract(synth) -> None:
    """kuzatuv/demo.py ищет data/synthetic/make_synthetic.py с ``async def load(session)``."""
    import inspect

    assert (Path(__file__).resolve().parents[2] / "data" / "synthetic" / "make_synthetic.py").exists()
    assert inspect.iscoroutinefunction(synth.load)
    assert list(inspect.signature(synth.load).parameters)[0] == "session"


@pytest.mark.integration
async def test_load_through_real_collector(synth, manifest, db_session) -> None:
    """С настоящим collector: все посты синтетики сохраняются, повторная загрузка не плодит дублей."""
    collector = pytest.importorskip("kuzatuv.collector.service")
    if not hasattr(collector, "ingest_page_html"):
        pytest.skip("collector.service.ingest_page_html ещё не реализован")
    await synth.load(db_session)
    await db_session.commit()
    total = 0
    for ch in manifest["channels"]:
        channel = await collector.get_channel_by_username(db_session, ch["username"])
        assert channel is not None, ch["username"]
        total += len(ch["message_ids"])
    await synth.load(db_session)
    await db_session.commit()
    from sqlalchemy import text

    count = (await db_session.execute(text("SELECT count(*) FROM collector.posts"))).scalar_one()
    assert count == total == len(manifest["posts"])
    # картинки из data:-URL сохранены, пометка рекламы распознана так же, как в manifest
    with_media = (
        await db_session.execute(text("SELECT count(*) FROM collector.posts WHERE jsonb_array_length(media) > 0"))
    ).scalar_one()
    assert with_media == sum(1 for p in manifest["posts"] if p["image"])
    marked = (
        await db_session.execute(text("SELECT count(*) FROM collector.posts WHERE has_reklama_mark"))
    ).scalar_one()
    assert marked == sum(1 for p in manifest["posts"] if p["has_reklama_mark"])
    captured = (
        await db_session.execute(text("SELECT count(*) FROM core.outbox WHERE type = 'post.captured.v1'"))
    ).scalar_one()
    assert captured == len(manifest["posts"])


@pytest.mark.integration
async def test_loaded_synthetic_channels_skipped_by_crawler(synth, manifest, db_session) -> None:
    """После load() каналы syn_… не попадают в опрос, проверку пропусков и перепроверки настоящего краулера.

    ``now`` — через 2 дня после «загрузки» синтетики (fetched_at = base_time + 3 дня, это first_seen_at постов):
    для включённых каналов в это время были бы и каналы к опросу, и пропуски в номерах, и посты к перепроверке
    (контрольная точка published_at + 48 ч позже first_seen_at) — проверяется ниже на одном включённом канале.
    """
    from datetime import timedelta

    collector = pytest.importorskip("kuzatuv.collector.service")
    for name in ("update_channel", "channels_due", "find_gaps", "posts_due_for_recheck"):
        if not hasattr(collector, name):
            pytest.skip(f"collector.service.{name} ещё не реализован")
    # канал, оставшийся включённым от прежней загрузки, — load() должен его отключить
    await collector.add_channel(db_session, "syn_kino_tv", "seed", "hot", enabled=True)
    result = await synth.load(db_session)
    await db_session.commit()
    assert result["channels_disabled"] == 1

    syn = {c["username"] for c in manifest["channels"]}
    channels = await collector.list_channels(db_session, q="syn_")
    assert {c.username for c in channels} >= syn
    assert all(not c.enabled for c in channels if c.username in syn)

    now = datetime.fromisoformat(manifest["base_time"]) + timedelta(days=5)

    async def crawler_view() -> tuple[set[str], set[str], set[str]]:
        due = await collector.channels_due(db_session, now, hot_minutes=5, cold_minutes=60)
        gaps = await collector.find_gaps(db_session, limit=1000)
        rechecks = await collector.posts_due_for_recheck(db_session, now, limit=1000)
        return {c.username for c in due}, {g.username for g in gaps}, {r.username for r in rechecks}

    due, gaps, rechecks = await crawler_view()
    assert not (due & syn), due
    assert not (gaps & syn), gaps
    assert not (rechecks & syn), rechecks

    # контроль: тот же канал, будучи включённым, краулер берёт во все три очереди — проверка не пустая
    probe = next(c for c in channels if c.username == "syn_kino_tv")
    await collector.update_channel(db_session, probe.id, {"enabled": True})
    due, gaps, rechecks = await crawler_view()
    assert "syn_kino_tv" in due
    assert "syn_kino_tv" in rechecks
    assert "syn_kino_tv" in gaps  # в синтетике есть пропуски номеров (например, syn_kino_tv/3910)
    await db_session.rollback()

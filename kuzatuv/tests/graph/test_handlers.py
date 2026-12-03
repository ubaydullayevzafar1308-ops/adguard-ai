"""Обработчики graph через настоящий потребитель outbox (подписки раздела 8, идемпотентность повторной доставки)."""

from __future__ import annotations

from sqlalchemy import func, select, text

from kuzatuv.core.events import (
    AD_FLAGGED,
    CLUSTER_UPDATED,
    CREATIVE_GROUPED,
    POST_CAPTURED,
    HandlerRegistry,
    publish,
)
from kuzatuv.graph import handlers, service
from kuzatuv.graph.models import Cluster, Edge, Node


def test_register_subscriptions() -> None:
    registry = HandlerRegistry()
    handlers.register(registry)
    assert set(registry.event_types) == {POST_CAPTURED, AD_FLAGGED, CREATIVE_GROUPED}


async def _ingest_pages(session, synth, manifest, channels: list[str]) -> None:  # type: ignore[no-untyped-def]
    from pathlib import Path

    from kuzatuv.collector import service as collector

    out = Path(synth.__file__).parent / "out"
    for ch in manifest["channels"]:
        if ch["username"] not in channels:
            continue
        await collector.add_channel(session, ch["username"], "seed", "hot", enabled=False)
        html = (out / ch["page"]).read_text(encoding="utf-8")
        await collector.ingest_page_html(session, ch["username"], html, None)


async def test_post_captured_then_flagged_then_redelivery(
    db_session, sessionmaker, run_outbox, graph_registry, synth, manifest, synthetic_web, blob_store
) -> None:  # type: ignore[no-untyped-def]
    network_a = ["syn_kino_tv", "syn_futbol_live", "syn_qiziqarli"]
    await _ingest_pages(db_session, synth, manifest, [*network_a, "syn_ob_havo"])
    await db_session.commit()
    res = await run_outbox(registry=graph_registry)
    assert res.failed == 0 and res.processed > 0

    async with sessionmaker() as s:
        edges_before = (await s.execute(select(func.count()).select_from(Edge))).scalar()
        nodes_before = (await s.execute(select(func.count()).select_from(Node))).scalar()
        assert edges_before > 0
        assert (await s.execute(select(func.count()).select_from(Cluster))).scalar() == 0  # без расширения
        # повторная доставка post.captured.v1 (processed_at = NULL) — без дублей
        await s.execute(text("UPDATE core.outbox SET processed_at = NULL WHERE type = 'post.captured.v1'"))
        await s.execute(text("DELETE FROM core.inbox"))
        await s.commit()
    await run_outbox(registry=graph_registry)
    async with sessionmaker() as s:
        assert (await s.execute(select(func.count()).select_from(Edge))).scalar() == edges_before
        assert (await s.execute(select(func.count()).select_from(Node))).scalar() == nodes_before
        from kuzatuv.collector import service as collector

        posts = await collector.list_posts(s, channel="syn_kino_tv", limit=50)
        ad = next(p for p in posts if "LUCKY777" in (p.text_raw or ""))
        await publish(
            s,
            AD_FLAGGED,
            f"post/syn_kino_tv/{ad.message_id}",
            {"post_id": ad.id, "signal_id": 1, "score": 95, "rule_set_version": 1},
        )
        await s.commit()
    await run_outbox(registry=graph_registry)
    async with sessionmaker() as s:
        clusters = await service.list_clusters(s)
        assert len(clusters) == 1 and set(clusters[0].channels) == set(network_a)
        updates = (
            (await s.execute(text("SELECT data FROM core.outbox WHERE type='cluster.updated.v1'"))).scalars().all()
        )
        assert len(updates) == 1 and updates[0]["cluster_id"] == clusters[0].id
        # повторная доставка ad.flagged.v1 — тот же кластер, новых cluster.updated нет
        await s.execute(text("UPDATE core.outbox SET processed_at = NULL WHERE type = 'ad.flagged.v1'"))
        await s.execute(text("DELETE FROM core.inbox"))
        await s.commit()
    await run_outbox(registry=graph_registry)
    async with sessionmaker() as s:
        assert len(await service.list_clusters(s)) == 1
        count = (await s.execute(text(f"SELECT count(*) FROM core.outbox WHERE type='{CLUSTER_UPDATED}'"))).scalar()
        assert count == 1


async def test_creative_grouped_handler(
    db_session, sessionmaker, run_outbox, graph_registry, synth, manifest, synthetic_web, blob_store
) -> None:  # type: ignore[no-untyped-def]
    await _ingest_pages(db_session, synth, manifest, ["syn_kino_tv", "syn_futbol_live"])
    await db_session.commit()
    await run_outbox(registry=graph_registry)
    from kuzatuv.collector import service as collector

    async with sessionmaker() as s:
        ids = []
        for ch in ("syn_kino_tv", "syn_futbol_live"):
            posts = await collector.list_posts(s, channel=ch, limit=50)
            ids.append(next(p.id for p in posts if "LUCKY777" in (p.text_raw or "")))
        for pid in ids:
            await publish(s, CREATIVE_GROUPED, "group/42", {"group_id": 42, "post_id": pid, "similarity": 0.9})
        await publish(s, CREATIVE_GROUPED, "group/43", {"group_id": 43, "post_id": ids[0], "similarity": 0.5})
        await publish(s, CREATIVE_GROUPED, "group/44", {"post_id": ids[0]})  # без group_id — пропуск
        await s.commit()
    res = await run_outbox(registry=graph_registry)
    assert res.failed == 0
    async with sessionmaker() as s:
        groups = (await s.execute(text("SELECT value FROM graph.nodes WHERE type='creative_group'"))).scalars().all()
        assert groups == ["42"]
        edges = (await s.execute(select(func.count()).select_from(Edge).where(Edge.evidence == "creative"))).scalar()
        assert edges == 2
        weight = (await s.execute(select(Edge.weight).where(Edge.evidence == "creative").limit(1))).scalar()
        assert weight == 0.3

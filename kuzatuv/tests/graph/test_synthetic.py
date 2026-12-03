"""Приёмка 7.5 на синтетике (раздел 9): 3 сети + 10 шумовых каналов → ровно 3 кластера, зеркало, 0.90.

Конвейер настоящий: collector загружает страницы t.me/s синтетики (``make_synthetic.load``) и публикует
``post.captured.v1``; обработчики graph накапливают улики (лендинги — эмуляция без сети: httpx-лендинги и
песочница по контракту sandbox/README.md). smart_search эмулируется событиями ``creative.grouped.v1`` (группы по
креативу из manifest), classificator — событиями ``ad.flagged.v1`` для рекламы сетей.
"""

from __future__ import annotations

import math
import re
from typing import Any

import pytest
from sqlalchemy import select, text

from kuzatuv.core.events import AD_FLAGGED, CREATIVE_GROUPED, NETWORK_FOUND, SOURCE_DISCOVERED, OutboxEvent, publish
from kuzatuv.graph import service
from kuzatuv.graph.models import Cluster, Domain, Request

pytestmark = pytest.mark.usefixtures("blob_store")


async def _post_ids(session, manifest) -> dict[str, int]:  # type: ignore[no-untyped-def]
    from kuzatuv.collector import service as collector

    ids: dict[str, int] = {}
    for ch in manifest["channels"]:
        for post in await collector.list_posts(session, channel=ch["username"], limit=500):
            ids[f"{ch['username']}/{post.message_id}"] = post.id
    return {p["key"]: ids[f"{p['username']}/{p['message_id']}"] for p in manifest["posts"]}


async def _load_and_capture(db_session, sessionmaker, synth, run_outbox, graph_registry, manifest):  # type: ignore[no-untyped-def]
    await synth.load(db_session)
    await db_session.commit()
    result = await run_outbox(registry=graph_registry)
    assert result.failed == 0 and result.dead == 0
    async with sessionmaker() as s:
        return await _post_ids(s, manifest)


async def _creative_groups(sessionmaker, manifest, post_ids) -> None:  # type: ignore[no-untyped-def]
    """Эмуляция smart_search: креативы одной кампании (A/B/C) — одна группа, сходство ≥ 0.88."""
    groups = {"A": 1, "B": 2, "C": 3}
    async with sessionmaker() as s:
        for post in manifest["posts"]:
            image = post.get("image") or ""
            m = re.match(r"creative_([abc])_", image)
            if not m:
                continue
            gid = groups[m.group(1).upper()]
            await publish(
                s,
                CREATIVE_GROUPED,
                f"group/{gid}",
                {"group_id": gid, "post_id": post_ids[post["key"]], "similarity": 0.93, "kind": "image"},
                source="kuzatuv/smart_search",
            )
        await s.commit()


async def _flag(sessionmaker, post_ids: list[int]) -> None:  # type: ignore[no-untyped-def]
    async with sessionmaker() as s:
        for i, pid in enumerate(post_ids, start=1):
            await publish(
                s,
                AD_FLAGGED,
                f"post/x/{pid}",
                {"post_id": pid, "signal_id": i, "score": 95, "rule_set_version": 1},
                source="kuzatuv/classificator",
            )
        await s.commit()


def _expected(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["network"]: c for c in manifest["expected_clusters"]}


async def test_three_clusters_mirror_and_confidence(
    db_session, sessionmaker, synth, run_outbox, graph_registry, manifest, synthetic_web
) -> None:  # type: ignore[no-untyped-def]
    post_ids = await _load_and_capture(db_session, sessionmaker, synth, run_outbox, graph_registry, manifest)

    # post.captured.v1 — только накопление улик, кластеров ещё нет (BFS не запускался)
    async with sessionmaker() as s:
        assert (await s.execute(select(Cluster))).scalars().all() == []
        # зеркало найдено уже при накоплении улик: общий трекер Метрики с заблокированным luckyspin.example
        mirror = await s.get(Domain, "luckyspin-win.example")
        assert mirror is not None and mirror.status == "mirror" and mirror.mirror_of == "luckyspin.example"
        assert "metrika:96170431" in mirror.trackers
        blocked = await s.get(Domain, "luckyspin.example")
        # заблокированный домен при проверке отвечает → blocked_but_active
        assert blocked is not None and blocked.status == "blocked_but_active"
        assert await service.is_blocked_or_mirror(s, "luckyspin-win.example")
        # JS-редирект go.fastprofit → fastprofit.example/start/ через песочницу, скриншот в BlobStore
        fast = await s.get(Domain, "fastprofit.example")
        assert fast is not None and fast.redirect_chain[-1] == "https://fastprofit.example/start/"
        assert fast.screenshot_sha256 and re.fullmatch(r"[0-9a-f]{64}", fast.screenshot_sha256)
    assert any("go.fastprofit.example" in u for u in synthetic_web.sandbox_calls)

    await _creative_groups(sessionmaker, manifest, post_ids)
    flagged = [post_ids[c] for c in ("A-w1-syn_kino_tv", "B-w1-syn_biznes_xabar", "C-w1-syn_salomatlik")]
    await _flag(sessionmaker, flagged)
    result = await run_outbox(registry=graph_registry)
    assert result.failed == 0 and result.dead == 0

    async with sessionmaker() as s:
        clusters = await service.list_clusters(s)
        assert len(clusters) == 3  # ровно 3: шум не склеивается
        expected = _expected(manifest)
        by_network: dict[str, Any] = {}
        for summary in clusters:
            for net, exp in expected.items():
                if set(summary.channels) == set(exp["channels"]):
                    by_network[net] = summary
        assert set(by_network) == {"A", "B", "C"}
        noise = set(manifest["noise_channels"])
        assert not any(noise & set(c.channels) for c in clusters)

        for net, summary in by_network.items():
            detail = await service.get_cluster(s, summary.id)
            assert detail is not None
            # каждая пара каналов сети: Метрика + промокод + бот (+ общий домен/телефон) ≥ 0.90
            assert detail.confidence >= expected[net]["min_pair_confidence"] - 1e-9
            assert all(p.confidence >= 0.9 - 1e-9 for p in detail.pairs)
            assert math.isclose(sum(detail.hypotheses.values()), 1.0, abs_tol=1e-6)
            assert detail.top_hypothesis == expected[net]["expected_role"]
            assert detail.has_red
            values = {n.value for n in detail.nodes}
            assert set(expected[net]["trackers"]) <= values
            assert expected[net]["promo"] in values and expected[net]["bot"] in values
            publishers = {n.value for n in detail.nodes if "publisher" in n.roles}
            assert publishers == set(expected[net]["channels"])
            assert any("creative_origin" in n.roles for n in detail.nodes if n.type == "channel")
            destinations = [n for n in detail.nodes if "destination" in n.roles]
            assert destinations and detail.origin_node is not None
            assert "destination" in detail.origin_node.roles
            # черновики запросов для destination без владельца
            assert detail.requests and {r.addressee for r in detail.requests} >= {"telegram", "registrar", "hosting"}
            # телефоны — только маска/хеш
            dumped = detail.model_dump_json()
            assert not re.search(r"998\d{9}", dumped) and "000-00" not in dumped
            assert any(sh["type"] == "phone_hash" and "***" in str(sh["value"]) for sh in detail.shared_evidence)

        a = await service.get_cluster(s, by_network["A"].id)
        assert {"luckyspin-win.example", "luckyspin.example"} <= {d.domain for d in a.domains}
        c = await service.get_cluster(s, by_network["C"].id)
        intermediaries = {n.value for n in c.nodes if "intermediary" in n.roles}
        assert "adhub.example" in intermediaries
        assert len(c.features["brands"]) == 4

        # network.found.v1 — для каждого кластера с красным постом
        found = (await s.execute(select(OutboxEvent).where(OutboxEvent.type == NETWORK_FOUND))).scalars().all()
        assert {e.data["cluster_id"] for e in found} == {c.id for c in clusters}
        # канал из упоминания, которого нет в collector → source.discovered.v1 → collector добавил (выключенным)
        disc = (await s.execute(select(OutboxEvent).where(OutboxEvent.type == SOURCE_DISCOVERED))).scalars().all()
        assert {e.data["username"] for e in disc} == set(manifest["discoverable_channels"])
        from kuzatuv.collector import service as collector

        assert await collector.get_channel_by_username(s, "syn_profit_signals") is not None

        # телефонов в открытом виде нет ни в одной таблице graph и в событиях graph
        for table in ("nodes", "edges", "clusters", "requests", "domains", "link_resolutions"):
            dump = (
                await s.execute(text(f"SELECT coalesce(string_agg(t::text, ' '), '') FROM graph.{table} t"))
            ).scalar()
            assert not re.search(r"998\d{9}|\+998 90 000", dump), table
        phone_values = (await s.execute(text("SELECT value FROM graph.nodes WHERE type='phone_hash'"))).scalars().all()
        assert phone_values and all(re.fullmatch(r"[0-9a-f]{64}", v) for v in phone_values)
        events = (await s.execute(text("SELECT data::text FROM core.outbox WHERE source='kuzatuv/graph'"))).scalars()
        assert not any(re.search(r"998\d{9}", e) for e in events)

    # повторная обработка (ad.flagged ещё раз) не создаёт кластеров, запросов и cluster.updated
    async with sessionmaker() as s:
        before_requests = len((await s.execute(select(Request))).scalars().all())
        before_updates = (
            await s.execute(text("SELECT count(*) FROM core.outbox WHERE type='cluster.updated.v1'"))
        ).scalar()
    await _flag(sessionmaker, flagged)
    await run_outbox(registry=graph_registry)
    async with sessionmaker() as s:
        assert len(await service.list_clusters(s)) == 3
        assert len((await s.execute(select(Request))).scalars().all()) == before_requests
        after_updates = (
            await s.execute(text("SELECT count(*) FROM core.outbox WHERE type='cluster.updated.v1'"))
        ).scalar()
        assert after_updates == before_updates


async def test_rebuild_all_gives_three_clusters_without_dns(
    db_session, sessionmaker, synth, run_outbox, graph_registry, manifest, synthetic_web_no_dns
) -> None:  # type: ignore[no-untyped-def]
    """Как в worker-pipeline (зона .example не резолвится): все лендинги через песочницу; пересчёт → 3 кластера."""
    await _load_and_capture(db_session, sessionmaker, synth, run_outbox, graph_registry, manifest)
    assert synthetic_web_no_dns.sandbox_calls
    async with sessionmaker() as s:
        ids = await service.rebuild_clusters(s)
        await s.commit()
    assert len(ids) == 3
    async with sessionmaker() as s:
        clusters = await service.list_clusters(s)
        expected = {frozenset(c["channels"]) for c in manifest["expected_clusters"]}
        assert {frozenset(c.channels) for c in clusters} == expected
        mirror = await s.get(Domain, "luckyspin-win.example")
        assert mirror is not None and mirror.status == "mirror"
        # без smart_search: сеть C всё равно intermediary (одинаковый файл креатива в волне, разные бренды)
        top = {frozenset(c.channels): c.top_hypothesis for c in clusters}
        for exp in manifest["expected_clusters"]:
            assert top[frozenset(exp["channels"])] == exp["expected_role"]
        # повторный пересчёт стабилен: те же id
        again = await service.rebuild_clusters(s)
        assert sorted(again) == sorted(ids)

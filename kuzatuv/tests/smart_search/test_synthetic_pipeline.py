"""Сквозной прогон на синтетике (раздел 9): страницы t.me/s → collector → outbox → smart_search → группы.

Collector настоящий (``ingest_page_html`` без сети, картинки встроены в HTML), inference подменён: признаки
картинок выдаются по имени файла из ``manifest.json`` (варианты одного креатива — близкие PDQ/CLIP).
Реальные модели — ``test_ml_acceptance.py`` (маркер ml).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from kuzatuv.core.events import SOURCE_DISCOVERED, HandlerRegistry, OutboxEvent

ROOT = Path(__file__).resolve().parents[2]
SYN = ROOT / "data" / "synthetic" / "out"
MANIFEST = SYN / "manifest.json"

pytestmark = pytest.mark.skipif(not MANIFEST.exists(), reason="нет data/synthetic/out (make_synthetic.py)")


def _registry() -> HandlerRegistry:
    from kuzatuv.collector import handlers as collector_handlers
    from kuzatuv.smart_search import handlers

    reg = HandlerRegistry()
    handlers.register(reg)
    collector_handlers.register(reg)
    return reg


def _register_manifest_images(fake, helpers, manifest: dict) -> None:  # type: ignore[no-untyped-def]
    h = helpers
    seeds: dict[str, int] = {}
    for i, (name, meta) in enumerate(sorted(manifest["images"].items())):
        creative = meta.get("creative") or name
        group = creative if meta.get("variant") else name
        seed = seeds.setdefault(group, 1000 + len(seeds))
        base_bits, base_vec = h.random_bits(seed), h.random_vector(seed)
        if meta.get("variant") in (None, "original"):
            bits, vec = base_bits, base_vec
        else:
            bits, vec = h.flip_bits(base_bits, 16, i), h.blend(base_vec, h.random_vector(5000 + i), 0.1)
        fake.images[meta["sha256"]] = h.FakeImage(bits, vec, ocr=meta.get("ocr_text", ""))


async def test_synthetic_campaigns_grouped(sessionmaker, run_outbox, fake_inference, blob_store, helpers) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.collector import service as collector
    from kuzatuv.smart_search import service

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    _register_manifest_images(fake_inference, helpers, manifest)
    fetched = datetime.fromisoformat(manifest["base_time"]).astimezone(UTC)
    async with sessionmaker() as s, s.begin():
        for ch in manifest["channels"]:
            html = (SYN / ch["page"]).read_text(encoding="utf-8")
            await collector.ingest_page_html(s, ch["username"], html, fetched)
    result = await run_outbox(registry=_registry())
    assert result.failed == 0 and result.dead == 0

    async with sessionmaker() as s:
        groups = await service.list_creative_groups(s)
        posts = {p.id: p for p in await collector.get_posts(s, [pid for g in groups for pid in g.post_ids])}
        by_network: dict[str, set[str]] = {}
        for g in groups:
            networks = {
                next((x["network"] for x in manifest["channels"] if x["username"] == posts[p].username), None)
                for p in g.post_ids
            }
            assert len(networks) == 1, f"группа {g.id} смешивает сети: {networks}"
            net = networks.pop()
            assert net is not None, "шумовой канал попал в группу креативов"
            by_network.setdefault(net, set()).update(posts[p].username for p in g.post_ids)
        # каждая из трёх сетей — кампания в нескольких каналах
        expected = {n["code"]: set(n["channels"]) for n in manifest["networks"]}
        assert set(by_network) == set(expected)
        for code, channels in by_network.items():
            assert len(channels) >= 2 and channels <= expected[code]

        # упомянутый сетью B канал, которого нет в collector → source.discovered.v1 → collector добавил его
        discovered = (await s.execute(select(OutboxEvent).where(OutboxEvent.type == SOURCE_DISCOVERED))).scalars().all()
        names = {e.data["username"] for e in discovered}
        assert set(manifest["discoverable_channels"]) <= names
        assert all(e.data["reason"] == "creative" for e in discovered)
        for name in manifest["discoverable_channels"]:
            ch = await collector.get_channel_by_username(s, name)
            assert ch is not None and ch.source == "discovered" and not ch.enabled  # syn_… не опрашивается

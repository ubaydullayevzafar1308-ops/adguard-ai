"""Приёмка 7.5 / раздел 13 M4 на настоящем конвейере: синтетика → 3 кластера БЕЗ ручной публикации ``ad.flagged.v1``.

Конвейер: ``make_synthetic.load`` (collector публикует ``post.captured.v1``) → обработчики collector + classificator +
graph из outbox. Затравку ``ad.flagged.v1`` публикует сам classificator (реклама каждой сети — red по сидам 7.4).
Без сети: OCR выключен (тяжёлая модель; признаки сетей берутся из текста), лендинги ``*.example`` и песочница
эмулируются respx по контракту ``sandbox/README.md``. smart_search (ML) в реестр не входит — для числа кластеров
он не нужен.
"""

from __future__ import annotations

import base64
import json
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
import respx
from sqlalchemy import select

from kuzatuv.core.events import AD_FLAGGED, OutboxEvent

pytestmark = pytest.mark.usefixtures("blob_store")

SANDBOX_URL = "http://sandbox.test:8100"  # tests/conftest.py задаёт SANDBOX_URL


def _png(seed: str) -> bytes:
    color = zlib.crc32(seed.encode()) & 0xFFFFFF

    def chunk(tag: bytes, data: bytes) -> bytes:
        return len(data).to_bytes(4, "big") + tag + data + (zlib.crc32(tag + data) & 0xFFFFFFFF).to_bytes(4, "big")

    ihdr = (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + bytes([8, 2, 0, 0, 0])
    raw = b"\x00" + color.to_bytes(3, "big")
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class _Web:
    """Лендинги синтетики (httpx) и песочница (``POST /render``) — без сети."""

    def __init__(self, manifest: dict[str, Any], landings_dir: Path) -> None:
        self.dir = landings_dir
        self.landings = {self._key(lp["url"]): lp for lp in manifest["landings"]}

    @staticmethod
    def _key(url: str) -> str:
        parts = urlsplit(url)
        path = parts.path or "/"
        return f"{parts.hostname}{path if path.endswith('/') else path + '/'}"

    def _html(self, url: str) -> str | None:
        lp = self.landings.get(self._key(url))
        return (self.dir / lp["file"]).read_text(encoding="utf-8") if lp else None

    def get(self, request: httpx.Request) -> httpx.Response:
        body = self._html(str(request.url))
        if body is None:
            return httpx.Response(404, text="Not found")
        return httpx.Response(200, text=body, headers={"content-type": "text/html; charset=utf-8"})

    def render(self, request: httpx.Request) -> httpx.Response:
        url = json.loads(request.content)["url"]
        chain, current = [url], url
        for _ in range(5):
            lp = self.landings.get(self._key(current))
            if lp is None:
                return httpx.Response(502, json={"detail": "Страницу не удалось открыть"})
            nxt = lp.get("js_redirect_to") or lp.get("meta_refresh_to")
            if not nxt:
                break
            current = nxt
            chain.append(current)
        return httpx.Response(
            200,
            json={
                "url": url,
                "final_url": current,
                "status": 200,
                "title": "",
                "html": self._html(current) or "",
                "html_truncated": False,
                "screenshot_png_b64": base64.b64encode(_png(current)).decode(),
                "redirect_chain": chain,
                "blocked": [],
                "downloads_blocked": [],
                "elapsed_ms": 10,
            },
        )


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch, manifest: dict[str, Any], generated: dict[str, Path]) -> Iterator[None]:
    from kuzatuv.classificator import service as classificator_service
    from kuzatuv.graph import resolver
    from kuzatuv.graph import service as graph_service

    async def no_ocr_images(session: Any, media: Any) -> list[Any]:
        return []

    async def no_ocr_text(media: Any) -> str:
        return ""

    async def not_private(host: str) -> bool:
        return False

    monkeypatch.setattr(classificator_service, "ocr_images", no_ocr_images)
    monkeypatch.setattr(graph_service, "_ocr_text", no_ocr_text)
    monkeypatch.setattr(resolver, "resolves_to_private", not_private)
    classificator_service.clear_rule_set_cache()
    web = _Web(manifest, generated["landings"])
    with respx.mock(assert_all_called=False) as router:
        router.post(f"{SANDBOX_URL}/render").mock(side_effect=web.render)
        router.get(url__regex=r"^https?://[^/]+\.example(/.*)?$").mock(side_effect=web.get)
        yield
    classificator_service.clear_rule_set_cache()


@pytest.fixture
def registry():  # type: ignore[no-untyped-def]
    from kuzatuv.classificator import handlers as classificator_handlers
    from kuzatuv.collector import handlers as collector_handlers
    from kuzatuv.core.events import HandlerRegistry
    from kuzatuv.graph import handlers as graph_handlers

    reg = HandlerRegistry()
    collector_handlers.register(reg)
    classificator_handlers.register(reg)
    graph_handlers.register(reg)
    return reg


async def test_pipeline_builds_three_clusters_from_classificator_flags(
    db_session, sessionmaker, synth, run_outbox, registry, manifest, generated, offline
) -> None:  # type: ignore[no-untyped-def]
    from kuzatuv.classificator import service as classificator
    from kuzatuv.collector import service as collector
    from kuzatuv.graph import service as graph
    from kuzatuv.knowledge.seed import seed as seed_knowledge

    await seed_knowledge(db_session)  # активный набор правил версии 1 (раздел 7.4)
    await synth.load(db_session, out_dir=generated["out"])
    await db_session.commit()

    for _ in range(5):  # cluster.updated.v1 → пересчёт сигналов → может снова прийти ad.flagged.v1
        result = await run_outbox(registry=registry)
        assert result.failed == 0 and result.dead == 0
        if result.processed == 0:
            break

    async with sessionmaker() as s:
        ids: dict[str, int] = {}
        for ch in manifest["channels"]:
            for post in await collector.list_posts(s, channel=ch["username"], limit=500):
                ids[f"{ch['username']}/{post.message_id}"] = post.id
        post_ids = {p["key"]: ids[f"{p['username']}/{p['message_id']}"] for p in manifest["posts"]}

        # затравка ad.flagged.v1 опубликована classificator'ом по каждой сети
        flagged = {
            int(e.data["post_id"])
            for e in (await s.execute(select(OutboxEvent).where(OutboxEvent.type == AD_FLAGGED))).scalars()
        }
        for net in manifest["networks"]:
            keys = net["ad_post_keys"]
            assert {post_ids[k] for k in keys} <= flagged, net["code"]
            for key in keys:
                signal = await classificator.get_latest_signal(s, post_ids[key])
                assert signal is not None and signal.status == "red", (key, signal and signal.score)
                assert signal.score >= net_min(manifest, net["code"])

        clusters = await graph.list_clusters(s)
        assert len(clusters) == manifest["expected_cluster_count"] == 3, [c.channels for c in clusters]
        expected = {c["network"]: set(c["channels"]) for c in manifest["expected_clusters"]}
        got = sorted(sorted(c.channels) for c in clusters)
        assert got == sorted(sorted(v) for v in expected.values())
        noise = set(manifest["noise_channels"])
        assert not any(noise & set(c.channels) for c in clusters)


def net_min(manifest: dict[str, Any], code: str) -> int:
    return next(c["seed_standalone_score"] for c in manifest["expected_clusters"] if c["network"] == code)

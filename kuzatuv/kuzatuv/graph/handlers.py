"""Реакции graph на события (раздел 8 ТЗ).

* ``post.captured.v1`` — накопление улик поста (узлы, рёбра, домены, редиректы, трекеры лендинга)
  **без** расширения;
* ``ad.flagged.v1`` — затравка: улики поста + BFS-расширение, склейка, роли, гипотезы, зеркала, черновики
  запросов, события;
* ``creative.grouped.v1`` — ребро ``creative_group`` (креатив ≥ 88) или ``text_print`` (MinHash ≥ 0.8);
  пересчёт кластера поста.

Обработчики идемпотентны: рёбра уникальны по ``(src, dst, evidence, post_id)``, кластер сопоставляется с
существующим по пересечению каналов, ``cluster.updated.v1`` публикуется только при изменении кластера.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from kuzatuv.core.events import AD_FLAGGED, CREATIVE_GROUPED, POST_CAPTURED, CloudEvent, HandlerRegistry

from . import service

log = logging.getLogger(__name__)


def register(registry: HandlerRegistry) -> None:
    registry.register(POST_CAPTURED, on_post_captured)
    registry.register(AD_FLAGGED, on_ad_flagged)
    registry.register(CREATIVE_GROUPED, on_creative_grouped)


def _post_id(event: CloudEvent) -> int | None:
    value = event.data.get("post_id")
    if isinstance(value, bool) or not isinstance(value, int):
        log.warning("%s без post_id (событие %s) — пропуск", event.type, event.id)
        return None
    return value


async def on_post_captured(session: AsyncSession, event: CloudEvent) -> None:
    """Каждый новый пост — накопление улик (7.5 п. 1: «для накопления улик, без расширения»)."""
    post_id = _post_id(event)
    if post_id is None:
        return
    await service.ingest_post(session, post_id)


async def on_ad_flagged(session: AsyncSession, event: CloudEvent) -> None:
    """Красный пост — затравка расширения сети (7.5 п. 1, 3–11)."""
    post_id = _post_id(event)
    if post_id is None:
        return
    await service.ingest_post(session, post_id)
    if not await service.starts_network(session, post_id):
        return
    cluster_id = await service.expand_and_cluster(session, post_id, red_post_ids={post_id})
    log.info("ad.flagged.v1 пост %s → кластер %s", post_id, cluster_id)


async def on_creative_grouped(session: AsyncSession, event: CloudEvent) -> None:
    """Группа креативов от smart_search → ребро ``creative_group``/``text_print``; кластер поста пересчитывается."""
    post_id = _post_id(event)
    group_id = event.data.get("group_id")
    if post_id is None or group_id is None:
        return
    similarity = event.data.get("similarity")
    kind = event.data.get("kind")
    added = await service.add_creative_edge(
        session, post_id, group_id, similarity if isinstance(similarity, int | float) else None, kind
    )
    if added and await service.cluster_ids_for_post(session, post_id):
        await service.expand_and_cluster(session, post_id)

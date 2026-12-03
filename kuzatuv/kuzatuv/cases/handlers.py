"""Обработчики событий модуля cases (раздел 7.6 / 8 ТЗ).

| Событие | Реакция |
|---|---|
| ``ad.flagged.v1`` | создать/обновить дело (красный сигнал), ``priority = score × ln(views + 1)`` |
| ``network.found.v1``, ``cluster.updated.v1`` | ``cluster_id`` делам постов ``post_ids`` |
| ``post.deleted.v1`` | отметка ``post_deleted_at`` в деле |

Жёлтые сигналы: события нет — classificator сам вызывает ``cases.service.upsert_from_signal`` при появлении
или изменении жёлтого сигнала (см. ``kuzatuv/classificator/service.py::recompute``); дозаполнение для
сигналов, посчитанных до появления cases, — ``seed.py`` (``backfill_from_signals``).
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from kuzatuv.core.events import AD_FLAGGED, CLUSTER_UPDATED, NETWORK_FOUND, POST_DELETED, CloudEvent, HandlerRegistry

from . import service

log = logging.getLogger(__name__)


def register(registry: HandlerRegistry) -> None:
    registry.register(AD_FLAGGED, on_ad_flagged)
    registry.register(NETWORK_FOUND, on_cluster)
    registry.register(CLUSTER_UPDATED, on_cluster)
    registry.register(POST_DELETED, on_post_deleted)


async def on_ad_flagged(session: AsyncSession, event: CloudEvent) -> None:
    data = event.data
    post_id = data.get("post_id")
    if post_id is None:
        log.warning("ad.flagged.v1 без post_id: %s", event.id)
        return
    await service.upsert_from_flag(session, int(post_id), data.get("signal_id"), data.get("score"))


async def on_cluster(session: AsyncSession, event: CloudEvent) -> None:
    cluster_id = event.data.get("cluster_id")
    if cluster_id is None:
        return
    await service.set_cluster(session, int(cluster_id), event.data.get("post_ids") or [])


async def on_post_deleted(session: AsyncSession, event: CloudEvent) -> None:
    post_id = event.data.get("post_id")
    if post_id is not None:
        await service.mark_post_deleted(session, int(post_id), event.time)

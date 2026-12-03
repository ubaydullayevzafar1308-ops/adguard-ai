"""Реакции classificator на события (раздел 8 ТЗ). Идемпотентность — core.inbox + отсутствие дублей сигналов
(``service.recompute`` не создаёт новую строку, если результат не изменился).

| Событие | Что делаем |
|---|---|
| ``post.captured.v1``, ``post.edited.v1``, ``post.deleted.v1`` | пересчёт сигнала поста |
| ``creative.grouped.v1`` | пересчёт поста (``similar_to_confirmed``) |
| ``cluster.updated.v1`` | пересчёт постов кластера (``shared_promo_or_bot``, ``blocked_domain``) |
| ``domain.status_changed.v1`` | пересчёт постов, где проверялся этот домен (``blocked_domain``) |
| ``rules.published.v1`` | сброс кэша набора правил; пересчёт постов по новой версии (старые сигналы не меняются) |
| ``case.confirmed.v1``, ``case.dismissed.v1`` | пересчёт похожих постов (``similar_to_confirmed``) |
"""

from __future__ import annotations

import logging
import os

from sqlalchemy.ext.asyncio import AsyncSession

from kuzatuv.core.events import (
    CASE_CONFIRMED,
    CASE_DISMISSED,
    CLUSTER_UPDATED,
    CREATIVE_GROUPED,
    DOMAIN_STATUS_CHANGED,
    POST_CAPTURED,
    POST_DELETED,
    POST_EDITED,
    RULES_PUBLISHED,
    CloudEvent,
    HandlerRegistry,
)

from . import service

log = logging.getLogger(__name__)

#: что пересчитывать при публикации нового набора правил: ``all`` (по умолчанию) — все посты, чей последний
#: сигнал посчитан по старой версии; ``queue`` — только жёлтые и красные; ``none`` — только новые посты.
RESCORE_ENV = "CLASSIFICATOR_RESCORE_ON_PUBLISH"
RESCORE_LIMIT_ENV = "CLASSIFICATOR_RESCORE_LIMIT"
#: сколько похожих постов пересчитывать после решения по делу
SIMILAR_LIMIT = 200


def register(registry: HandlerRegistry) -> None:
    registry.register(POST_CAPTURED, on_post_captured)
    registry.register(POST_EDITED, on_post_edited)
    registry.register(POST_DELETED, on_post_deleted)
    registry.register(CREATIVE_GROUPED, on_creative_grouped)
    registry.register(CLUSTER_UPDATED, on_cluster_updated)
    registry.register(DOMAIN_STATUS_CHANGED, on_domain_status_changed)
    registry.register(RULES_PUBLISHED, on_rules_published)
    registry.register(CASE_CONFIRMED, on_case_decided)
    registry.register(CASE_DISMISSED, on_case_decided)


def _post_id(event: CloudEvent) -> int | None:
    value = event.data.get("post_id")
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        log.warning("Событие %s без корректного post_id", event.type)
        return None


async def on_post_captured(session: AsyncSession, event: CloudEvent) -> None:
    if (pid := _post_id(event)) is not None:
        await service.recompute(session, pid, reason=event.type)


async def on_post_edited(session: AsyncSession, event: CloudEvent) -> None:
    if (pid := _post_id(event)) is not None:
        await service.recompute(session, pid, reason=event.type)


async def on_post_deleted(session: AsyncSession, event: CloudEvent) -> None:
    # сигнал остаётся доказательством; новый сигнал фиксирует context.post_deleted=true (балл тот же)
    if (pid := _post_id(event)) is not None:
        await service.recompute(session, pid, reason=event.type)


async def on_creative_grouped(session: AsyncSession, event: CloudEvent) -> None:
    if (pid := _post_id(event)) is not None:
        await service.recompute(session, pid, reason=event.type)


async def on_cluster_updated(session: AsyncSession, event: CloudEvent) -> None:
    post_ids = event.data.get("post_ids") or []
    await service.recompute_many(session, post_ids, reason=event.type)


async def on_domain_status_changed(session: AsyncSession, event: CloudEvent) -> None:
    domain = event.data.get("domain")
    if not domain:
        return
    post_ids = await service.posts_with_domain(session, str(domain))
    await service.recompute_many(session, post_ids, reason=event.type)


async def on_rules_published(session: AsyncSession, event: CloudEvent) -> None:
    service.clear_rule_set_cache()
    try:
        version = int(event.data["version"])
    except (KeyError, TypeError, ValueError):
        log.warning("rules.published.v1 без версии")
        return
    mode = os.environ.get(RESCORE_ENV, "all").strip().lower()
    limit = int(os.environ.get(RESCORE_LIMIT_ENV, "5000") or 5000)
    if mode == "none":
        return
    post_ids = await service.posts_scored_before(session, version, limit=limit)
    if mode == "queue":
        queue = set(await service.posts_by_status(session, ("yellow", "red"), limit=limit))
        post_ids = [p for p in post_ids if p in queue]
    log.info("Набор правил v%s: пересчёт %d постов", version, len(post_ids))
    await service.recompute_many(session, post_ids, reason=event.type)


async def on_case_decided(session: AsyncSession, event: CloudEvent) -> None:
    pid = _post_id(event)
    if pid is None:
        return
    similar = service.neighbor("smart_search", "similar_posts")
    if similar is None:
        return
    rows = await service._call(similar, session, pid, SIMILAR_LIMIT)
    ids = []
    for row in rows or []:
        other = service._get(row, "post_id")
        if other is not None and int(other) != pid:
            ids.append(int(other))
    await service.recompute_many(session, ids, reason=event.type)

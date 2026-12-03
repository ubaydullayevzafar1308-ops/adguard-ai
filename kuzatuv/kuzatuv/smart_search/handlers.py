"""Реакции smart_search на события (разделы 7.2 и 8 ТЗ).

* ``post.captured.v1`` → индексация поста (PDQ, CLIP, OCR, MinHash), совпадения, группа креативов,
  ``creative.grouped.v1`` и ``source.discovered.v1``;
* ``case.confirmed.v1`` / ``case.dismissed.v1`` → какие посты подтверждены (креативы подтверждённых дел для
  ``service.max_similarity_to_confirmed``).

Обработчики не коммитят; повторная доставка не создаёт дублей (inbox + upsert по естественным ключам).
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from kuzatuv.core.events import CASE_CONFIRMED, CASE_DISMISSED, POST_CAPTURED, CloudEvent, HandlerRegistry

from . import service

log = logging.getLogger(__name__)


def register(registry: HandlerRegistry) -> None:
    registry.register(POST_CAPTURED, on_post_captured)
    registry.register(CASE_CONFIRMED, on_case_confirmed)
    registry.register(CASE_DISMISSED, on_case_dismissed)


def _int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


async def on_post_captured(session: AsyncSession, event: CloudEvent) -> None:
    post_id = _int(event.data.get("post_id"))
    if post_id is None:
        log.warning("post.captured.v1 без post_id (событие %s) — пропуск", event.id)
        return
    report = await service.index_post(session, post_id)
    if report.found:
        log.info(
            "smart_search: пост %s — картинок %d (новых %d, известных %d, ошибок %d), совпадений %d, группа %s",
            post_id,
            report.images_total,
            report.images_indexed,
            report.images_reused,
            report.images_failed,
            len(report.matches),
            report.group_id,
        )


async def _on_case(session: AsyncSession, event: CloudEvent, status: str) -> None:
    case_id = _int(event.data.get("case_id"))
    post_id = _int(event.data.get("post_id"))
    if case_id is None or post_id is None:
        log.warning("%s без case_id/post_id (событие %s) — пропуск", event.type, event.id)
        return
    await service.record_case_decision(
        session,
        case_id,
        post_id,
        status,
        signal_id=_int(event.data.get("signal_id")),
        decided_at=event.time,
    )


async def on_case_confirmed(session: AsyncSession, event: CloudEvent) -> None:
    await _on_case(session, event, "confirmed")


async def on_case_dismissed(session: AsyncSession, event: CloudEvent) -> None:
    await _on_case(session, event, "dismissed")

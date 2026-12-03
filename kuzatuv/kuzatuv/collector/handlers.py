"""Реакции collector на события (раздел 8 ТЗ): ``source.discovered.v1`` → новый канал к опросу."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from kuzatuv.core.events import SOURCE_DISCOVERED, CloudEvent, HandlerRegistry

from . import service

log = logging.getLogger(__name__)

# Префикс ``syn_`` зарезервирован синтетическим набором (раздел 9 ТЗ): таких каналов нет в настоящем Telegram,
# поэтому найденный ``syn_…`` добавляется отключённым — краулер не идёт на t.me/s/syn_… (только публичные данные,
# синтетика не смешивается с реальным t.me). Включить можно вручную через ``PATCH /v1/channels``.
SYNTHETIC_PREFIX = "syn_"


def is_synthetic_username(username: str) -> bool:
    """Канал из синтетического набора (``syn_…``) — не опрашивается настоящим краулером."""
    return username.lower().startswith(SYNTHETIC_PREFIX)


def register(registry: HandlerRegistry) -> None:
    registry.register(SOURCE_DISCOVERED, on_source_discovered)


async def on_source_discovered(session: AsyncSession, event: CloudEvent) -> None:
    """Добавить найденный канал с ``source='discovered'``, ``priority='hot'``.

    Идемпотентно: существующий канал не дублируется и не меняется. Некорректный username (не канал t.me)
    пропускается с записью в лог — повторять такое событие бессмысленно. Синтетический ``syn_…`` добавляется
    с ``enabled=False`` и в ``channels_due`` не попадает.
    """
    raw = event.data.get("username")
    if not isinstance(raw, str) or not raw.strip():
        log.warning("source.discovered.v1 без username (событие %s) — пропуск", event.id)
        return
    try:
        name = service.normalize_username(raw)
    except ValueError as exc:
        log.warning("source.discovered.v1: %s — пропуск", exc)
        return
    synthetic = is_synthetic_username(name)
    channel, created = await service.add_channel(
        session, name, source="discovered", priority="hot", enabled=not synthetic
    )
    if created and synthetic:
        log.info(
            "Найден синтетический канал %s (причина: %s) — добавлен отключённым, на t.me не опрашивается",
            channel.username,
            event.data.get("reason"),
        )
    elif created:
        log.info(
            "Найден новый канал %s (причина: %s) — добавлен к опросу (hot)",
            channel.username,
            event.data.get("reason"),
        )

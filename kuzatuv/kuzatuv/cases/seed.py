"""Сиды cases: дозаполнить дела для жёлтых/красных сигналов, посчитанных до появления модуля (идемпотентно)."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from .service import backfill_from_signals


async def seed(session: AsyncSession) -> dict[str, int]:
    return {"cases_created": await backfill_from_signals(session)}

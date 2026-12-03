"""Сид каналов (``python -m kuzatuv.seed collector``): ``data/seeds/collector/channels.csv`` → ``source='seed'``."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from . import service

log = logging.getLogger(__name__)


async def seed(session: AsyncSession) -> str:
    report = await service.seed_channels(session)
    for problem in report.rejected:
        log.warning("Сид каналов: %s", problem)
    return f"каналов в файле {report.total}, добавлено {report.created}, уже были {report.skipped}"

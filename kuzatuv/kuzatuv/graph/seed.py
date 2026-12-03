"""Сиды graph (``python -m kuzatuv.seed graph`` / ``make seed``): заблокированные домены.

Файл ``data/seeds/graph/blocked_domains.csv`` (колонки ``domain,reason,blocked_at,source``) → ``graph.domains``
со ``status='blocked'`` (через ``service.import_blocked_domains``: событие ``domain.status_changed.v1`` и поиск
зеркал). Идемпотентно: уже заблокированные домены не меняются.

TODO(вопрос) 12-1: есть ли у Комитета список заблокированных сайтов? Пока в файле только синтетический домен
зоны ``.example`` (раздел 9) — замените/дополните списком Комитета (или импортируйте через
``POST /v1/import/blocklist`` integrator).
"""

from __future__ import annotations

import csv
import os
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from . import service
from .schemas import ImportReport

SEEDS_DIR = Path(os.environ.get("KUZATUV_GRAPH_SEEDS", Path(__file__).resolve().parents[2] / "data/seeds/graph"))
BLOCKED_FILE = "blocked_domains.csv"


def read_blocked_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return [dict(row) for row in csv.DictReader(fh)]


async def seed(session: AsyncSession) -> ImportReport:
    path = SEEDS_DIR / BLOCKED_FILE
    if not path.exists():
        return ImportReport()
    return await service.import_blocked_domains(session, read_blocked_csv(path))

"""``make demo``: сиды -> синтетика -> прогон конвейера -> ID дела с наибольшим баллом (раздел 9 ТЗ).

Шаги: ``run_seeds()`` (все ``seed.py`` в порядке ``MODULE_ORDER``: каналы, набор правил knowledge, заблокированные
домены graph); ``data/synthetic/make_synthetic.py::load(session)`` — каналы ``@syn_…`` и страницы t.me/s через
collector (``post.captured.v1``) и заблокированные домены через graph; ``drain`` с реестром всех модулей
(``build_registry(strict=True)``) до опустошения outbox — smart_search, graph и classificator работают как в
``worker-pipeline``; затем первое дело очереди ``cases.service.list_queue`` (пока модуля cases нет — сообщение).
Запускается в ``worker-pipeline`` (сеть песочницы: скриншоты лендингов). Тот же конвейер на синтетике проверяет
``tests/integration/test_pipeline_synthetic.py``.
"""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import logging
import sys
from pathlib import Path

from kuzatuv.core.db import dispose_engine, session_scope
from kuzatuv.core.events import drain
from kuzatuv.core.logging import setup_logging
from kuzatuv.seed import run_seeds
from kuzatuv.workers.pipeline import build_registry

log = logging.getLogger("kuzatuv.demo")

ROOT = Path(__file__).resolve().parents[1]
SYNTHETIC = ROOT / "data" / "synthetic" / "make_synthetic.py"


async def load_synthetic() -> object | None:
    if not SYNTHETIC.exists():
        print("Синтетика: data/synthetic/make_synthetic.py пока нет — шаг пропущен")
        return None
    spec = importlib.util.spec_from_file_location("kuzatuv_make_synthetic", SYNTHETIC)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Не удалось загрузить {SYNTHETIC}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    load = getattr(module, "load", None)
    if load is None:
        print("Синтетика: в make_synthetic.py нет функции load(session) — шаг пропущен")
        return None
    async with session_scope() as session:
        result = load(session)
        if inspect.isawaitable(result):
            result = await result
    print("Синтетика загружена:", result)
    return result


async def top_case() -> object | None:
    try:
        from kuzatuv.cases import service as cases_service  # type: ignore[attr-defined]
    except ImportError:
        print("Модуль cases пока не реализован — ID дела недоступен")
        return None
    async with session_scope() as session:
        queue = await cases_service.list_queue(session)
    if not queue:
        return None
    first = queue[0]
    return getattr(first, "id", None) or (first.get("id") if isinstance(first, dict) else first)


async def run_demo() -> object | None:
    seeded = await run_seeds()
    print("Сиды:", ", ".join(seeded) if seeded else "нет")
    await load_synthetic()
    result = await drain(build_registry(strict=True))
    print(f"Конвейер: событий обработано {result.processed}, с ошибкой {result.failed}, пропущено {result.dead}")
    case_id = await top_case()
    if case_id is not None:
        print(f"Дело с наибольшим баллом: {case_id}")
    return case_id


async def _main() -> None:
    try:
        await run_demo()
    finally:
        await dispose_engine()


if __name__ == "__main__":
    setup_logging()
    asyncio.run(_main())

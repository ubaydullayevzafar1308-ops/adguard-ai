"""Загрузка сидов: ``python -m kuzatuv.seed [модуль ...]``.

Для каждого ``kuzatuv/<module>/seed.py`` вызывается ``seed(session)`` (async или обычная функция)
в отдельной транзакции, в порядке ``core.modules.MODULE_ORDER``. Сиды обязаны быть идемпотентными:
повторный запуск не создаёт дублей.
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import logging

from kuzatuv.core.db import dispose_engine, session_scope
from kuzatuv.core.logging import setup_logging
from kuzatuv.core.modules import discover

log = logging.getLogger("kuzatuv.seed")


async def run_seeds(only: list[str] | None = None) -> list[str]:
    """Выполнить сиды модулей (всех или перечисленных). Возвращает список модулей, чьи сиды выполнены."""
    done: list[str] = []
    for found in discover("seed", strict=True):
        if only and found.module not in only:
            continue
        func = getattr(found.part, "seed", None)
        if not callable(func):
            raise TypeError(f"kuzatuv.{found.module}.seed не содержит функцию seed(session)")
        async with session_scope() as session:
            result = func(session)
            if inspect.isawaitable(result):
                result = await result
        log.info("Сиды модуля %s загружены%s", found.module, f": {result}" if result is not None else "")
        done.append(found.module)
    return done


async def _main(only: list[str]) -> None:
    try:
        done = await run_seeds(only or None)
        print("Сиды загружены:", ", ".join(done) if done else "нет модулей с seed.py")
    finally:
        await dispose_engine()


def main() -> None:
    setup_logging()
    parser = argparse.ArgumentParser(description="Загрузка сидов модулей Kuzatuv")
    parser.add_argument("modules", nargs="*", help="модули (по умолчанию — все)")
    args = parser.parse_args()
    asyncio.run(_main(args.modules))


if __name__ == "__main__":
    main()

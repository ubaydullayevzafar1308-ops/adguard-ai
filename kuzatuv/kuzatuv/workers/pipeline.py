"""Процесс-потребитель событий (``python -m kuzatuv.workers.pipeline``), раздел 6.1 ТЗ.

Обработчики находятся автоматически: для каждого ``kuzatuv/<module>/handlers.py`` вызывается
``register(registry)``. Этот файл модулям трогать не нужно.
"""

from __future__ import annotations

import asyncio
import logging
import signal

from kuzatuv.core.config import get_settings
from kuzatuv.core.db import dispose_engine
from kuzatuv.core.events import HandlerRegistry, run_consumer
from kuzatuv.core.logging import setup_logging
from kuzatuv.core.modules import discover

log = logging.getLogger("kuzatuv.workers.pipeline")


def build_registry(*, strict: bool | None = None) -> HandlerRegistry:
    """Реестр со всеми обработчиками модулей (``handlers.register(registry)``)."""
    registry = HandlerRegistry()
    strict = get_settings().kuzatuv_discovery_strict if strict is None else strict
    for found in discover("handlers", strict=strict):
        register = getattr(found.part, "register", None)
        if not callable(register):
            msg = f"kuzatuv.{found.module}.handlers не содержит функцию register(registry)"
            if strict:
                raise TypeError(msg)
            log.error(msg)
            continue
        try:
            register(registry)
        except Exception:
            if strict:
                raise
            log.exception("Ошибка регистрации обработчиков модуля %s", found.module)
    return registry


async def main() -> None:
    setup_logging()
    get_settings().warn_insecure_defaults()
    registry = build_registry()
    log.info("Зарегистрировано обработчиков: %d", len(registry))
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # pragma: no cover - Windows
            pass
    try:
        await run_consumer(registry, stop=stop)
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())

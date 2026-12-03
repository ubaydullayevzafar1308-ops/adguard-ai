"""Процесс опроса каналов (``python -m kuzatuv.workers.collector``), раздел 7.1 ТЗ.

Работает 24/7. Планировщик (APScheduler, раздел 3) раз в ``TICK_SECONDS`` запускает один «тик»:
тик вызывает ``kuzatuv.collector.poller.poll_due_channels(...)``, который сам выбирает каналы «к опросу»
(``hot`` — раз в ``POLL_HOT_MINUTES``, ``cold`` — раз в ``POLL_COLD_MINUTES``) и соблюдает ``TME_MAX_RPM``.

Контракт поллера (реализует модуль collector, этап M1)::

    async def poll_due_channels(sessionmaker, *, settings, stop: asyncio.Event) -> int
        # возвращает число опрошенных каналов; между каналами проверяет stop.is_set()

Свойства процесса:

* не завершается, если каналов нет или модуль collector ещё не установлен (тик просто ничего не делает);
* ошибка тика (сеть, БД) пишется в лог, процесс продолжает работу — следующий тик по расписанию;
* одновременно выполняется не больше одного тика (``max_instances=1``, пропущенные тики склеиваются);
* SIGTERM/SIGINT: новые тики не запускаются, текущий получает ``stop`` и до ``SHUTDOWN_TIMEOUT`` секунд на
  завершение, затем отменяется; процесс выходит с кодом 0.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import signal
from datetime import UTC, datetime, timedelta
from types import ModuleType
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from kuzatuv.core.config import get_settings
from kuzatuv.core.db import dispose_engine, get_sessionmaker
from kuzatuv.core.logging import setup_logging

log = logging.getLogger("kuzatuv.workers.collector")

#: Шаг планировщика: раз в минуту выясняем, каким каналам пора опрашиваться (минимальный интервал — 1 мин).
TICK_SECONDS = 60.0
#: Сколько ждать завершения текущего тика после SIGTERM, прежде чем отменить его.
SHUTDOWN_TIMEOUT = 30.0
POLLER_MODULE = "kuzatuv.collector.poller"
JOB_ID = "collector.poll"
OLX_JOB_ID = "collector-olx"


def _import_poller() -> ModuleType:
    return importlib.import_module(POLLER_MODULE)


def _poller_absent(exc: ModuleNotFoundError) -> bool:
    """Отсутствует сам модуль поллера (а не его зависимость внутри)."""
    return exc.name in {POLLER_MODULE, "kuzatuv.collector"}


class CollectorWorker:
    """Планировщик опроса каналов. Один экземпляр на процесс."""

    def __init__(
        self,
        *,
        sessionmaker: Any = None,
        tick_seconds: float = TICK_SECONDS,
        shutdown_timeout: float = SHUTDOWN_TIMEOUT,
    ) -> None:
        self._sessionmaker = sessionmaker
        self.tick_seconds = tick_seconds
        self.shutdown_timeout = shutdown_timeout
        self.stop = asyncio.Event()
        self.ticks = 0
        self._inflight: set[asyncio.Task[Any]] = set()
        self._warned_absent = False
        self.scheduler: AsyncIOScheduler | None = None

    # --- тик ---------------------------------------------------------------------------------------------
    def _load_poller(self) -> ModuleType | None:
        try:
            return _import_poller()
        except ModuleNotFoundError as exc:
            if not _poller_absent(exc):
                raise
            if not self._warned_absent:
                log.warning("Модуль %s не установлен — каналов к опросу нет, жду", POLLER_MODULE)
                self._warned_absent = True
            return None

    async def tick(self) -> int:
        """Один проход: опросить каналы, которым пора. Возвращает число опрошенных каналов (0 при ошибке)."""
        task = asyncio.current_task()
        if task is not None:
            self._inflight.add(task)
        self.ticks += 1
        try:
            if self.stop.is_set():
                return 0
            poller = self._load_poller()
            if poller is None:
                return 0
            sessionmaker = self._sessionmaker or get_sessionmaker()
            polled = await poller.poll_due_channels(sessionmaker, settings=get_settings(), stop=self.stop)
            polled = int(polled or 0)
            if polled:
                log.info("Опрошено каналов: %d", polled)
            return polled
        except asyncio.CancelledError:
            log.warning("Тик опроса прерван при остановке")
            raise
        except Exception:
            log.exception("Ошибка тика опроса каналов; следующий — по расписанию")
            return 0
        finally:
            if task is not None:
                self._inflight.discard(task)

    async def olx_tick(self) -> int:
        """Опрос объявлений OLX: отдельное задание, чтобы не задерживать каналы Telegram."""
        task = asyncio.current_task()
        if task is not None:
            self._inflight.add(task)
        try:
            if self.stop.is_set():
                return 0
            from kuzatuv.collector.olx import poll_olx

            return (await poll_olx(self._sessionmaker or get_sessionmaker(), stop=self.stop)).created
        except asyncio.CancelledError:
            log.warning("Опрос OLX прерван при остановке")
            raise
        except Exception:
            log.exception("Ошибка опроса OLX; следующий — по расписанию")
            return 0
        finally:
            if task is not None:
                self._inflight.discard(task)

    # --- планировщик -------------------------------------------------------------------------------------
    def build_scheduler(self) -> AsyncIOScheduler:
        scheduler = AsyncIOScheduler(event_loop=asyncio.get_running_loop(), timezone=UTC)
        scheduler.add_job(
            self.tick,
            IntervalTrigger(seconds=self.tick_seconds, timezone=UTC),
            id=JOB_ID,
            name="Опрос каналов t.me/s",
            next_run_time=datetime.now(UTC),  # первый тик — сразу после старта
            max_instances=1,
            coalesce=True,
            misfire_grace_time=None,
        )
        from kuzatuv.collector.olx import poll_interval_minutes

        scheduler.add_job(
            self.olx_tick,
            IntervalTrigger(minutes=poll_interval_minutes(), timezone=UTC),
            id=OLX_JOB_ID,
            name="Опрос объявлений OLX",
            next_run_time=datetime.now(UTC) + timedelta(seconds=30),  # после первого тика Telegram
            max_instances=1,
            coalesce=True,
            misfire_grace_time=None,
        )
        return scheduler

    async def run(self) -> None:
        """Работать до ``self.stop``; затем корректно остановиться."""
        self.scheduler = self.build_scheduler()
        self.scheduler.start()
        try:
            await self.stop.wait()
        finally:
            await self._shutdown()

    async def _shutdown(self) -> None:
        log.info("Остановка сборщика: новые тики не запускаются")
        self.stop.set()
        if self.scheduler is not None and self.scheduler.running:
            self.scheduler.pause()
        pending = [t for t in self._inflight if not t.done()]
        if pending:
            _, still = await asyncio.wait(pending, timeout=self.shutdown_timeout)
            for t in still:
                t.cancel()
            if still:
                await asyncio.gather(*still, return_exceptions=True)
        if self.scheduler is not None and self.scheduler.running:
            self.scheduler.shutdown(wait=False)


def install_signal_handlers(stop: asyncio.Event) -> list[signal.Signals]:
    loop = asyncio.get_running_loop()
    installed: list[signal.Signals] = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
            installed.append(sig)
        except (NotImplementedError, RuntimeError):  # pragma: no cover - Windows / не главный поток
            pass
    return installed


async def main() -> None:
    setup_logging()
    settings = get_settings()
    settings.warn_insecure_defaults()
    worker = CollectorWorker()
    installed = install_signal_handlers(worker.stop)
    log.info(
        "Сборщик запущен: тик %s с, hot — раз в %d мин, cold — раз в %d мин, лимит %d запросов/мин",
        int(worker.tick_seconds),
        settings.poll_hot_minutes,
        settings.poll_cold_minutes,
        settings.tme_max_rpm,
    )
    loop = asyncio.get_running_loop()
    try:
        await worker.run()
    finally:
        for sig in installed:
            loop.remove_signal_handler(sig)
        await dispose_engine()
        log.info("Сборщик остановлен")


if __name__ == "__main__":
    asyncio.run(main())

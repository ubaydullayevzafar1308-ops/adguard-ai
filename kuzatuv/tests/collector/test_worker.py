"""Процесс опроса каналов ``python -m kuzatuv.workers.collector`` (разделы 5, 7.1 ТЗ; M0: ``make up`` зелёный)."""

from __future__ import annotations

import asyncio
import os
import signal
import sys
import types
from pathlib import Path

import pytest
from apscheduler.triggers.interval import IntervalTrigger

from kuzatuv.workers import collector as worker_mod
from kuzatuv.workers.collector import JOB_ID, POLLER_MODULE, CollectorWorker

ROOT = Path(__file__).resolve().parents[2]


def _fake_poller(monkeypatch: pytest.MonkeyPatch, func) -> None:  # type: ignore[no-untyped-def]
    mod = types.ModuleType(POLLER_MODULE)
    mod.poll_due_channels = func  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, POLLER_MODULE, mod)


def _no_poller(monkeypatch: pytest.MonkeyPatch) -> None:
    # None в sys.modules → import_module бросает ModuleNotFoundError(name=POLLER_MODULE)
    monkeypatch.setitem(sys.modules, POLLER_MODULE, None)


async def test_scheduler_job_settings() -> None:
    w = CollectorWorker(sessionmaker=object())
    scheduler = w.build_scheduler()
    job = scheduler.get_job(JOB_ID)
    assert job is not None
    assert isinstance(job.trigger, IntervalTrigger)
    assert job.trigger.interval.total_seconds() == worker_mod.TICK_SECONDS == 60
    assert job.max_instances == 1 and job.coalesce is True
    assert job.next_run_time is not None  # первый тик — сразу после старта


async def test_tick_without_collector_module(monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    _no_poller(monkeypatch)
    w = CollectorWorker(sessionmaker=object())
    assert await w.tick() == 0
    assert await w.tick() == 0
    warnings = [r for r in caplog.records if "не установлен" in r.getMessage()]
    assert len(warnings) == 1  # предупреждение — один раз, не на каждый тик


async def test_tick_calls_poller_with_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple] = []
    sm = object()

    async def poll_due_channels(sessionmaker, *, settings, stop):  # type: ignore[no-untyped-def]
        calls.append((sessionmaker, settings, stop))
        return 3

    _fake_poller(monkeypatch, poll_due_channels)
    w = CollectorWorker(sessionmaker=sm)
    assert await w.tick() == 3
    ((got_sm, settings, stop),) = calls
    assert got_sm is sm and stop is w.stop
    assert settings.poll_hot_minutes >= 1 and settings.tme_max_rpm >= 1


async def test_tick_error_does_not_crash(monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    async def poll_due_channels(sessionmaker, *, settings, stop):  # type: ignore[no-untyped-def]
        raise RuntimeError("t.me недоступен")

    _fake_poller(monkeypatch, poll_due_channels)
    w = CollectorWorker(sessionmaker=object())
    assert await w.tick() == 0
    assert any("Ошибка тика" in r.getMessage() for r in caplog.records)


async def test_broken_dependency_inside_poller_is_logged(monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    def broken_import():  # type: ignore[no-untyped-def]
        raise ModuleNotFoundError("No module named 'missing_dep'", name="missing_dep")

    monkeypatch.setattr(worker_mod, "_import_poller", broken_import)
    w = CollectorWorker(sessionmaker=object())
    assert await w.tick() == 0  # не маскируется под «модуль не установлен», но и процесс не падает
    assert any("Ошибка тика" in r.getMessage() for r in caplog.records)


async def test_run_ticks_until_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    async def poll_due_channels(sessionmaker, *, settings, stop):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        return 0

    _fake_poller(monkeypatch, poll_due_channels)
    w = CollectorWorker(sessionmaker=object(), tick_seconds=0.05)
    task = asyncio.create_task(w.run())
    await asyncio.sleep(0.4)
    assert not task.done()  # процесс живёт
    w.stop.set()
    await asyncio.wait_for(task, 5)
    assert calls >= 2
    assert w.scheduler is not None and not w.scheduler.running


async def test_run_without_channels_keeps_running(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_poller(monkeypatch)
    w = CollectorWorker(sessionmaker=object(), tick_seconds=0.05)
    task = asyncio.create_task(w.run())
    await asyncio.sleep(0.3)
    assert not task.done() and w.ticks >= 2
    w.stop.set()
    await asyncio.wait_for(task, 5)


async def test_graceful_stop_waits_for_current_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()
    finished: list[bool] = []

    async def poll_due_channels(sessionmaker, *, settings, stop):  # type: ignore[no-untyped-def]
        started.set()
        await asyncio.sleep(0.3)
        finished.append(stop.is_set())  # поллер видит сигнал остановки
        return 1

    _fake_poller(monkeypatch, poll_due_channels)
    w = CollectorWorker(sessionmaker=object(), tick_seconds=60)
    task = asyncio.create_task(w.run())
    await asyncio.wait_for(started.wait(), 5)
    w.stop.set()
    await asyncio.wait_for(task, 5)
    assert finished == [True]


async def test_stuck_tick_cancelled_after_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()
    cancelled: list[bool] = []

    async def poll_due_channels(sessionmaker, *, settings, stop):  # type: ignore[no-untyped-def]
        started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        return 0

    _fake_poller(monkeypatch, poll_due_channels)
    w = CollectorWorker(sessionmaker=object(), tick_seconds=60, shutdown_timeout=0.2)
    task = asyncio.create_task(w.run())
    await asyncio.wait_for(started.wait(), 5)
    w.stop.set()
    await asyncio.wait_for(task, 5)
    assert cancelled == [True]


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM — только POSIX")
async def test_process_runs_and_exits_cleanly_on_sigterm(test_database_url: str) -> None:
    """Как в compose: процесс стартует, не падает без каналов и выходит с кодом 0 по SIGTERM."""
    env = {**os.environ, "DATABASE_URL": test_database_url, "PYTHONUNBUFFERED": "1"}
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "kuzatuv.workers.collector",
        cwd=ROOT,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    assert proc.stdout is not None
    lines: list[str] = []
    try:

        async def wait_for_line(marker: str) -> None:
            while True:
                raw = await proc.stdout.readline()  # type: ignore[union-attr]
                if not raw:
                    raise AssertionError("процесс завершился:\n" + "".join(lines))
                lines.append(raw.decode())
                if marker in lines[-1]:
                    return

        await asyncio.wait_for(wait_for_line("Сборщик запущен"), 30)
        await asyncio.sleep(1.5)  # успел пройти первый тик
        assert proc.returncode is None, "".join(lines)
        proc.send_signal(signal.SIGTERM)
        out, _ = await asyncio.wait_for(proc.communicate(), 40)
        lines.append(out.decode())
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    text = "".join(lines)
    assert proc.returncode == 0, text
    assert "Сборщик остановлен" in text
    assert "Traceback" not in text

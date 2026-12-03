"""Outbox/inbox и конверт CloudEvents — раздел 6.1 ТЗ."""

from __future__ import annotations

import asyncio
import uuid
from collections import Counter
from datetime import datetime

import pytest
from sqlalchemy import func, select, text, update

from kuzatuv.core.events import (
    AD_FLAGGED,
    POST_CAPTURED,
    CloudEvent,
    HandlerRegistry,
    InboxRecord,
    OutboxEvent,
    default_source,
    drain,
    pending_count,
    process_batch,
    publish,
    run_consumer,
)


async def _rows(sessionmaker) -> list[OutboxEvent]:
    async with sessionmaker() as s:
        return list((await s.scalars(select(OutboxEvent).order_by(OutboxEvent.id))).all())


async def _publish_n(sessionmaker, n: int, type_: str = POST_CAPTURED) -> list[uuid.UUID]:
    ids = []
    async with sessionmaker() as s, s.begin():
        for i in range(n):
            ids.append(await publish(s, type_, f"post/test/{i}", {"post_id": i}))
    return ids


# --------------------------------------------------------------------------- publish


async def test_publish_in_same_transaction(sessionmaker) -> None:
    # откат транзакции — события нет
    async with sessionmaker() as s:
        await publish(s, POST_CAPTURED, "post/daryo/1", {"post_id": 1})
        await s.rollback()
    assert await _rows(sessionmaker) == []

    # commit — событие есть, со всеми полями таблицы 6.1
    async with sessionmaker() as s:
        event_id = await publish(
            s, AD_FLAGGED, "post/daryo/139781", {"post_id": 1024, "at": datetime(2026, 12, 3), "u": uuid.UUID(int=1)}
        )
        await s.commit()
    [row] = await _rows(sessionmaker)
    assert row.id == event_id and event_id.version == 7
    assert row.type == AD_FLAGGED
    assert row.subject == "post/daryo/139781"
    assert row.source == "kuzatuv/classificator"
    assert row.data == {"post_id": 1024, "at": "2026-12-03T00:00:00", "u": str(uuid.UUID(int=1))}
    assert row.created_at is not None and row.processed_at is None
    assert row.attempts == 0 and row.last_error is None


async def test_publish_validation(db_session) -> None:
    with pytest.raises(ValueError):
        await publish(db_session, "PostCaptured", "post/x/1", {})
    with pytest.raises(ValueError):
        await publish(db_session, POST_CAPTURED, "", {})
    with pytest.raises(TypeError):
        await publish(db_session, POST_CAPTURED, "post/x/1", [1, 2])  # type: ignore[arg-type]
    eid = await publish(db_session, "custom.thing.v2", "x/1", {}, source="kuzatuv/test")
    assert isinstance(eid, uuid.UUID)


def test_default_source() -> None:
    assert default_source(POST_CAPTURED) == "kuzatuv/collector"
    assert default_source("unknown.v1") == "kuzatuv"


# --------------------------------------------------------------------------- потребитель


async def test_consumer_delivers_cloudevent(sessionmaker, run_outbox) -> None:
    received: list[CloudEvent] = []
    registry = HandlerRegistry()

    @registry.on(POST_CAPTURED)
    async def on_captured(session, event: CloudEvent) -> None:
        received.append(event)

    [eid] = await _publish_n(sessionmaker, 1)
    result = await run_outbox(registry=registry)
    assert result.processed == 1 and result.failed == 0

    [event] = received
    envelope = event.model_dump(mode="json")
    assert set(envelope) >= {"specversion", "id", "type", "source", "subject", "time", "data"}
    assert envelope["specversion"] == "1.0"
    assert envelope["time"].endswith("Z")  # UTC, ISO-8601
    assert event.time.utcoffset().total_seconds() == 0  # type: ignore[union-attr]
    assert event.id == str(eid) and event.event_id == eid
    assert event.type == POST_CAPTURED and event.source == "kuzatuv/collector"
    assert event.subject == "post/test/0" and event.data == {"post_id": 0}

    [row] = await _rows(sessionmaker)
    assert row.processed_at is not None
    async with sessionmaker() as s:
        inbox = (await s.scalars(select(InboxRecord))).all()
    assert len(inbox) == 1
    assert inbox[0].event_id == eid and inbox[0].handler.endswith(".on_captured")


async def test_inbox_idempotency_on_redelivery(sessionmaker, run_outbox) -> None:
    calls: Counter[str] = Counter()
    registry = HandlerRegistry()

    async def handler(session, event) -> None:
        calls[event.id] += 1

    registry.register(POST_CAPTURED, handler, name="test.handler")
    [eid] = await _publish_n(sessionmaker, 1)
    await run_outbox(registry=registry)
    # повторная доставка того же события (сбой после обработки, ручной replay)
    async with sessionmaker() as s, s.begin():
        await s.execute(update(OutboxEvent).values(processed_at=None))
    result = await run_outbox(registry=registry)
    assert result.processed == 1
    assert calls[str(eid)] == 1  # обработчик не вызван второй раз
    async with sessionmaker() as s:
        assert await s.scalar(select(func.count()).select_from(InboxRecord)) == 1


async def test_handler_effects_are_atomic_with_inbox(sessionmaker, run_outbox) -> None:
    """Событие, опубликованное упавшим обработчиком, откатывается вместе с ним (SAVEPOINT)."""
    registry = HandlerRegistry()
    fail = {"on": True}

    @registry.on(POST_CAPTURED)
    async def flag(session, event) -> None:
        await publish(session, AD_FLAGGED, event.subject or "", {"post_id": event.data["post_id"]})
        if fail["on"]:
            raise RuntimeError("сбой после публикации")

    await _publish_n(sessionmaker, 1)
    await process_batch(registry, sessionmaker=sessionmaker)
    rows = await _rows(sessionmaker)
    assert [r.type for r in rows] == [POST_CAPTURED]  # ad.flagged откатился
    assert rows[0].attempts == 1 and "сбой после публикации" in (rows[0].last_error or "")

    fail["on"] = False
    await process_batch(registry, sessionmaker=sessionmaker)
    rows = await _rows(sessionmaker)
    assert [r.type for r in rows] == [POST_CAPTURED, AD_FLAGGED]
    assert rows[0].processed_at is not None


async def test_partial_failure_retries_only_failed_handler(sessionmaker) -> None:
    calls: Counter[str] = Counter()
    registry = HandlerRegistry()
    state = {"broken": True}

    async def ok(session, event) -> None:
        calls["ok"] += 1

    async def flaky(session, event) -> None:
        calls["flaky"] += 1
        if state["broken"]:
            raise ValueError("временная ошибка")

    registry.register(POST_CAPTURED, ok, name="ok")
    registry.register(POST_CAPTURED, flaky, name="flaky")
    await _publish_n(sessionmaker, 1)

    r1 = await process_batch(registry, sessionmaker=sessionmaker)
    assert r1.failed == 1 and r1.processed == 0
    [row] = await _rows(sessionmaker)
    assert row.attempts == 1 and row.processed_at is None and "flaky" in (row.last_error or "")

    state["broken"] = False
    r2 = await process_batch(registry, sessionmaker=sessionmaker)
    assert r2.processed == 1
    assert calls == {"ok": 1, "flaky": 2}  # успешный обработчик не повторялся


async def test_gives_up_after_five_attempts(sessionmaker, run_outbox) -> None:
    calls = Counter()
    registry = HandlerRegistry()

    @registry.on(POST_CAPTURED)
    async def always_fails(session, event) -> None:
        calls["n"] += 1
        raise RuntimeError("битые данные")

    await _publish_n(sessionmaker, 1)
    result = await run_outbox(registry=registry)
    assert calls["n"] == 5
    assert result.failed == 5 and result.dead == 1
    [row] = await _rows(sessionmaker)
    assert row.attempts == 5
    assert row.processed_at is None
    assert "битые данные" in (row.last_error or "")
    # дальше событие пропускается
    again = await run_outbox(registry=registry)
    assert again.fetched == 0 and calls["n"] == 5


async def test_order_by_id_and_batch_limit(sessionmaker) -> None:
    seen: list[int] = []
    registry = HandlerRegistry()

    @registry.on(POST_CAPTURED)
    async def collect(session, event) -> None:
        seen.append(event.data["post_id"])

    await _publish_n(sessionmaker, 60)
    first = await process_batch(registry, sessionmaker=sessionmaker)
    assert first.fetched == 50  # LIMIT 50
    second = await process_batch(registry, sessionmaker=sessionmaker)
    assert second.fetched == 10
    assert seen == list(range(60))  # порядок публикации (UUIDv7, ORDER BY id)


async def test_events_without_handlers_are_marked_processed(sessionmaker) -> None:
    await _publish_n(sessionmaker, 3, type_="nobody.listens.v1")
    result = await drain(HandlerRegistry(), sessionmaker=sessionmaker)
    assert result.processed == 3
    async with sessionmaker() as s:
        assert await pending_count(s) == 0


async def test_skip_locked(sessionmaker) -> None:
    """Событие, заблокированное другим потребителем, пропускается, а не ждёт (FOR UPDATE SKIP LOCKED)."""
    seen: list[int] = []
    registry = HandlerRegistry()

    @registry.on(POST_CAPTURED)
    async def collect(session, event) -> None:
        seen.append(event.data["post_id"])

    ids = await _publish_n(sessionmaker, 3)
    async with sessionmaker() as locker:
        await locker.execute(select(OutboxEvent.id).where(OutboxEvent.id == ids[0]).with_for_update())
        result = await asyncio.wait_for(process_batch(registry, sessionmaker=sessionmaker), timeout=10)
        assert result.processed == 2
        assert seen == [1, 2]
        await locker.rollback()
    result = await process_batch(registry, sessionmaker=sessionmaker)
    assert result.processed == 1 and seen == [1, 2, 0]


async def test_concurrent_consumers_process_each_event_once(sessionmaker) -> None:
    calls: Counter[str] = Counter()
    registry = HandlerRegistry()

    @registry.on(POST_CAPTURED)
    async def slow(session, event) -> None:
        await asyncio.sleep(0.001)
        await session.execute(text("SELECT 1"))
        calls[event.id] += 1

    await _publish_n(sessionmaker, 150)
    results = await asyncio.gather(*(drain(registry, sessionmaker=sessionmaker, batch_size=10) for _ in range(3)))
    assert sum(r.processed for r in results) == 150
    assert len(calls) == 150 and set(calls.values()) == {1}
    assert sum(1 for r in results if r.processed) >= 2  # работу действительно поделили


async def test_crashed_transaction_is_isolated(sessionmaker) -> None:
    """Обработчик, «убивший» соединение, не блокирует остальные события: попытка засчитывается отдельно."""
    seen: list[int] = []
    registry = HandlerRegistry()

    @registry.on(POST_CAPTURED)
    async def maybe_kill(session, event) -> None:
        if event.data["post_id"] == 1:
            await session.execute(text("SELECT pg_terminate_backend(pg_backend_pid())"))
        seen.append(event.data["post_id"])

    await _publish_n(sessionmaker, 3)
    await drain(registry, sessionmaker=sessionmaker, max_attempts=2)
    rows = await _rows(sessionmaker)
    by_id = {r.data["post_id"]: r for r in rows}
    assert by_id[0].processed_at is not None and by_id[2].processed_at is not None
    assert by_id[1].processed_at is None and by_id[1].attempts == 2 and by_id[1].last_error


async def test_run_consumer_stops(sessionmaker) -> None:
    registry = HandlerRegistry()
    done = asyncio.Event()

    @registry.on(POST_CAPTURED)
    async def mark(session, event) -> None:
        done.set()

    await _publish_n(sessionmaker, 1)
    stop = asyncio.Event()
    task = asyncio.create_task(run_consumer(registry, sessionmaker=sessionmaker, stop=stop, poll_interval=0.05))
    await asyncio.wait_for(done.wait(), timeout=10)
    stop.set()
    await asyncio.wait_for(task, timeout=10)


# --------------------------------------------------------------------------- реестр


def test_registry_rules() -> None:
    registry = HandlerRegistry()

    async def h(session, event) -> None: ...

    registry.register(POST_CAPTURED, h)
    with pytest.raises(ValueError):
        registry.register(POST_CAPTURED, h)  # то же имя дважды
    registry.register(AD_FLAGGED, h)  # на другой тип — можно

    def sync_handler(session, event) -> None: ...

    with pytest.raises(TypeError):
        registry.register(POST_CAPTURED, sync_handler)  # type: ignore[arg-type]
    assert registry.event_types == sorted([AD_FLAGGED, POST_CAPTURED])
    assert len(registry) == 2
    assert registry.handlers_for("nothing.v1") == []


async def test_last_error_has_no_phones_or_tokens(sessionmaker, run_outbox) -> None:
    """Раздел 2/10: в core.outbox.last_error нет телефона в открытом виде и токенов."""
    registry = HandlerRegistry()

    @registry.on(POST_CAPTURED)
    async def leaks(session, event) -> None:
        raise ValueError("тел +998901234567, заголовок Bearer SECRETTOKEN123")

    await _publish_n(sessionmaker, 1)
    await run_outbox(registry=registry)
    [row] = await _rows(sessionmaker)
    assert row.last_error
    assert "998901234567" not in row.last_error
    assert "SECRETTOKEN123" not in row.last_error
    assert "+998 90 ***-**-67" in row.last_error
    assert "Bearer ***" in row.last_error


async def test_crash_last_error_is_redacted(sessionmaker) -> None:
    """Путь «сломанной транзакции» (_record_crash) тоже маскирует текст исключения."""
    from kuzatuv.core.events import _EventCrashed, _record_crash

    [event_id] = await _publish_n(sessionmaker, 1)
    crash = _EventCrashed(event_id, ValueError("тел +998 91 222-33-44 Bearer abcdefTOKEN"))
    await _record_crash(sessionmaker, crash, max_attempts=5)
    [row] = await _rows(sessionmaker)
    assert row.attempts == 1
    assert "222-33-44" not in row.last_error and "abcdefTOKEN" not in row.last_error
    assert "+998 91 ***-**-44" in row.last_error


async def test_quick_events_do_not_wait_for_posts(sessionmaker) -> None:
    """Решение инспектора и новые сети обрабатываются раньше очереди постов (разбор поста — секунды OCR)."""
    seen: list[str] = []
    registry = HandlerRegistry()

    async def handler(session, event) -> None:
        seen.append(event.type)

    registry.register(POST_CAPTURED, handler, name="t.post")
    registry.register(AD_FLAGGED, handler, name="t.flag")
    await _publish_n(sessionmaker, 3)
    await _publish_n(sessionmaker, 1, AD_FLAGGED)
    await process_batch(registry, sessionmaker=sessionmaker, batch_size=2)
    assert seen[0] == AD_FLAGGED

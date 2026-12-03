"""События: transactional outbox в Postgres, inbox для идемпотентности, конверт CloudEvents 1.0.

Публикация (раздел 6.1 ТЗ)::

    from kuzatuv.core.events import publish, POST_CAPTURED
    await publish(session, POST_CAPTURED, f"post/{username}/{message_id}", {"post_id": post.id})

``publish`` пишет строку в ``core.outbox`` в ТОЙ ЖЕ транзакции, что и данные модуля:
нет commit — нет события.

Подписка — в ``kuzatuv/<module>/handlers.py``::

    def register(registry: HandlerRegistry) -> None:
        registry.register(POST_CAPTURED, on_post_captured)

    async def on_post_captured(session: AsyncSession, event: CloudEvent) -> None: ...

Потребитель (``workers/pipeline.py``) берёт пачку ``SELECT … FOR UPDATE SKIP LOCKED LIMIT 50
ORDER BY id``, для каждого обработчика проверяет ``core.inbox(event_id, handler)``,
выполняет обработчик в SAVEPOINT вместе с записью в inbox, при успехе всех обработчиков
ставит ``processed_at``. При ошибке ``attempts += 1`` и ``last_error``; после
``OUTBOX_MAX_ATTEMPTS`` (5) попыток событие больше не выбирается («пропуск с last_error»).
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from pydantic_core import to_jsonable_python
from sqlalchemy import DateTime, Index, Integer, Text, case, func, insert, select, text, update
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from kuzatuv.core.config import get_settings
from kuzatuv.core.db import Base, get_sessionmaker, utcnow
from kuzatuv.core.ids import uuid7
from kuzatuv.core.security import redact

log = logging.getLogger(__name__)

# --------------------------------------------------------------------------- каталог событий (раздел 8)

POST_CAPTURED = "post.captured.v1"
POST_EDITED = "post.edited.v1"
POST_DELETED = "post.deleted.v1"
SOURCE_DISCOVERED = "source.discovered.v1"
CREATIVE_GROUPED = "creative.grouped.v1"
RULES_PUBLISHED = "rules.published.v1"
AD_FLAGGED = "ad.flagged.v1"
CLUSTER_UPDATED = "cluster.updated.v1"
NETWORK_FOUND = "network.found.v1"
DOMAIN_STATUS_CHANGED = "domain.status_changed.v1"
CASE_CONFIRMED = "case.confirmed.v1"
CASE_DISMISSED = "case.dismissed.v1"
EVIDENCE_PACKED = "evidence.packed.v1"

#: тип события -> модули-публикаторы (первый — источник по умолчанию в CloudEvent.source)
EVENT_PUBLISHERS: dict[str, tuple[str, ...]] = {
    POST_CAPTURED: ("collector",),
    POST_EDITED: ("collector",),
    POST_DELETED: ("collector",),
    SOURCE_DISCOVERED: ("smart_search", "graph"),
    CREATIVE_GROUPED: ("smart_search",),
    RULES_PUBLISHED: ("knowledge",),
    AD_FLAGGED: ("classificator",),
    CLUSTER_UPDATED: ("graph",),
    NETWORK_FOUND: ("graph",),
    DOMAIN_STATUS_CHANGED: ("graph",),
    CASE_CONFIRMED: ("cases",),
    CASE_DISMISSED: ("cases",),
    EVIDENCE_PACKED: ("cases",),
}

#: тип события -> модули-слушатели (раздел 8). Проверяется интеграционным тестом подписок.
EVENT_SUBSCRIBERS: dict[str, tuple[str, ...]] = {
    POST_CAPTURED: ("smart_search", "graph", "classificator"),
    POST_EDITED: ("classificator",),
    POST_DELETED: ("classificator", "cases"),
    SOURCE_DISCOVERED: ("collector",),
    CREATIVE_GROUPED: ("classificator", "graph"),
    RULES_PUBLISHED: ("classificator",),
    AD_FLAGGED: ("graph", "cases"),
    CLUSTER_UPDATED: ("classificator",),
    NETWORK_FOUND: ("cases",),
    DOMAIN_STATUS_CHANGED: ("classificator", "integrator"),
    CASE_CONFIRMED: ("classificator", "integrator", "smart_search"),
    CASE_DISMISSED: ("classificator", "integrator", "smart_search"),
    EVIDENCE_PACKED: ("integrator",),
}

_TYPE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*\.v\d+$")


def default_source(event_type: str) -> str:
    publishers = EVENT_PUBLISHERS.get(event_type)
    return f"kuzatuv/{publishers[0]}" if publishers else "kuzatuv"


# --------------------------------------------------------------------------- таблицы core.outbox / core.inbox


class OutboxEvent(Base):
    __tablename__ = "outbox"
    __table_args__ = (
        Index("ix_outbox_pending", "id", postgresql_where=text("processed_at IS NULL")),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default="kuzatuv")
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0", default=0)
    last_error: Mapped[str | None] = mapped_column(Text)


class InboxRecord(Base):
    __tablename__ = "inbox"
    __table_args__ = {"schema": "core"}

    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    handler: Mapped[str] = mapped_column(Text, primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


# --------------------------------------------------------------------------- конверт CloudEvents 1.0


class CloudEvent(BaseModel):
    """Конверт CloudEvents 1.0 (JSON-формат). Схема: contracts/events/cloudevent.json."""

    model_config = ConfigDict(frozen=True)

    specversion: Literal["1.0"] = "1.0"
    id: str
    type: str
    source: str
    subject: str | None = None
    time: datetime
    datacontenttype: str = "application/json"
    data: dict[str, Any]

    @property
    def event_id(self) -> uuid.UUID:
        return uuid.UUID(self.id)

    @classmethod
    def from_outbox(cls, row: Any) -> CloudEvent:
        return cls(
            id=str(row.id),
            type=row.type,
            source=row.source,
            subject=row.subject,
            time=row.created_at.astimezone(UTC),
            data=row.data,
        )


async def publish(
    session: AsyncSession,
    type: str,
    subject: str,
    data: dict[str, Any],
    *,
    source: str | None = None,
) -> uuid.UUID:
    """Записать событие в core.outbox в текущей транзакции сессии. Возвращает id (UUIDv7) события.

    ``data`` должна сериализоваться в JSON (datetime/UUID/Decimal/Enum приводятся автоматически).
    """
    if not _TYPE_RE.match(type):
        raise ValueError(f"Некорректный тип события: {type!r} (ожидается вида 'post.captured.v1')")
    if not subject:
        raise ValueError("subject события обязателен (например 'post/daryo/139781')")
    if not isinstance(data, dict):
        raise TypeError("data события должна быть dict")
    event_id = uuid7()
    await session.execute(
        insert(OutboxEvent).values(
            id=event_id,
            type=type,
            source=source or default_source(type),
            subject=subject,
            data=to_jsonable_python(data),
            created_at=utcnow(),
            attempts=0,
        )
    )
    return event_id


# --------------------------------------------------------------------------- реестр обработчиков

HandlerFunc = Callable[[AsyncSession, CloudEvent], Awaitable[None]]


@dataclass(frozen=True)
class Handler:
    event_type: str
    name: str
    func: HandlerFunc


@dataclass
class HandlerRegistry:
    """Реестр «тип события -> обработчики». Имя обработчика — ключ в core.inbox (не переименовывайте без нужды)."""

    _handlers: dict[str, list[Handler]] = field(default_factory=dict)

    def register(self, event_type: str, func: HandlerFunc, *, name: str | None = None) -> HandlerFunc:
        if not inspect.iscoroutinefunction(func):
            raise TypeError(f"Обработчик {func!r} должен быть async def (session, event)")
        handler_name = name or f"{func.__module__}.{func.__qualname__}"
        bucket = self._handlers.setdefault(event_type, [])
        if any(h.name == handler_name for h in bucket):
            raise ValueError(f"Обработчик {handler_name!r} уже зарегистрирован на {event_type}")
        bucket.append(Handler(event_type=event_type, name=handler_name, func=func))
        return func

    def on(self, event_type: str, *, name: str | None = None) -> Callable[[HandlerFunc], HandlerFunc]:
        def decorator(func: HandlerFunc) -> HandlerFunc:
            return self.register(event_type, func, name=name)

        return decorator

    def handlers_for(self, event_type: str) -> list[Handler]:
        return list(self._handlers.get(event_type, ()))

    @property
    def event_types(self) -> list[str]:
        return sorted(self._handlers)

    def __len__(self) -> int:
        return sum(len(v) for v in self._handlers.values())


# --------------------------------------------------------------------------- потребитель


@dataclass
class BatchResult:
    fetched: int = 0
    processed: int = 0
    failed: int = 0
    dead: int = 0

    def __iadd__(self, other: BatchResult) -> BatchResult:
        self.fetched += other.fetched
        self.processed += other.processed
        self.failed += other.failed
        self.dead += other.dead
        return self


class _EventCrashed(Exception):
    """Ошибка, после которой транзакцию пачки нельзя продолжать (сломано соединение и т.п.)."""

    def __init__(self, event_id: uuid.UUID, cause: BaseException) -> None:
        super().__init__(f"{event_id}: {cause!r}")
        self.event_id = event_id
        self.cause = cause


#: Разбор поста (OCR, проверка ссылок) занимает секунды, поэтому решения инспектора, новые сети и правила не ждут
#: очередь постов: сначала быстрые события, внутри каждой группы — порядок по id (6.1 ТЗ).
_BULK_TYPES = ("post.captured.v1", "post.edited.v1", "post.deleted.v1")
_LANE = case((OutboxEvent.type.in_(_BULK_TYPES), 1), else_=0)

_PENDING_COLUMNS = (
    OutboxEvent.id,
    OutboxEvent.type,
    OutboxEvent.source,
    OutboxEvent.subject,
    OutboxEvent.data,
    OutboxEvent.created_at,
    OutboxEvent.attempts,
)


def _safe_error(exc: BaseException) -> str:
    """``repr`` исключения без телефонов, токенов и секретов — для ``core.outbox.last_error`` (раздел 2, 10)."""
    return redact(repr(exc))


async def _process(
    sessionmaker: async_sessionmaker[AsyncSession],
    registry: HandlerRegistry,
    limit: int,
    max_attempts: int,
) -> BatchResult:
    result = BatchResult()
    async with sessionmaker() as session, session.begin():
        rows = (
            await session.execute(
                select(*_PENDING_COLUMNS)
                .where(OutboxEvent.processed_at.is_(None), OutboxEvent.attempts < max_attempts)
                .order_by(_LANE, OutboxEvent.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        result.fetched = len(rows)
        for row in rows:
            event = CloudEvent.from_outbox(row)
            errors: list[str] = []
            try:
                for handler in registry.handlers_for(row.type):
                    already = await session.scalar(
                        select(InboxRecord.event_id).where(
                            InboxRecord.event_id == row.id, InboxRecord.handler == handler.name
                        )
                    )
                    if already is not None:
                        continue
                    try:
                        async with session.begin_nested():
                            await handler.func(session, event)
                            await session.execute(insert(InboxRecord).values(event_id=row.id, handler=handler.name))
                    except Exception as exc:  # ошибка одного обработчика не мешает остальным
                        log.exception("Обработчик %s упал на событии %s (%s)", handler.name, row.id, row.type)
                        errors.append(f"{handler.name}: {_safe_error(exc)}")
                if errors:
                    attempts = row.attempts + 1
                    await session.execute(
                        update(OutboxEvent)
                        .where(OutboxEvent.id == row.id)
                        .values(attempts=attempts, last_error="; ".join(errors)[:4000])
                    )
                    result.failed += 1
                    if attempts >= max_attempts:
                        result.dead += 1
                        log.error("Событие %s (%s) пропущено после %d попыток", row.id, row.type, attempts)
                else:
                    await session.execute(
                        update(OutboxEvent).where(OutboxEvent.id == row.id).values(processed_at=utcnow())
                    )
                    result.processed += 1
            except Exception as exc:
                raise _EventCrashed(row.id, exc) from exc
    return result


async def _record_crash(
    sessionmaker: async_sessionmaker[AsyncSession], crash: _EventCrashed, max_attempts: int
) -> bool:
    """Зафиксировать неудачу события в отдельной транзакции. Возвращает True, если событие стало «мёртвым»."""
    async with sessionmaker() as session, session.begin():
        attempts = await session.scalar(
            update(OutboxEvent)
            .where(OutboxEvent.id == crash.event_id)
            .values(attempts=OutboxEvent.attempts + 1, last_error=_safe_error(crash.cause)[:4000])
            .returning(OutboxEvent.attempts)
        )
    return attempts is not None and attempts >= max_attempts


async def process_batch(
    registry: HandlerRegistry,
    *,
    sessionmaker: async_sessionmaker[AsyncSession] | None = None,
    batch_size: int | None = None,
    max_attempts: int | None = None,
) -> BatchResult:
    """Обработать одну пачку событий (до ``batch_size``, по умолчанию 50)."""
    settings = get_settings()
    sm = sessionmaker or get_sessionmaker()
    limit = batch_size or settings.outbox_batch_size
    max_att = max_attempts or settings.outbox_max_attempts
    try:
        return await _process(sm, registry, limit, max_att)
    except _EventCrashed as crash:
        log.error("Пачка событий откатилась из-за %s; обрабатываю по одному", crash)
        if limit == 1:
            dead = await _record_crash(sm, crash, max_att)
            return BatchResult(fetched=1, failed=1, dead=int(dead))
    # изоляция «ядовитого» события: по одному событию на транзакцию
    total = BatchResult()
    for _ in range(limit):
        try:
            part = await _process(sm, registry, 1, max_att)
        except _EventCrashed as crash:
            dead = await _record_crash(sm, crash, max_att)
            part = BatchResult(fetched=1, failed=1, dead=int(dead))
        if part.fetched == 0:
            break
        total += part
    return total


async def drain(
    registry: HandlerRegistry,
    *,
    sessionmaker: async_sessionmaker[AsyncSession] | None = None,
    max_rounds: int = 1000,
    batch_size: int | None = None,
    max_attempts: int | None = None,
) -> BatchResult:
    """Крутить потребителя, пока в outbox есть что брать (тесты, ``make demo``)."""
    total = BatchResult()
    for _ in range(max_rounds):
        part = await process_batch(
            registry, sessionmaker=sessionmaker, batch_size=batch_size, max_attempts=max_attempts
        )
        if part.fetched == 0:
            break
        total += part
    return total


async def run_consumer(
    registry: HandlerRegistry,
    *,
    sessionmaker: async_sessionmaker[AsyncSession] | None = None,
    stop: asyncio.Event | None = None,
    poll_interval: float | None = None,
) -> None:
    """Бесконечный цикл потребителя (workers/pipeline.py). Останавливается по ``stop.set()``."""
    interval = poll_interval or get_settings().outbox_poll_interval
    stop = stop or asyncio.Event()
    log.info("Потребитель outbox запущен; типы событий: %s", ", ".join(registry.event_types) or "—")
    while not stop.is_set():
        try:
            result = await process_batch(registry, sessionmaker=sessionmaker)
        except Exception:
            log.exception("Ошибка цикла потребителя outbox")
            result = BatchResult()
        if result.fetched == 0:
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except TimeoutError:
                pass
    log.info("Потребитель outbox остановлен")


async def pending_count(session: AsyncSession) -> int:
    return int(
        await session.scalar(select(func.count()).select_from(OutboxEvent).where(OutboxEvent.processed_at.is_(None)))
        or 0
    )

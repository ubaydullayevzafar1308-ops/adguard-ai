"""Engine, сессии, общий DeclarativeBase и список схем модулей.

Соглашения (подробно — docs/CONVENTIONS.md):
* каждая таблица живёт в схеме своего модуля: ``__table_args__ = {"schema": "collector"}``;
* внешних ключей между схемами разных модулей нет — только «голые» id;
* транзакцией владеет вызывающий (API-зависимость, обработчик событий, воркер, seed):
  функции service.py НЕ вызывают ``commit()``/``rollback()``, максимум ``flush()``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Depends
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from kuzatuv.core.config import get_settings

#: Схема ядра + схемы модулей (создаются миграцией core_0001).
CORE_SCHEMA = "core"
MODULE_SCHEMAS: tuple[str, ...] = (
    "collector",
    "smart_search",
    "knowledge",
    "classificator",
    "graph",
    "cases",
    "integrator",
    "inference",
)
ALL_SCHEMAS: tuple[str, ...] = (CORE_SCHEMA, *MODULE_SCHEMAS)

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Общая база ORM-моделей всех модулей (одна metadata — для Alembic autogenerate)."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def utcnow() -> datetime:
    """Текущее время в UTC (aware). Все timestamptz в системе — в UTC."""
    return datetime.now(UTC)


_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def create_engine(url: str | None = None, *, null_pool: bool = False, **kwargs: Any) -> AsyncEngine:
    settings = get_settings()
    options: dict[str, Any] = {"echo": settings.db_echo, "pool_pre_ping": True}
    if null_pool:
        options["poolclass"] = NullPool
    else:
        options["pool_size"] = settings.db_pool_size
    options.update(kwargs)
    return create_async_engine(url or settings.database_url, **options)


def get_engine() -> AsyncEngine:
    """Процессный engine (создаётся лениво по DATABASE_URL)."""
    global _engine
    if _engine is None:
        _engine = create_engine()
    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _sessionmaker
    if _sessionmaker is None:
        _sessionmaker = async_sessionmaker(get_engine(), expire_on_commit=False, autoflush=True)
    return _sessionmaker


def set_engine(engine: AsyncEngine) -> None:
    """Подменить процессный engine (тесты, воркеры с особым пулом)."""
    global _engine, _sessionmaker
    _engine = engine
    _sessionmaker = async_sessionmaker(engine, expire_on_commit=False, autoflush=True)


async def dispose_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """Единица работы вне HTTP: ``async with session_scope() as s: ...`` — commit при успехе, rollback при ошибке."""
    async with get_sessionmaker()() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI-зависимость: одна транзакция на запрос; commit, если обработчик завершился без исключения.

    Используйте через ``SessionDep`` (scope="function": commit выполняется ДО отправки ответа).
    """
    async with get_sessionmaker()() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise


#: Аннотация для эндпоинтов: ``async def handler(session: SessionDep): ...``
SessionDep = Annotated[AsyncSession, Depends(get_session, scope="function")]


async def ping(session: AsyncSession) -> bool:
    await session.execute(text("SELECT 1"))
    return True

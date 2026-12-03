"""Alembic env: async (asyncpg), ветки по модулям, фильтр схем для autogenerate.

URL БД: ``-x url=...`` > ``sqlalchemy.url`` из alembic.ini > env ``DATABASE_URL`` > настройки kuzatuv.

Autogenerate по одному модулю (``-x`` — глобальная опция alembic, ставится ДО подкоманды):

* первая ревизия модуля::

    alembic -x module=collector revision --autogenerate --head=base --branch-label=collector \
        --depends-on=core_0001 --version-path=migrations/collector --rev-id=collector_0001 -m "collector: init"

* следующие::

    alembic -x module=collector revision --autogenerate --head=collector@head -m "..."

С ``-x module=<m>`` в ревизию попадают только таблицы схемы ``<m>`` (и их колонки, индексы, ограничения):
таблицы других схем из ``Base.metadata`` (``core.outbox``, модели соседей) и из БД игнорируются.
Без ``-x module`` сравниваются все схемы проекта (``ALL_SCHEMAS``), посторонние схемы (``public`` и т.п.) — нет.
"""

from __future__ import annotations

import asyncio
import os
import threading
from logging.config import fileConfig
from typing import Any

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from kuzatuv.core.db import ALL_SCHEMAS, Base

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

x_args = context.get_x_argument(as_dictionary=True)
MODULE_FILTER = x_args.get("module")


def _database_url() -> str:
    url = x_args.get("url") or config.get_main_option("sqlalchemy.url") or os.environ.get("DATABASE_URL")
    if not url:
        from kuzatuv.core.config import get_settings

        url = get_settings().database_url
    return url


def _is_autogenerate() -> bool:
    """Нужны ли ORM-модели: ``revision --autogenerate`` и ``alembic check`` сравнивают metadata с БД.

    Без моделей ``alembic check`` видит пустую metadata и ложно сообщает ``remove_table`` для всех таблиц.
    """
    if config.attributes.get("load_models"):
        return True
    cmd_opts = config.cmd_opts
    if cmd_opts is None:
        return False
    if getattr(cmd_opts, "autogenerate", False):
        return True
    cmd = getattr(cmd_opts, "cmd", None)  # CLI: (функция команды, позиционные, именованные)
    return bool(cmd) and getattr(cmd[0], "__name__", "") == "check"


def _load_models() -> None:
    """Импортировать models.py всех модулей — для autogenerate/check (upgrade не зависит от ORM-моделей)."""
    import kuzatuv.core.events  # noqa: F401  (core.outbox, core.inbox)
    from kuzatuv.core.modules import discover

    discover("models", strict=True)


def _allowed_schemas() -> set[str]:
    return {MODULE_FILTER} if MODULE_FILTER else set(ALL_SCHEMAS)


def include_name(name: str | None, type_: str, parent_names: dict[str, Any]) -> bool:
    """Фильтр отражения из БД: какие схемы/таблицы читать при сравнении."""
    allowed = _allowed_schemas()
    if type_ == "schema":
        return name in allowed
    if type_ == "table":
        return parent_names.get("schema_name") in allowed
    return True


def _object_schema(obj: Any, type_: str) -> str | None:
    if type_ == "table":
        return obj.schema
    table = getattr(obj, "table", None)  # column, index, unique/foreign_key constraint
    return getattr(table, "schema", None) if table is not None else None


def include_object(obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any) -> bool:
    """Фильтр объектов из ``Base.metadata`` и из БД: только таблицы разрешённых схем (и их части).

    ``include_name`` отсекает лишь отражённые из БД объекты; без этого фильтра таблицы чужих схем из
    metadata (например ``core.outbox`` при ``-x module=collector``) считались бы «добавленными».
    """
    if type_ in ("table", "column", "index", "unique_constraint", "foreign_key_constraint"):
        return _object_schema(obj, type_) in _allowed_schemas()
    return True


def _configure(**kwargs: Any) -> None:
    context.configure(
        target_metadata=Base.metadata,
        include_schemas=True,
        include_name=include_name,
        include_object=include_object,
        compare_type=True,
        compare_server_default=True,
        **kwargs,
    )


def run_migrations_offline() -> None:
    _configure(url=_database_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def _run_sync(connection: Connection) -> None:
    _configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    engine = create_async_engine(_database_url(), poolclass=pool.NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run_sync)
            await connection.commit()
    finally:
        await engine.dispose()


def run_migrations_online() -> None:
    external = config.attributes.get("connection")
    if external is not None:
        _run_sync(external)
        return
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(_run_async())
        return
    # вызвано из работающего event loop (например, из async-кода) — выполняем в отдельном потоке
    error: list[BaseException] = []

    def target() -> None:
        try:
            asyncio.run(_run_async())
        except BaseException as exc:  # pragma: no cover - пробрасываем ниже
            error.append(exc)

    thread = threading.Thread(target=target)
    thread.start()
    thread.join()
    if error:
        raise error[0]


if _is_autogenerate():
    _load_models()

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

"""Общая тестовая инфраструктура Kuzatuv (владелец — core). См. docs/CONVENTIONS.md, раздел «Тесты».

* На pytest-сессию в общем postgres создаётся уникальная БД ``kuzatuv_test_<uuid7hex>``, к ней применяются
  миграции ``alembic upgrade heads``, в конце сессии БД удаляется. БД создаётся лениво — только если тесту
  нужна БД (фикстуры db_session, sessionmaker, app, client, run_outbox, test_database_url).
* Между тестами все таблицы схем модулей очищаются (TRUNCATE … RESTART IDENTITY CASCADE).
* Админский DSN: env ``KUZATUV_TEST_PG_DSN`` (по умолчанию
  ``postgresql+asyncpg://kuzatuv:kuzatuv@localhost:<POSTGRES_HOST_PORT|5432>/kuzatuv``; POSTGRES_HOST_PORT
  читается из окружения или из .env в корне проекта).
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# --------------------------------------------------------------------------- окружение (до импорта kuzatuv)

TEST_INSPECTOR_TOKEN = "test-inspector-token"
TEST_ADMIN_TOKEN = "test-admin-token"
TEST_PHONE_SECRET = "test-phone-hmac-secret"


def _dotenv_value(key: str) -> str | None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return None
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip().strip("'\"")
    return None


def _admin_dsn() -> str:
    dsn = os.environ.get("KUZATUV_TEST_PG_DSN")
    if dsn:
        return dsn
    port = os.environ.get("POSTGRES_HOST_PORT") or _dotenv_value("POSTGRES_HOST_PORT") or "5432"
    return f"postgresql+asyncpg://kuzatuv:kuzatuv@localhost:{port}/kuzatuv"


def _with_database(dsn: str, database: str) -> str:
    from sqlalchemy.engine import make_url

    return make_url(dsn).set(database=database).render_as_string(hide_password=False)


def _asyncpg_dsn(dsn: str) -> str:
    from sqlalchemy.engine import make_url

    return make_url(dsn).set(drivername="postgresql").render_as_string(hide_password=False)


def _new_db_name() -> str:
    from kuzatuv.core.ids import uuid7

    return f"kuzatuv_test_{uuid7().hex}"


ADMIN_DSN = _admin_dsn()
TEST_DB_NAME = _new_db_name()
TEST_DATABASE_URL = _with_database(ADMIN_DSN, TEST_DB_NAME)

os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["API_TOKEN_INSPECTOR"] = TEST_INSPECTOR_TOKEN
os.environ["API_TOKEN_ADMIN"] = TEST_ADMIN_TOKEN
os.environ["PHONE_HMAC_SECRET"] = TEST_PHONE_SECRET
os.environ["SANDBOX_URL"] = "http://sandbox.test:8100"
os.environ.setdefault("KUZATUV_DISCOVERY_STRICT", "0")
os.environ.setdefault("BLOB_DIR", str(ROOT / ".pytest_cache" / "blobs-default"))

from kuzatuv.core import config as _config  # noqa: E402

_config.reset_settings_cache()

# --------------------------------------------------------------------------- создание/удаление тестовой БД


async def _create_database() -> None:
    import asyncpg

    conn = await asyncpg.connect(_asyncpg_dsn(ADMIN_DSN))
    try:
        await _drop_stale_databases(conn)
        await conn.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
    finally:
        await conn.close()


async def _drop_stale_databases(conn) -> None:  # type: ignore[no-untyped-def]
    """Удалить брошенные тестовые БД старше 6 часов (упавшие сессии других агентов)."""
    from kuzatuv.core.ids import uuid7_time

    rows = await conn.fetch("SELECT datname FROM pg_database WHERE datname LIKE 'kuzatuv_test_%'")
    threshold = datetime.now(UTC) - timedelta(hours=6)
    for row in rows:
        name = row["datname"]
        try:
            created = uuid7_time(uuid.UUID(name.removeprefix("kuzatuv_test_")))
        except ValueError:
            continue
        if created < threshold:
            try:
                await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            except Exception:  # pragma: no cover - чужая сессия ещё держит БД
                pass


async def _drop_database() -> None:
    import asyncpg

    conn = await asyncpg.connect(_asyncpg_dsn(ADMIN_DSN))
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}" WITH (FORCE)')
    finally:
        await conn.close()


def _run_migrations() -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL.replace("%", "%%"))
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "heads")


def _in_thread(func: Callable[[], object]) -> None:
    """Выполнить синхронный код (asyncio.run внутри) вне event loop pytest-asyncio."""
    import threading

    error: list[BaseException] = []

    def target() -> None:
        try:
            func()
        except BaseException as exc:
            error.append(exc)

    t = threading.Thread(target=target)
    t.start()
    t.join()
    if error:
        raise error[0]


@pytest.fixture(scope="session")
def test_database_url() -> Iterator[str]:
    """URL уникальной тестовой БД с применёнными миграциями (создаётся один раз на сессию)."""
    try:
        _in_thread(lambda: asyncio.run(_create_database()))
    except OSError as exc:
        pytest.exit(
            f"Postgres недоступен по {ADMIN_DSN.split('@')[-1]}: {exc}. Запустите: docker compose up -d postgres",
            returncode=3,
        )
    try:
        _in_thread(_run_migrations)
        yield TEST_DATABASE_URL
    finally:
        _in_thread(lambda: asyncio.run(_drop_database()))


@pytest.fixture(scope="session")
async def _engine(test_database_url: str) -> AsyncIterator[object]:
    from kuzatuv.core import db

    engine = db.create_engine(test_database_url, null_pool=True)
    db.set_engine(engine)
    yield engine
    await db.dispose_engine()


async def _truncate_all(engine) -> None:  # type: ignore[no-untyped-def]
    from sqlalchemy import text

    from kuzatuv.core.db import ALL_SCHEMAS

    async with engine.begin() as conn:
        rows = (
            await conn.execute(
                text("SELECT schemaname, tablename FROM pg_tables WHERE schemaname = ANY(:schemas)"),
                {"schemas": list(ALL_SCHEMAS)},
            )
        ).all()
        if rows:
            tables = ", ".join(f'"{s}"."{t}"' for s, t in rows)
            await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture
async def sessionmaker(_engine) -> AsyncIterator[object]:  # type: ignore[no-untyped-def]
    """async_sessionmaker тестовой БД (тот же, что у приложения). После теста таблицы очищаются."""
    from kuzatuv.core.db import get_sessionmaker

    yield get_sessionmaker()
    await _truncate_all(_engine)


@pytest.fixture
async def db_session(sessionmaker) -> AsyncIterator[object]:  # type: ignore[no-untyped-def]
    """AsyncSession к тестовой БД. Чтобы данные увидели API/потребитель — вызовите ``await db_session.commit()``."""
    async with sessionmaker() as session:
        yield session


# --------------------------------------------------------------------------- blob, приложение, клиент


@pytest.fixture
def blob_store(tmp_path: Path) -> Iterator[object]:
    """LocalBlobStore во временном каталоге; подменяет core.blob.get_blob_store() на время теста."""
    from kuzatuv.core.blob import LocalBlobStore, set_blob_store

    store = LocalBlobStore(tmp_path / "blobs")
    set_blob_store(store)
    yield store
    set_blob_store(None)


@pytest.fixture
def app(sessionmaker, blob_store):  # type: ignore[no-untyped-def]
    """Приложение FastAPI со всеми найденными роутерами модулей, на тестовой БД и временном BlobStore."""
    from kuzatuv.api.main import create_app
    from kuzatuv.core.blob import get_blob_store

    application = create_app()
    application.dependency_overrides[get_blob_store] = lambda: blob_store
    return application


@pytest.fixture
async def client(app) -> AsyncIterator[object]:  # type: ignore[no-untyped-def]
    """httpx.AsyncClient поверх приложения (без сети)."""
    import httpx

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


@pytest.fixture
def inspector_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {TEST_INSPECTOR_TOKEN}"}


@pytest.fixture
def admin_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {TEST_ADMIN_TOKEN}"}


# --------------------------------------------------------------------------- outbox


@pytest.fixture
def run_outbox(sessionmaker) -> Callable[..., Awaitable[object]]:  # type: ignore[no-untyped-def]
    """``await run_outbox()`` — прогнать потребителя outbox до опустошения.

    По умолчанию — реестр со всеми обработчиками модулей (handlers.register); можно передать свой:
    ``await run_outbox(registry=my_registry)``. Возвращает ``BatchResult``.
    """
    from kuzatuv.core.events import HandlerRegistry, drain
    from kuzatuv.workers.pipeline import build_registry

    async def _run(registry: HandlerRegistry | None = None, **kwargs: object) -> object:
        reg = registry if registry is not None else build_registry()
        return await drain(reg, sessionmaker=sessionmaker, **kwargs)  # type: ignore[arg-type]

    return _run

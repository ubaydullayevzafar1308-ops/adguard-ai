"""migrations/env.py: autogenerate с ``-x module=<m>`` видит только таблицы схемы модуля (3-07 / 4-25).

Тест гоняет настоящий env.py (как CLI ``alembic -x module=collector revision --autogenerate ...``) против
отдельной временной БД: в ``Base.metadata`` добавляется пробная таблица ``collector.zz_autogen_probe``,
ревизия пишется во временный каталог, затем ``alembic upgrade heads`` должен пройти.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from kuzatuv.core.db import Base

ROOT = Path(__file__).resolve().parents[2]
PROBE_TABLE = "zz_autogen_probe"
FOREIGN_SCHEMA = "zz_foreign_schema"


def _asyncpg_dsn(url: str) -> str:
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


async def _admin_exec(sql: str) -> None:
    import asyncpg

    admin = make_url(os.environ["DATABASE_URL"]).set(database="postgres")
    conn = await asyncpg.connect(_asyncpg_dsn(admin.render_as_string(hide_password=False)))
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


async def _fetch(url: str, sql: str) -> list[tuple]:
    import asyncpg

    conn = await asyncpg.connect(_asyncpg_dsn(url))
    try:
        return [tuple(r) for r in await conn.fetch(sql)]
    finally:
        await conn.close()


@pytest.fixture
def scratch_db_url() -> Iterator[str]:
    """Отдельная БД (не общая сессионная): тест добавляет в неё пробную ветку миграций."""
    name = f"kuzatuv_test_autogen_{uuid.uuid4().hex}"
    url = make_url(os.environ["DATABASE_URL"]).set(database=name).render_as_string(hide_password=False)
    asyncio.run(_admin_exec(f'CREATE DATABASE "{name}"'))
    try:
        yield url
    finally:
        asyncio.run(_admin_exec(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def _config(url: str, x_args: list[str], extra_version_dir: Path | None = None) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["configure_logger"] = False
    if extra_version_dir is not None:
        locations = cfg.get_main_option("version_locations") or ""
        cfg.set_main_option("version_locations", f"{locations}\n{extra_version_dir}")
    # как CLI: ``alembic -x ... revision --autogenerate`` (env.py читает cmd_opts.x и cmd_opts.autogenerate)
    cfg.cmd_opts = argparse.Namespace(x=[f"url={url}", *x_args], autogenerate=True)
    return cfg


@pytest.fixture
def probe_tables() -> Iterator[None]:
    """Пробные таблицы в общей metadata: collector.zz_autogen_probe (+индекс) и таблица чужой схемы."""
    probe = sa.Table(
        PROBE_TABLE,
        Base.metadata,
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("title", sa.Text, nullable=False),
        sa.Index(f"ix_{PROBE_TABLE}_title", "title"),
        schema="collector",
    )
    foreign = sa.Table(
        "zz_foreign_probe",
        Base.metadata,
        sa.Column("id", sa.BigInteger, primary_key=True),
        schema=FOREIGN_SCHEMA,
    )
    try:
        yield
    finally:
        Base.metadata.remove(probe)
        Base.metadata.remove(foreign)


def _generate(url: str, tmp: Path, x_args: list[str], rev_id: str) -> str:
    cfg = _config(url, x_args, extra_version_dir=tmp)
    command.revision(
        cfg,
        message="probe",
        autogenerate=True,
        head="base",
        branch_label=f"{rev_id}_branch",
        depends_on="core_0001",
        version_path=str(tmp),
        rev_id=rev_id,
    )
    files = list(tmp.glob(f"{rev_id}_*.py"))
    assert len(files) == 1, files
    return files[0].read_text(encoding="utf-8")


def test_module_autogenerate_contains_only_module_schema(
    scratch_db_url: str, probe_tables: None, tmp_path: Path
) -> None:
    command.upgrade(_config(scratch_db_url, []), "heads")

    text = _generate(scratch_db_url, tmp_path, ["module=collector"], "zzprobe_0001")

    assert f"op.create_table('{PROBE_TABLE}'" in text
    assert f"op.create_index('ix_{PROBE_TABLE}_title'" in text
    assert "schema='core'" not in text
    assert "'outbox'" not in text and "'inbox'" not in text
    assert FOREIGN_SCHEMA not in text
    # операции только над схемой collector
    schemas = {part.split("'")[0] for part in text.split("schema='")[1:]}
    assert schemas == {"collector"}

    # после ревизии модуля `alembic upgrade heads` проходит (раньше: DuplicateTableError core.inbox)
    command.upgrade(_config(scratch_db_url, [], extra_version_dir=tmp_path), "heads")
    rows = asyncio.run(
        _fetch(
            scratch_db_url,
            f"SELECT table_schema FROM information_schema.tables WHERE table_name = '{PROBE_TABLE}'",
        )
    )
    assert rows == [("collector",)]
    versions = asyncio.run(_fetch(scratch_db_url, "SELECT version_num FROM alembic_version"))
    assert ("zzprobe_0001",) in versions


def test_autogenerate_without_module_ignores_foreign_schemas(
    scratch_db_url: str, probe_tables: None, tmp_path: Path
) -> None:
    command.upgrade(_config(scratch_db_url, []), "heads")

    text = _generate(scratch_db_url, tmp_path, [], "zzall_0001")

    assert FOREIGN_SCHEMA not in text  # схема вне ALL_SCHEMAS не попадает в ревизию
    assert "'zz_foreign_probe'" not in text
    # core.outbox/inbox уже созданы core_0001 — повторно не создаются
    assert "op.create_table('outbox'" not in text
    assert "op.create_table('inbox'" not in text


def _check_config(url: str, x_args: list[str]) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["configure_logger"] = False
    # как CLI ``alembic -x module=<m> check``: в cmd_opts нет autogenerate, команда — в cmd
    cfg.cmd_opts = argparse.Namespace(x=[f"url={url}", *x_args], cmd=(command.check, [], []))
    return cfg


@pytest.mark.parametrize("module", ["collector", "knowledge"])
def test_alembic_check_loads_models(scratch_db_url: str, module: str) -> None:
    """``alembic -x module=<m> check`` после ``upgrade heads`` — без расхождений (раньше: ложный remove_table)."""
    command.upgrade(_config(scratch_db_url, []), "heads")
    command.check(_check_config(scratch_db_url, [f"module={module}"]))  # AutogenerateDiffsDetected — падение


def test_alembic_check_detects_missing_table(scratch_db_url: str, probe_tables: None) -> None:
    """check действительно сравнивает модели с БД: пробная таблица без миграции — расхождение."""
    from alembic.util import AutogenerateDiffsDetected

    command.upgrade(_config(scratch_db_url, []), "heads")
    with pytest.raises(AutogenerateDiffsDetected, match=PROBE_TABLE):
        command.check(_check_config(scratch_db_url, ["module=collector"]))

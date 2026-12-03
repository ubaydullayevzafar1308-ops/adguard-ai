"""Alembic: core_0001 создаёт расширение vector, схемы всех модулей, core.outbox и core.inbox."""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from kuzatuv.core.db import ALL_SCHEMAS, MODULE_SCHEMAS

ROOT = Path(__file__).resolve().parents[2]


async def test_schemas_and_extension(db_session) -> None:
    schemas = set((await db_session.scalars(text("SELECT schema_name FROM information_schema.schemata"))).all())
    assert set(ALL_SCHEMAS) <= schemas
    ext = await db_session.scalar(text("SELECT extname FROM pg_extension WHERE extname = 'vector'"))
    assert ext == "vector"


async def test_outbox_inbox_columns(db_session) -> None:
    rows = (
        await db_session.execute(
            text(
                "SELECT table_name, column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = 'core' ORDER BY table_name, ordinal_position"
            )
        )
    ).all()
    cols = {(t, c): d for t, c, d in rows}
    assert cols[("outbox", "id")] == "uuid"
    assert cols[("outbox", "type")] == "text"
    assert cols[("outbox", "subject")] == "text"
    assert cols[("outbox", "data")] == "jsonb"
    assert cols[("outbox", "created_at")] == "timestamp with time zone"
    assert cols[("outbox", "processed_at")] == "timestamp with time zone"
    assert cols[("outbox", "attempts")] == "integer"
    assert cols[("outbox", "last_error")] == "text"
    assert {c for t, c in cols if t == "inbox"} == {"event_id", "handler", "processed_at"}


async def test_all_heads_applied(db_session) -> None:
    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    applied = set((await db_session.scalars(text("SELECT version_num FROM alembic_version"))).all())
    # Ревизии модулей с depends_on="core_0001" (CONVENTIONS §7) поглощают core_0001 в alembic_version,
    # поэтому сравниваем не таблицу с get_heads(), а «текущие с учётом зависимостей».
    current = {r.revision for r in script.get_all_current(tuple(applied))}
    assert current >= set(script.get_heads())
    assert "core_0001" in current


def test_version_locations_cover_all_modules() -> None:
    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    locations = {Path(p).name for p in script.version_locations}
    assert locations == {"core", *MODULE_SCHEMAS}
    core = script.get_revision("core@head")
    assert core is not None and "core" in core.branch_labels

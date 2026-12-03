"""core: расширение vector, схемы всех модулей, core.outbox и core.inbox (раздел 6.1 ТЗ)

Revision ID: core_0001
Revises:
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "core_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("core",)
depends_on: str | Sequence[str] | None = None

MODULE_SCHEMAS = (
    "collector",
    "smart_search",
    "knowledge",
    "classificator",
    "graph",
    "cases",
    "integrator",
    "inference",
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE SCHEMA IF NOT EXISTS core")
    for schema in MODULE_SCHEMAS:
        op.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")

    op.create_table(
        "outbox",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), server_default="kuzatuv", nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_outbox"),
        schema="core",
    )
    op.create_index(
        "ix_outbox_pending",
        "outbox",
        ["id"],
        schema="core",
        postgresql_where=sa.text("processed_at IS NULL"),
    )
    op.create_table(
        "inbox",
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("handler", sa.Text(), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("event_id", "handler", name="pk_inbox"),
        schema="core",
    )


def downgrade() -> None:
    op.drop_table("inbox", schema="core")
    op.drop_index("ix_outbox_pending", table_name="outbox", schema="core")
    op.drop_table("outbox", schema="core")
    for schema in reversed(MODULE_SCHEMAS):
        op.execute(f"DROP SCHEMA IF EXISTS {schema}")
    op.execute("DROP SCHEMA IF EXISTS core")

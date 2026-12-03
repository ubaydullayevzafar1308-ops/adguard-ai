"""classificator: signals, labels, ocr_cache (раздел 7.4 ТЗ)

Revision ID: classificator_0001
Revises:
Create Date: 2026-12-03 07:00:00+00:00
"""

from collections.abc import Sequence

import pgvector.sqlalchemy  # noqa: F401
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "classificator_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("classificator",)
depends_on: str | Sequence[str] | None = "core_0001"


def upgrade() -> None:
    op.create_table(
        "signals",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("post_id", sa.BigInteger(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("rule_set_version", sa.Integer(), nullable=False),
        sa.Column("features", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("context", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("recomputed_from", sa.BigInteger(), nullable=True),
        sa.CheckConstraint("score >= 0 AND score <= 100", name=op.f("ck_signals_score_range")),
        sa.CheckConstraint("status IN ('green', 'yellow', 'red')", name=op.f("ck_signals_status_values")),
        sa.ForeignKeyConstraint(
            ["recomputed_from"],
            ["classificator.signals.id"],
            name=op.f("fk_signals_recomputed_from_signals"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_signals")),
        schema="classificator",
    )
    op.create_index("ix_signals_post_id_id", "signals", ["post_id", "id"], unique=False, schema="classificator")
    op.create_index("ix_signals_status", "signals", ["status"], unique=False, schema="classificator")
    # поиск постов по проверенному домену (пересчёт на domain.status_changed.v1)
    op.execute("CREATE INDEX ix_signals_context_domains ON classificator.signals USING gin ((context -> 'domains'))")

    op.create_table(
        "labels",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("post_id", sa.BigInteger(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("by_user", sa.Text(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("case_id", sa.BigInteger(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.CheckConstraint("label IN ('violation', 'ok')", name=op.f("ck_labels_label_values")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_labels")),
        schema="classificator",
    )
    op.create_index("ix_labels_post_id", "labels", ["post_id"], unique=False, schema="classificator")

    op.create_table(
        "ocr_cache",
        sa.Column("media_sha256", sa.Text(), nullable=False),
        sa.Column("words", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("model", sa.Text(), server_default="", nullable=False),
        sa.Column("version", sa.Text(), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("media_sha256", name=op.f("pk_ocr_cache")),
        schema="classificator",
    )


def downgrade() -> None:
    op.drop_table("ocr_cache", schema="classificator")
    op.drop_index("ix_labels_post_id", table_name="labels", schema="classificator")
    op.drop_table("labels", schema="classificator")
    op.execute("DROP INDEX IF EXISTS classificator.ix_signals_context_domains")
    op.drop_index("ix_signals_status", table_name="signals", schema="classificator")
    op.drop_index("ix_signals_post_id_id", table_name="signals", schema="classificator")
    op.drop_table("signals", schema="classificator")

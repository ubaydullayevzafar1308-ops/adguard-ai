"""collector: source_switches — выключатели потоков (Telegram, сайты)

Revision ID: collector_0002
Revises: collector_0001
Create Date: 2026-12-03 06:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "collector_0002"
down_revision: str | Sequence[str] | None = "collector_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "source_switches",
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_by", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_source_switches")),
        schema="collector",
    )


def downgrade() -> None:
    op.drop_table("source_switches", schema="collector")

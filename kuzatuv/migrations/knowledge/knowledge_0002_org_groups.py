"""knowledge: org_groups; источник документа — любой сайт, не только lex.uz

Revision ID: knowledge_0002
Revises: knowledge_0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "knowledge_0002"
down_revision = "knowledge_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "org_groups",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("topics", postgresql.JSONB(), nullable=False),
        sa.Column("members", postgresql.JSONB(), nullable=False),
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column("updated_by", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_org_groups")),
        sa.UniqueConstraint("title", name=op.f("uq_org_groups_title")),
        schema="knowledge",
    )
    op.execute("ALTER TABLE knowledge.legal_texts DROP CONSTRAINT IF EXISTS ck_legal_texts_url_lex_uz")
    op.create_check_constraint(
        op.f("ck_legal_texts_url_http"), "legal_texts", "url = '' OR url ~* '^https?://'", schema="knowledge"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_legal_texts_url_http"), "legal_texts", schema="knowledge", type_="check")
    op.create_check_constraint(
        op.f("ck_legal_texts_url_lex_uz"),
        "legal_texts",
        r"url ~* '^https?://([a-z0-9-]+\.)*lex\.uz(/|$)'",
        schema="knowledge",
    )
    op.drop_table("org_groups", schema="knowledge")

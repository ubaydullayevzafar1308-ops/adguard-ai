"""frontier.source and frontier.host index

Revision ID: 7b2c1f0d9e41
Revises: 001ae6ec7f6c
Create Date: 2026-12-02 16:00:00

"""
from alembic import op
import sqlalchemy as sa
import sqlmodel.sql.sqltypes


# revision identifiers, used by Alembic.
revision = '7b2c1f0d9e41'
down_revision = '001ae6ec7f6c'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'frontier',
        sa.Column('source', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=True),
    )
    op.create_index(op.f('ix_frontier_host'), 'frontier', ['host'], unique=False)
    op.execute(
        "UPDATE frontier SET source = CASE WHEN discovered_from_id IS NULL "
        "THEN 'seed' ELSE 'telegram' END"
    )


def downgrade():
    op.drop_index(op.f('ix_frontier_host'), table_name='frontier')
    op.drop_column('frontier', 'source')

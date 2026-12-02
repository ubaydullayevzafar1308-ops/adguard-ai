"""observation.ad_type, finding severity / group_key / placements

Revision ID: c4e8a2b7d913
Revises: 7b2c1f0d9e41
Create Date: 2026-12-02 17:00:00

"""
from alembic import op
import sqlalchemy as sa
import sqlmodel.sql.sqltypes
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'c4e8a2b7d913'
down_revision = '7b2c1f0d9e41'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('observation', sa.Column('ad_type', sqlmodel.sql.sqltypes.AutoString(length=32), nullable=True))
    op.create_index(op.f('ix_observation_ad_type'), 'observation', ['ad_type'], unique=False)
    op.add_column('finding', sa.Column('severity', sqlmodel.sql.sqltypes.AutoString(length=16), nullable=True))
    op.add_column('finding', sa.Column('group_key', sqlmodel.sql.sqltypes.AutoString(length=40), nullable=True))
    op.add_column(
        'finding',
        sa.Column('placements', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='[]'),
    )
    op.alter_column('finding', 'placements', server_default=None)
    op.create_index(op.f('ix_finding_group_key'), 'finding', ['group_key'], unique=True)
    op.create_index(op.f('ix_finding_rule_code'), 'finding', ['rule_code'], unique=False)


def downgrade():
    op.drop_index(op.f('ix_finding_rule_code'), table_name='finding')
    op.drop_index(op.f('ix_finding_group_key'), table_name='finding')
    op.drop_column('finding', 'placements')
    op.drop_column('finding', 'group_key')
    op.drop_column('finding', 'severity')
    op.drop_index(op.f('ix_observation_ad_type'), table_name='observation')
    op.drop_column('observation', 'ad_type')

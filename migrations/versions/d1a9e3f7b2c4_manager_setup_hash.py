"""manager account from APP_USERNAME / APP_PASSWORD

Revision ID: d1a9e3f7b2c4
Revises: cb4812fbd434
Create Date: 2026-12-30 23:40:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'd1a9e3f7b2c4'
down_revision = 'cb4812fbd434'
branch_labels = None
depends_on = None


def _has_column(table, column):
    return column in {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade():
    if not _has_column('users', 'setup_hash'):
        with op.batch_alter_table('users', schema=None) as batch_op:
            batch_op.add_column(sa.Column('setup_hash', sa.String(length=255), nullable=True))


def downgrade():
    if _has_column('users', 'setup_hash'):
        with op.batch_alter_table('users', schema=None) as batch_op:
            batch_op.drop_column('setup_hash')

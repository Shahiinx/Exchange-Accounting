"""office settings: name, local and valuation currency, timezone, phone code

Revision ID: e5b8c2a4f9d1
Revises: d1a9e3f7b2c4
Create Date: 2026-12-31 00:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'e5b8c2a4f9d1'
down_revision = 'd1a9e3f7b2c4'
branch_labels = None
depends_on = None


def upgrade():
    # الصف نفسه بينعمل عند التشغيل من متغيرات البيئة (app/office.py)، فالمكاتب الشغالة بتضل على قيمها
    if 'office_settings' not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            'office_settings',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('office_name', sa.String(length=120), nullable=False),
            sa.Column('local_currency', sa.String(length=10), nullable=False),
            sa.Column('base_currency', sa.String(length=10), nullable=False),
            sa.Column('timezone', sa.String(length=60), nullable=False),
            sa.Column('phone_country_code', sa.String(length=6), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint('id'),
        )


def downgrade():
    op.drop_table('office_settings')

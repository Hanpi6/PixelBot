"""phase 7: ah recent sold prices table

Revision ID: b1c2d3e4f5a6
Revises: 9f3a1c2d5b77
Create Date: 2026-12-22 00:20:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "b1c2d3e4f5a6"
down_revision = "9f3a1c2d5b77"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ah_recent_prices",
        sa.Column("key", sa.String(length=160), nullable=False),
        sa.Column("item_name", sa.String(length=160), nullable=False),
        sa.Column("price", sa.Float(), nullable=False),
        sa.Column("is_bin", sa.Boolean(), nullable=False),
        sa.Column("sold_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    with op.batch_alter_table("ah_recent_prices", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_ah_recent_prices_sold_at"), ["sold_at"], unique=False)


def downgrade() -> None:
    op.drop_table("ah_recent_prices")

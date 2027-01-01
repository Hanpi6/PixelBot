"""phase 18: group mute switch (/enable, /disable), bazaar weekly volume history

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-27 13:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "d4e5f6a7b8c9"
down_revision = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("group_configs", sa.Column("is_muted", sa.Boolean(), nullable=False, server_default=sa.false()))
    for name in ("buy_moving_week", "sell_moving_week"):
        op.add_column("bazaar_price_history", sa.Column(name, sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("bazaar_price_history") as batch:
        batch.drop_column("sell_moving_week")
        batch.drop_column("buy_moving_week")
    with op.batch_alter_table("group_configs") as batch:
        batch.drop_column("is_muted")

"""phase 6: item upgrade_costs and gemstone_slots columns for networth handlers

Revision ID: c2d3e4f5a6b7
Revises: b1c2d3e4f5a6
Create Date: 2026-12-22 01:05:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "c2d3e4f5a6b7"
down_revision = "b1c2d3e4f5a6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("items", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("upgrade_costs_json", sa.Text(), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("gemstone_slots_json", sa.Text(), nullable=False, server_default="")
        )


def downgrade() -> None:
    with op.batch_alter_table("items", schema=None) as batch_op:
        batch_op.drop_column("gemstone_slots_json")
        batch_op.drop_column("upgrade_costs_json")

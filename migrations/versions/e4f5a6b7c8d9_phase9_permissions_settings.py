"""phase 9: QQ/group permission metadata, system settings overrides, audit logs

Revision ID: e4f5a6b7c8d9
Revises: d3e4f5a6b7c8
Create Date: 2026-12-22 01:45:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "e4f5a6b7c8d9"
down_revision = "d3e4f5a6b7c8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("qq_users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("is_whitelisted", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column("nickname", sa.String(length=128), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("note", sa.String(length=255), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("last_active_at", sa.DateTime(), nullable=True))

    with op.batch_alter_table("group_configs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("group_name", sa.String(length=128), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("note", sa.String(length=255), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("last_active_at", sa.DateTime(), nullable=True))

    op.create_table(
        "system_settings",
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("value", sa.Text(), nullable=False, server_default=""),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("key"),
    )

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("role", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("action", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("target", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("detail", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("audit_logs", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_audit_logs_username"), ["username"], unique=False)
        batch_op.create_index(batch_op.f("ix_audit_logs_action"), ["action"], unique=False)
        batch_op.create_index(batch_op.f("ix_audit_logs_created_at"), ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_table("audit_logs")
    op.drop_table("system_settings")
    with op.batch_alter_table("group_configs", schema=None) as batch_op:
        batch_op.drop_column("last_active_at")
        batch_op.drop_column("note")
        batch_op.drop_column("group_name")
    with op.batch_alter_table("qq_users", schema=None) as batch_op:
        batch_op.drop_column("last_active_at")
        batch_op.drop_column("note")
        batch_op.drop_column("nickname")
        batch_op.drop_column("is_whitelisted")

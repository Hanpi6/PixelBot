"""phase 15: public site accounts, sessions, ip blocks, access logs

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-12-26 12:00:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "c3d4e5f6a7b8"
down_revision = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None


def _s(name: str, n: int) -> sa.Column:
    return sa.Column(name, sa.String(length=n), nullable=False, server_default="")


def upgrade() -> None:
    op.create_table(
        "web_users",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("username", sa.String(length=32), nullable=False),
        sa.Column("username_key", sa.String(length=32), nullable=False),
        sa.Column("password_hash", sa.String(length=128), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        _s("suspend_reason", 255),
        sa.Column("qq_id", sa.String(length=32), nullable=True),
        sa.Column("qq_linked_at", sa.DateTime(), nullable=True),
        _s("note", 255),
        _s("register_ip", 45),
        sa.Column("last_login_at", sa.DateTime(), nullable=True),
        _s("last_login_ip", 45),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_web_users_username_key", "web_users", ["username_key"], unique=True)
    op.create_index("ix_web_users_qq_id", "web_users", ["qq_id"], unique=True)
    op.create_index("ix_web_users_register_ip", "web_users", ["register_ip"])
    op.create_index("ix_web_users_created_at", "web_users", ["created_at"])

    op.create_table(
        "web_sessions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        _s("ip", 45),
        _s("user_agent", 255),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_web_sessions_token_hash", "web_sessions", ["token_hash"], unique=True)
    op.create_index("ix_web_sessions_account_id", "web_sessions", ["account_id"])
    op.create_index("ix_web_sessions_expires_at", "web_sessions", ["expires_at"])

    op.create_table(
        "qq_link_codes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        _s("ip", 45),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_qq_link_codes_token_hash", "qq_link_codes", ["token_hash"], unique=True)
    op.create_index("ix_qq_link_codes_user_id", "qq_link_codes", ["user_id"])

    op.create_table(
        "ip_blocks",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("network", sa.String(length=64), nullable=False),
        _s("reason", 255),
        sa.Column("source", sa.String(length=8), nullable=False, server_default="manual"),
        _s("created_by", 64),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_ip_blocks_network", "ip_blocks", ["network"], unique=True)

    op.create_table(
        "access_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("actor", sa.String(length=8), nullable=False, server_default="guest"),
        sa.Column("account_id", sa.Integer(), nullable=True),
        _s("username", 64),
        sa.Column("session_id", sa.Integer(), nullable=True),
        _s("ip", 45),
        _s("device", 64),
        _s("user_agent", 255),
        _s("method", 8),
        _s("path", 200),
        sa.Column("status", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
    )
    for col in ("created_at", "username", "ip"):
        op.create_index(f"ix_access_logs_{col}", "access_logs", [col])

    op.add_column("audit_logs", sa.Column("actor", sa.String(length=8), nullable=False, server_default="admin"))
    op.add_column("audit_logs", sa.Column("account_id", sa.Integer(), nullable=True))
    op.add_column("audit_logs", _s("ip", 45))
    op.add_column("audit_logs", _s("device", 64))
    op.create_index("ix_audit_logs_ip", "audit_logs", ["ip"])


def downgrade() -> None:
    op.drop_index("ix_audit_logs_ip", table_name="audit_logs")
    with op.batch_alter_table("audit_logs") as batch:
        for col in ("device", "ip", "account_id", "actor"):
            batch.drop_column(col)
    for table in ("access_logs", "ip_blocks", "qq_link_codes", "web_sessions", "web_users"):
        op.drop_table(table)

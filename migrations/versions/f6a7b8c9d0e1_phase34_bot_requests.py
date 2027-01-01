"""phase 34: friend and group requests, per-group join review and welcome

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-12-29 12:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "f6a7b8c9d0e1"
down_revision = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 2026-12-29 部署中断，网站先建好了 bot_requests，所以每一步都先看有没有
    db = sa.inspect(op.get_bind())
    if not db.has_table("bot_requests"):
        op.create_table(
            "bot_requests",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("kind", sa.String(16), nullable=False),
            sa.Column("qq", sa.String(32), nullable=False, server_default=""),
            sa.Column("nickname", sa.String(128), nullable=False, server_default=""),
            sa.Column("group_id", sa.String(32), nullable=False, server_default=""),
            sa.Column("group_name", sa.String(128), nullable=False, server_default=""),
            sa.Column("comment", sa.String(500), nullable=False, server_default=""),
            sa.Column("flag", sa.String(255), nullable=False, server_default=""),
            sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
            sa.Column("error", sa.String(500), nullable=False, server_default=""),
            sa.Column("handled_by", sa.String(64), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("handled_at", sa.DateTime(), nullable=True),
        )
    if "ix_bot_requests_status" not in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes("bot_requests")}:
        op.create_index("ix_bot_requests_status", "bot_requests", ["status"])
    columns = {c["name"] for c in db.get_columns("group_configs")}
    if "join_review" not in columns:
        op.add_column("group_configs", sa.Column("join_review", sa.Boolean(), nullable=False, server_default=sa.false()))
    if "welcome" not in columns:
        op.add_column("group_configs", sa.Column("welcome", sa.String(500), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("group_configs") as batch:
        batch.drop_column("welcome")
        batch.drop_column("join_review")
    op.drop_table("bot_requests")

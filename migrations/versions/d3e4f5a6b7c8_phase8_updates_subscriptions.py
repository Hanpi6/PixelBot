"""phase 8: update events, fetch logs, subscription metadata, notification priority

Revision ID: d3e4f5a6b7c8
Revises: c2d3e4f5a6b7
Create Date: 2026-12-22 01:30:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "d3e4f5a6b7c8"
down_revision = "c2d3e4f5a6b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("subscriptions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("owner_qq", sa.String(length=32), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("config_json", sa.Text(), nullable=False, server_default="{}"))
        batch_op.add_column(sa.Column("last_event_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("last_error", sa.Text(), nullable=False, server_default=""))

    with op.batch_alter_table("notification_logs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("priority", sa.String(length=16), nullable=False, server_default="normal"))

    op.create_table(
        "update_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("ref_id", sa.String(length=256), nullable=False),
        sa.Column("event_key", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("title", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("raw_content", sa.Text(), nullable=False, server_default=""),
        sa.Column("url", sa.String(length=600), nullable=False, server_default=""),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("details_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source", "ref_id", "event_key", name="uq_update_event"),
    )
    with op.batch_alter_table("update_events", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_update_events_source"), ["source"], unique=False)
        batch_op.create_index(batch_op.f("ix_update_events_ref_id"), ["ref_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_update_events_event_key"), ["event_key"], unique=False)

    op.create_table(
        "update_fetch_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("subscription_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("ref_id", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("checked_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="ok"),
        sa.Column("fetched_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("new_events", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("update_fetch_logs", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_update_fetch_logs_subscription_id"), ["subscription_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_update_fetch_logs_checked_at"), ["checked_at"], unique=False)


def downgrade() -> None:
    op.drop_table("update_fetch_logs")
    op.drop_table("update_events")
    with op.batch_alter_table("notification_logs", schema=None) as batch_op:
        batch_op.drop_column("priority")
    with op.batch_alter_table("subscriptions", schema=None) as batch_op:
        batch_op.drop_column("last_error")
        batch_op.drop_column("last_event_at")
        batch_op.drop_column("config_json")
        batch_op.drop_column("owner_qq")

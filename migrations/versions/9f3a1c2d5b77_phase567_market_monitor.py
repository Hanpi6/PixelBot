"""phase 5-7: skyblock snapshots, networth history, market history, monitoring, item db

Revision ID: 9f3a1c2d5b77
Revises: 7c0ccfea2b0a
Create Date: 2026-12-21 22:00:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "9f3a1c2d5b77"
down_revision = "7c0ccfea2b0a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ---- monitor_rules: add runtime state columns ----
    with op.batch_alter_table("monitor_rules", schema=None) as batch_op:
        batch_op.add_column(sa.Column("owner_qq", sa.String(length=32), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("note", sa.String(length=255), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("last_checked_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("last_value", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("last_status", sa.String(length=32), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("last_error", sa.Text(), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("fail_count", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("trigger_count", sa.Integer(), nullable=False, server_default="0"))

    # ---- notification_logs: retry/dedupe columns + unique constraint ----
    with op.batch_alter_table("notification_logs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("sent_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("next_retry_at", sa.DateTime(), nullable=True))
        batch_op.create_unique_constraint(
            "uq_notification_target", ["event_id", "target_type", "target_id"]
        )

    op.create_table(
        "monitor_events",
        sa.Column("rule_id", sa.Integer(), nullable=False),
        sa.Column("checked_at", sa.DateTime(), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("triggered", sa.Boolean(), nullable=False),
        sa.Column("notified", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("monitor_events", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_monitor_events_rule_id"), ["rule_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_monitor_events_checked_at"), ["checked_at"], unique=False)

    op.create_table(
        "kv_cache",
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.Column("value", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )

    op.create_table(
        "player_snapshots",
        sa.Column("uuid", sa.String(length=36), nullable=False),
        sa.Column("profile_id", sa.String(length=36), nullable=False),
        sa.Column("profile_name", sa.String(length=64), nullable=False),
        sa.Column("sb_level", sa.Float(), nullable=True),
        sa.Column("coin_purse", sa.Float(), nullable=True),
        sa.Column("data_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("player_snapshots", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_player_snapshots_uuid"), ["uuid"], unique=False)
        batch_op.create_index(batch_op.f("ix_player_snapshots_profile_id"), ["profile_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_player_snapshots_created_at"), ["created_at"], unique=False)

    op.create_table(
        "networth_history",
        sa.Column("uuid", sa.String(length=36), nullable=False),
        sa.Column("profile_id", sa.String(length=36), nullable=False),
        sa.Column("profile_name", sa.String(length=64), nullable=False),
        sa.Column("total", sa.Float(), nullable=False),
        sa.Column("tradable_total", sa.Float(), nullable=False),
        sa.Column("soulbound_total", sa.Float(), nullable=False),
        sa.Column("coin_purse", sa.Float(), nullable=False),
        sa.Column("unpriced_count", sa.Integer(), nullable=False),
        sa.Column("details_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("networth_history", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_networth_history_uuid"), ["uuid"], unique=False)
        batch_op.create_index(batch_op.f("ix_networth_history_profile_id"), ["profile_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_networth_history_created_at"), ["created_at"], unique=False)

    op.create_table(
        "coop_networth_history",
        sa.Column("profile_id", sa.String(length=36), nullable=False),
        sa.Column("profile_name", sa.String(length=64), nullable=False),
        sa.Column("coop_total", sa.Float(), nullable=False),
        sa.Column("members_total", sa.Float(), nullable=False),
        sa.Column("shared_total", sa.Float(), nullable=False),
        sa.Column("bank", sa.Float(), nullable=False),
        sa.Column("member_count", sa.Integer(), nullable=False),
        sa.Column("missing_members", sa.Text(), nullable=False),
        sa.Column("details_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("coop_networth_history", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_coop_networth_history_profile_id"), ["profile_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_coop_networth_history_created_at"), ["created_at"], unique=False)

    op.create_table(
        "bazaar_price_history",
        sa.Column("product_id", sa.String(length=96), nullable=False),
        sa.Column("buy_price", sa.Float(), nullable=True),
        sa.Column("sell_price", sa.Float(), nullable=True),
        sa.Column("buy_volume", sa.Float(), nullable=True),
        sa.Column("sell_volume", sa.Float(), nullable=True),
        sa.Column("buy_orders", sa.Integer(), nullable=True),
        sa.Column("sell_orders", sa.Integer(), nullable=True),
        sa.Column("sampled_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("bazaar_price_history", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_bazaar_price_history_product_id"), ["product_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_bazaar_price_history_sampled_at"), ["sampled_at"], unique=False)

    op.create_table(
        "ah_price_history",
        sa.Column("item_id", sa.String(length=160), nullable=False),
        sa.Column("item_name", sa.String(length=160), nullable=False),
        sa.Column("lowest_bin", sa.Float(), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("ah_price_history", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_ah_price_history_item_id"), ["item_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_ah_price_history_recorded_at"), ["recorded_at"], unique=False)

    op.create_table(
        "ah_price_index",
        sa.Column("item_id", sa.String(length=160), nullable=False),
        sa.Column("item_name", sa.String(length=160), nullable=False),
        sa.Column("lowest_bin", sa.Float(), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("item_id"),
    )

    op.create_table(
        "items",
        sa.Column("id", sa.String(length=160), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("tier", sa.String(length=32), nullable=True),
        sa.Column("category", sa.String(length=64), nullable=True),
        sa.Column("material", sa.String(length=64), nullable=True),
        sa.Column("npc_sell_price", sa.Float(), nullable=True),
        sa.Column("can_auction", sa.Boolean(), nullable=True),
        sa.Column("can_trade", sa.Boolean(), nullable=True),
        sa.Column("soulbound", sa.Boolean(), nullable=True),
        sa.Column("stats_json", sa.Text(), nullable=False),
        sa.Column("recipes_json", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("items", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_items_name"), ["name"], unique=False)

    op.create_table(
        "task_run_logs",
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("task_run_logs", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_task_run_logs_job_id"), ["job_id"], unique=False)


def downgrade() -> None:
    op.drop_table("task_run_logs")
    op.drop_table("items")
    op.drop_table("ah_price_index")
    op.drop_table("ah_price_history")
    op.drop_table("bazaar_price_history")
    op.drop_table("coop_networth_history")
    op.drop_table("networth_history")
    op.drop_table("player_snapshots")
    op.drop_table("kv_cache")
    op.drop_table("monitor_events")
    with op.batch_alter_table("notification_logs", schema=None) as batch_op:
        batch_op.drop_constraint("uq_notification_target", type_="unique")
        batch_op.drop_column("next_retry_at")
        batch_op.drop_column("sent_at")
    with op.batch_alter_table("monitor_rules", schema=None) as batch_op:
        batch_op.drop_column("trigger_count")
        batch_op.drop_column("fail_count")
        batch_op.drop_column("last_error")
        batch_op.drop_column("last_status")
        batch_op.drop_column("last_value")
        batch_op.drop_column("last_checked_at")
        batch_op.drop_column("note")
        batch_op.drop_column("owner_qq")

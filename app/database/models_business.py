"""业务数据模型：玩家绑定、监控、订阅、通知、历史记录、缓存。

注意：时间字段统一使用 naive UTC（见 app.core.timeutil.utcnow）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.database.models import IDMixin, TimestampMixin


class PlayerBinding(Base, IDMixin, TimestampMixin):
    """QQ 用户与 Minecraft 玩家的绑定关系。"""

    __tablename__ = "player_bindings"

    qq_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    minecraft_uuid: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    minecraft_name: Mapped[str] = mapped_column(String(32), nullable=False)
    is_default: Mapped[bool] = mapped_column(default=False, nullable=False)


class MonitorRule(Base, IDMixin, TimestampMixin):
    """价格监控规则（AH / Bazaar 通用，永久保存）。"""

    __tablename__ = "monitor_rules"

    monitor_type: Mapped[str] = mapped_column(String(16), nullable=False)  # "ah" / "bazaar"
    item_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    item_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    condition: Mapped[str] = mapped_column(String(16), nullable=False)  # above/below/range
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    threshold_max: Mapped[float | None] = mapped_column(Float, nullable=True)
    extra_filters: Mapped[str] = mapped_column(Text, default="{}", nullable=False)  # JSON
    is_paused: Mapped[bool] = mapped_column(default=False, nullable=False)
    check_interval: Mapped[int] = mapped_column(Integer, default=900, nullable=False)  # 秒
    cooldown: Mapped[int] = mapped_column(Integer, default=3600, nullable=False)  # 秒
    last_triggered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 运行状态（Phase 7 新增）
    owner_qq: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_status: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    fail_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    trigger_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class MonitorTarget(Base, IDMixin, TimestampMixin):
    """监控规则的推送目标（可多个）。"""

    __tablename__ = "monitor_targets"

    rule_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)  # "private" / "group"
    target_id: Mapped[str] = mapped_column(String(32), nullable=False)


class MonitorEvent(Base, IDMixin, TimestampMixin):
    """监控触发/检查历史。"""

    __tablename__ = "monitor_events"

    rule_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    triggered: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="ok", nullable=False)
    message: Mapped[str] = mapped_column(Text, default="", nullable=False)


class Subscription(Base, IDMixin, TimestampMixin):
    """通用订阅（Hypixel 更新 / Minecraft / Modrinth / GitHub）。"""

    __tablename__ = "subscriptions"

    source: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    ref_id: Mapped[str] = mapped_column(String(256), index=True, nullable=False)
    ref_name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    events: Mapped[str] = mapped_column(String(256), default="", nullable=False)  # 逗号分隔事件类型
    is_paused: Mapped[bool] = mapped_column(default=False, nullable=False)
    owner_qq: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    last_content: Mapped[str] = mapped_column(Text, default="", nullable=False)


class SubscriptionTarget(Base, IDMixin, TimestampMixin):
    """订阅的推送目标。"""

    __tablename__ = "subscription_targets"

    subscription_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)
    target_id: Mapped[str] = mapped_column(String(32), nullable=False)


class NotificationLog(Base, IDMixin, TimestampMixin):
    """通知记录（含事件 ID 去重与失败重试）。"""

    __tablename__ = "notification_logs"
    __table_args__ = (
        UniqueConstraint("event_id", "target_type", "target_id", name="uq_notification_target"),
    )

    event_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)
    target_id: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    # pending / sent / failed
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    priority: Mapped[str] = mapped_column(String(16), default="normal", nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


# ============================================================
# 缓存 / 快照 / 历史
# ============================================================


class KVCache(Base):
    """持久化 KV 缓存：value 为 zlib 压缩后的原始字节。"""

    __tablename__ = "kv_cache"

    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    value: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class PlayerSnapshot(Base, IDMixin):
    """SkyBlock 玩家查询快照（历史记录）。"""

    __tablename__ = "player_snapshots"

    uuid: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    profile_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    profile_name: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    sb_level: Mapped[float | None] = mapped_column(Float, nullable=True)
    coin_purse: Mapped[float | None] = mapped_column(Float, nullable=True)
    data_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)


class NetworthHistory(Base, IDMixin):
    """个人 Networth 历史。"""

    __tablename__ = "networth_history"

    uuid: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    profile_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    profile_name: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    total: Mapped[float] = mapped_column(Float, nullable=False)
    tradable_total: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    soulbound_total: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    coin_purse: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    unpriced_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    details_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)


class CoopNetworthHistory(Base, IDMixin):
    """Coop 存档 Networth 历史。"""

    __tablename__ = "coop_networth_history"

    profile_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    profile_name: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    coop_total: Mapped[float] = mapped_column(Float, nullable=False)
    members_total: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    shared_total: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    bank: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    member_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    missing_members: Mapped[str] = mapped_column(Text, default="", nullable=False)
    details_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)


class BazaarPriceHistory(Base, IDMixin):
    """Bazaar 全量采样历史（用于价格走势、涨跌幅排行）。"""

    __tablename__ = "bazaar_price_history"

    product_id: Mapped[str] = mapped_column(String(96), index=True, nullable=False)
    buy_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    sell_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    buy_volume: Mapped[float | None] = mapped_column(Float, nullable=True)
    sell_volume: Mapped[float | None] = mapped_column(Float, nullable=True)
    buy_orders: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sell_orders: Mapped[int | None] = mapped_column(Integer, nullable=True)
    buy_moving_week: Mapped[float | None] = mapped_column(Float, nullable=True)  # 官方的一周买入量，用来推算一日量
    sell_moving_week: Mapped[float | None] = mapped_column(Float, nullable=True)
    sampled_at: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)


class AhPriceHistory(Base, IDMixin):
    """AH 物品价格历史（Lowest BIN 采样）。"""

    __tablename__ = "ah_price_history"

    item_id: Mapped[str] = mapped_column(String(160), index=True, nullable=False)
    item_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    lowest_bin: Mapped[float] = mapped_column(Float, nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)


class AhPriceIndex(Base):
    """AH 价格索引：item_id → 已知最低 BIN（由搜索/显式刷新累积）。"""

    __tablename__ = "ah_price_index"

    item_id: Mapped[str] = mapped_column(String(160), primary_key=True)
    item_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    lowest_bin: Mapped[float] = mapped_column(Float, nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class Item(Base):
    """SkyBlock 物品数据库（来自 Hypixel /v2/resources/skyblock/items，定期同步）。"""

    __tablename__ = "items"

    id: Mapped[str] = mapped_column(String(160), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), default="", nullable=False, index=True)
    tier: Mapped[str | None] = mapped_column(String(32), nullable=True)
    category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    material: Mapped[str | None] = mapped_column(String(64), nullable=True)
    npc_sell_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    can_auction: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    can_trade: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    soulbound: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    stats_json: Mapped[str] = mapped_column(Text, default="", nullable=False)
    recipes_json: Mapped[str] = mapped_column(Text, default="", nullable=False)
    upgrade_costs_json: Mapped[str] = mapped_column(Text, default="", nullable=False)
    gemstone_slots_json: Mapped[str] = mapped_column(Text, default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class AhRecentPrice(Base):
    """AH 近期成交价（来自 /skyblock/auctions_ended，仅 BIN 成交，约 130KB/次）。"""

    __tablename__ = "ah_recent_prices"

    key: Mapped[str] = mapped_column(String(160), primary_key=True)  # item_id 或 PET:TYPE:TIER:LEVEL
    item_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    is_bin: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sold_at: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class TaskRunLog(Base, IDMixin):
    """后台任务执行历史。"""

    __tablename__ = "task_run_logs"

    job_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="ok", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)


class UpdateEvent(Base):
    """更新事件历史（源原文 + 中文摘要 + 链接，按 source/ref/event_key 去重）。"""

    __tablename__ = "update_events"
    __table_args__ = (
        UniqueConstraint("source", "ref_id", "event_key", name="uq_update_event"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    ref_id: Mapped[str] = mapped_column(String(256), index=True, nullable=False)
    event_key: Mapped[str] = mapped_column(String(200), index=True, nullable=False)
    category: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    raw_content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    url: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    details_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class UpdateFetchLog(Base, IDMixin):
    """订阅抓取检查日志。"""

    __tablename__ = "update_fetch_logs"

    subscription_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    ref_id: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="ok", nullable=False)
    fetched_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    new_events: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)

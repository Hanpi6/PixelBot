"""所有 ORM 模型聚合导入点。

导入本模块即可注册全部模型到 Base.metadata，
供 init_db() 和 Alembic 使用。新增模型时在此追加导入。
"""

from __future__ import annotations

from app.database.models_business import (
    AhPriceHistory,
    AhPriceIndex,
    AhRecentPrice,
    BazaarPriceHistory,
    CoopNetworthHistory,
    Item,
    KVCache,
    MonitorEvent,
    MonitorRule,
    MonitorTarget,
    NetworthHistory,
    NotificationLog,
    PlayerBinding,
    PlayerSnapshot,
    Subscription,
    SubscriptionTarget,
    UpdateEvent,
    UpdateFetchLog,
    TaskRunLog,
)
from app.database.models_ops import (
    BotRequest,
    BotRuntime,
    CommandConfig,
    CustomCommand,
    JobOverride,
    MayorNotifySubscription,
    OutputTemplate,
    TaskRequest,
)
from app.database.models_auth import AdminUser, AuditLog, GroupConfig, QQUser, SystemSetting, UserRole
from app.database.models_web import AccessLog, IpBlock, QQLinkCode, WebSession, WebUser

__all__ = [
    "BotRequest",
    "AdminUser",
    "GroupConfig",
    "QQUser",
    "SystemSetting",
    "AuditLog",
    "UserRole",
    "KVCache",
    "Item",
    "PlayerBinding",
    "PlayerSnapshot",
    "NetworthHistory",
    "CoopNetworthHistory",
    "BazaarPriceHistory",
    "AhPriceHistory",
    "AhPriceIndex",
    "AhRecentPrice",
    "MonitorRule",
    "MonitorTarget",
    "MonitorEvent",
    "NotificationLog",
    "Subscription",
    "SubscriptionTarget",
    "UpdateEvent",
    "UpdateFetchLog",
    "TaskRunLog",
    "CustomCommand",
    "TaskRequest",
    "BotRuntime",
    "JobOverride",
    "CommandConfig",
    "OutputTemplate",
    "MayorNotifySubscription",
    "WebUser",
    "WebSession",
    "QQLinkCode",
    "IpBlock",
    "AccessLog",
]

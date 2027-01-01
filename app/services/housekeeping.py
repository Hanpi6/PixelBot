"""例行清理：删除已过期缓存与超过保留期的运行记录，防止数据库无限增长。

- kv_cache：过期条目（原先只有再次读取同一 key 时才会删除）
- task_run_logs：保留 14 天
- 监控检查、订阅抓取的记录、好友和加群申请、后台下达的操作：保留 90 天
- 访问记录、操作记录：按后台设置的天数保留；过期的登录会话和 IP 封禁一并清理
- bazaar_price_history：仅当 BAZAAR_HISTORY_KEEP_DAYS > 0 时清理（默认 0 = 永久保留）
- 玩家快照、个人和合作总资产历史：按 PLAYER_HISTORY_KEEP_DAYS 保留（默认 90 天，0 = 永久保留）
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select

import app.database as db
from app.core import persistent_cache as pc
from app.core.config.settings import settings
from app.core.timeutil import utcnow
from app.database.models_auth import AuditLog
from app.database.models_business import BazaarPriceHistory, CoopNetworthHistory, MonitorEvent, NetworthHistory, PlayerSnapshot, TaskRunLog, UpdateEvent, UpdateFetchLog
from app.database.models_ops import BotRequest, TaskRequest
from app.database.models_web import AccessLog
from app.services import web_guard, web_sessions
from app.services.subscriptions import LIVE

TASK_LOG_KEEP_DAYS = 14
CHECK_LOG_KEEP_DAYS = 90
_BATCH = 5000


async def _delete_older_than(model: Any, column: Any, days: int, *only: Any) -> int:
    """分批删除，避免长时间占用 SQLite 写锁而影响另一个进程。"""
    cutoff = utcnow() - timedelta(days=days)
    total = 0
    while True:
        async with db.async_session_factory() as session:
            ids = select(model.id).where(column < cutoff, *only).limit(_BATCH)
            result = await session.execute(delete(model).where(model.id.in_(ids)))
            await session.commit()
        deleted = int(result.rowcount or 0)
        total += deleted
        if deleted < _BATCH:
            return total
        await asyncio.sleep(0.05)


async def run() -> dict[str, int]:
    out = {
        "cache_expired": await pc.cleanup_expired(),
        "task_logs": await _delete_older_than(
            TaskRunLog, TaskRunLog.started_at, TASK_LOG_KEEP_DAYS
        ),
    }
    for name, column in (("monitor_events", MonitorEvent.checked_at), ("fetch_logs", UpdateFetchLog.checked_at), ("task_requests", TaskRequest.created_at)):
        out[name] = await _delete_older_than(column.class_, column, CHECK_LOG_KEEP_DAYS)
    out["bot_requests"] = await _delete_older_than(BotRequest, BotRequest.created_at, CHECK_LOG_KEEP_DAYS, BotRequest.status != "expected")
    # 上下线和锻造记录很多，只留一个月；其他更新要用来去重，不能删
    out["player_events"] = await _delete_older_than(UpdateEvent, UpdateEvent.created_at, 30, UpdateEvent.source.in_(LIVE))
    out["access_logs"] = await _delete_older_than(AccessLog, AccessLog.created_at, settings.access_log_keep_days)
    out["audit_logs"] = await _delete_older_than(AuditLog, AuditLog.created_at, settings.audit_log_keep_days)
    out["sessions"] = await web_sessions.purge_expired()
    out["ip_blocks"] = await web_guard.purge_expired_blocks()
    if settings.bazaar_history_keep_days > 0:
        out["bazaar_history"] = await _delete_older_than(
            BazaarPriceHistory, BazaarPriceHistory.sampled_at, settings.bazaar_history_keep_days
        )
    if settings.player_history_keep_days > 0:
        for model in (PlayerSnapshot, NetworthHistory, CoopNetworthHistory):
            out[model.__tablename__] = await _delete_older_than(model, model.created_at, settings.player_history_keep_days)
    return out

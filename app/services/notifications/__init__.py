"""统一通知中心。

所有自动推送（价格监控提醒、后续更新订阅）统一经此发送：
- 事件 ID + 目标 去重（NotificationLog 唯一约束，重启后不会重复推送）
- 失败记录并指数退避重试（由调度器定期调用 retry_failed）
- 多目标（QQ 私聊 / QQ 群）
- 推送历史落库，供后台与 QQ 指令查询
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable

import structlog
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError

import app.database as db
from app.core.timeutil import utcnow
from app.database.models_business import NotificationLog

logger = structlog.get_logger("notifications")

# send() 正在投递的 pending 记录在此期间不会被重试任务捡走，避免重复推送；进程崩溃后到期自动补发
_DELIVERY_LEASE = timedelta(minutes=2)
_MAX_RETRY = 3
_OFFLINE_LIMIT = timedelta(hours=24)  # 平台没有连接时，推送最多保留这么久

SenderFunc = Callable[[str, str], Awaitable[Any]]


class Notifier:
    """通知发送器。发送函数由 Bot 进程启动时注入（QQ 私聊 / 群聊）。"""

    def __init__(self) -> None:
        self._senders: dict[str, SenderFunc] = {}
        self.reachable: Callable[[str], bool] = lambda _target_id: True  # 目标所属的平台有没有连接，由机器人设置
        self._lock = asyncio.Lock()

    def register_sender(self, target_type: str, sender: SenderFunc) -> None:
        self._senders[target_type] = sender
        logger.info("notifier_sender_registered", target_type=target_type)

    @staticmethod
    async def _is_banned(target_type: str, target_id: str) -> bool:
        """被封禁的 QQ、停用或静音的群不会收到推送。"""
        from app.services import permissions

        if target_type == "group":
            return await permissions.push_blocked(target_id)
        return target_type == "private" and await permissions.is_banned(target_id)

    async def _deliver(self, target_type: str, target_id: str, content: str) -> tuple[bool, str]:
        sender = self._senders.get(target_type)
        if sender is None:
            return False, f"未注册发送器：{target_type}"
        try:
            result = await sender(str(target_id), content)
            if result is False:
                return False, "发送器返回失败"
            return True, ""
        except Exception as e:  # noqa: BLE001
            logger.error(
                "notification_exception",
                target_type=target_type,
                target_id=target_id,
                error=repr(e),
            )
            return False, repr(e)

    @staticmethod
    async def _claim(session: Any, row_id: int, *, any_status: bool = False) -> bool:
        """占用一条记录，占用到的才可以发送。没有写回结果就崩溃时，两分钟后会再发一次。

        any_status：失败后还没到重试时间的、以前发过的也可以（直接发送时使用）。
        """
        log, now = NotificationLog, utcnow()
        due = or_(log.next_retry_at.is_(None), log.next_retry_at <= now)
        free = or_(log.status != "pending", due) if any_status else and_(log.status.in_(("pending", "failed")), due)
        done = await session.execute(update(log).where(log.id == row_id, free).values(status="pending", next_retry_at=now + _DELIVERY_LEASE))
        await session.commit()
        return bool(done.rowcount)

    async def send(
        self,
        event_id: str,
        target_type: str,
        target_id: str,
        content: str,
        *,
        priority: str = "normal",
        force: bool = False,
    ) -> bool:
        """发送通知（带去重与失败落库；force=True 允许手动重新推送），返回是否成功。

        网站进程不能发送，平台也可能没有连接，这时只排队，由机器人稍后发出。
        """
        target_id = str(target_id)
        if target_type not in self._senders or not self.reachable(target_id):
            return await self.enqueue(event_id, target_type, target_id, content, priority=priority, force=force)
        if await self._is_banned(target_type, target_id):
            return False
        row_id: int | None = None
        async with self._lock:
            async with db.async_session_factory() as session:
                row = (
                    await session.execute(
                        select(NotificationLog).where(
                            NotificationLog.event_id == event_id,
                            NotificationLog.target_type == target_type,
                            NotificationLog.target_id == target_id,
                        )
                    )
                ).scalar_one_or_none()
                if row is not None and row.status == "sent" and not force:
                    logger.info("notification_deduped", event_id=event_id, target_id=target_id)
                    return True
                if row is None:
                    row = NotificationLog(
                        event_id=event_id,
                        target_type=target_type,
                        target_id=target_id,
                        content=content,
                        status="pending",
                        retry_count=0,
                        next_retry_at=utcnow() + _DELIVERY_LEASE,
                        priority=priority,
                    )
                    session.add(row)
                    try:
                        await session.commit()
                    except IntegrityError:
                        await session.rollback()
                        row = (
                            await session.execute(
                                select(NotificationLog).where(
                                    NotificationLog.event_id == event_id,
                                    NotificationLog.target_type == target_type,
                                    NotificationLog.target_id == target_id,
                                )
                            )
                        ).scalar_one()
                        if row.status == "sent" and not force or not await self._claim(session, row.id):
                            return True
                else:
                    row_id = row.id
                    if not await self._claim(session, row_id, any_status=True):
                        return True  # 另一边正在发送
                    row = await session.get(NotificationLog, row_id, populate_existing=True)
                    row.content = content
                    row.priority = priority
                    if force:
                        row.error = ""
                        row.retry_count = 0
                    await session.commit()
                row_id = row.id

        ok, err = await self._deliver(target_type, target_id, content)
        async with db.async_session_factory() as session:
            row = await session.get(NotificationLog, row_id)
            if row is None:
                return ok
            now = utcnow()
            if ok:
                row.status = "sent"
                row.error = ""
                row.sent_at = now
                row.next_retry_at = None
            else:
                row.status = "failed"
                row.error = err[:500]
                row.retry_count = int(row.retry_count or 0) + 1
                row.next_retry_at = now + timedelta(seconds=60 * (2 ** min(row.retry_count, 5)))
            await session.commit()
        if ok:
            logger.info("notification_sent", event_id=event_id, target_id=target_id)
        else:
            logger.warning(
                "notification_failed", event_id=event_id, target_id=target_id, error=err
            )
        return ok

    async def retry_failed(self, limit: int = 20, max_retry: int = _MAX_RETRY) -> dict[str, int]:
        """发送排队的和重试失败的通知（指数退避，最多 max_retry 次）。平台没有连接时保留，不计次数。"""
        now = utcnow()
        async with db.async_session_factory() as session:
            rows = (
                await session.execute(
                    select(NotificationLog.id, NotificationLog.target_id, NotificationLog.next_retry_at, NotificationLog.created_at)
                    # 条件必须写在 SQL 里：否则重试耗尽的旧记录会占满 LIMIT，新通知永远轮不到
                    .where(
                        or_(
                            NotificationLog.status == "pending",
                            and_(
                                NotificationLog.status == "failed",
                                func.coalesce(NotificationLog.retry_count, 0) < max_retry,
                            ),
                        ),
                        or_(
                            NotificationLog.next_retry_at.is_(None),
                            NotificationLog.next_retry_at <= now,
                        ),
                    )
                    .order_by(NotificationLog.created_at.asc())
                    .limit(2000)
                )
            ).all()
            waiting = [r for r in rows if not self.reachable(r.target_id)]
            expired = [r.id for r in waiting if now - (r.next_retry_at or r.created_at) > _OFFLINE_LIMIT]
            for i in range(0, len(expired), 500):
                await session.execute(
                    update(NotificationLog).where(NotificationLog.id.in_(expired[i : i + 500])).values(status="failed", retry_count=max_retry, error="平台超过 24 小时没有连接，没有发送")
                )
            if expired:
                await session.commit()
            skip = {r.id for r in waiting}
            due_ids = [r.id for r in rows if r.id not in skip][:limit]
        retried = 0
        succeeded = 0
        for rid in due_ids:
            async with db.async_session_factory() as session:
                if not await self._claim(session, rid):
                    continue
                row = await session.get(NotificationLog, rid)
                if row is None:
                    continue
                target_type, target_id, content = row.target_type, row.target_id, row.content
            retried += 1
            blocked = await self._is_banned(target_type, target_id)  # 排队期间群可能停用或静音了
            ok, err = (False, "目标已停用、静音或在黑名单") if blocked else await self._deliver(target_type, target_id, content)
            async with db.async_session_factory() as session:
                row = await session.get(NotificationLog, rid)
                if row is None:
                    continue
                if ok:
                    row.status = "sent"
                    row.sent_at = utcnow()
                    row.error = ""
                    row.next_retry_at = None
                    succeeded += 1
                else:
                    row.status = "failed"
                    row.retry_count = max_retry if blocked else int(row.retry_count or 0) + 1
                    row.error = err[:500]
                    row.next_retry_at = utcnow() + timedelta(
                        seconds=60 * (2 ** min(row.retry_count, 5))
                    )
                await session.commit()
        if retried:
            logger.info("notification_retry_done", retried=retried, succeeded=succeeded)
        return {"retried": retried, "succeeded": succeeded}

    async def direct(self, qq: str, content: str) -> bool:
        """马上私聊发一条，返回有没有送达。不记录，也不重试。"""
        return not await self._is_banned("private", qq) and (await self._deliver("private", qq, content))[0]

    async def enqueue_test(self, name: str, targets: list[dict[str, Any]], content: str) -> dict[str, Any]:
        """后台的「推送测试」：开头写明是测试，由机器人发出。"""
        stamp, queued = int(time.time() * 1000), 0
        for t in targets:
            queued += await self.enqueue(f"test:{name}:{stamp}", t["target_type"], t["target_id"], f"🔔 推送测试\n{content}", priority="high")
        return {"ok": True, "targets": len(targets), "queued": queued}

    async def enqueue(
        self,
        event_id: str,
        target_type: str,
        target_id: str,
        content: str,
        *,
        priority: str = "normal",
        force: bool = False,
        at: datetime | None = None,
    ) -> bool:
        """仅写入待发送队列（不直接投递）：供 Web 进程使用，由 Bot 进程轮询发送。at 是定时发送的时间。"""
        target_id = str(target_id)
        if await self._is_banned(target_type, target_id):
            return False
        async with self._lock:
            async with db.async_session_factory() as session:
                row = (
                    await session.execute(
                        select(NotificationLog).where(
                            NotificationLog.event_id == event_id,
                            NotificationLog.target_type == target_type,
                            NotificationLog.target_id == target_id,
                        )
                    )
                ).scalar_one_or_none()
                if row is None:
                    row = NotificationLog(
                        event_id=event_id,
                        target_type=target_type,
                        target_id=target_id,
                        content=content,
                        status="pending",
                        retry_count=0,
                        priority=priority,
                        next_retry_at=at,
                    )
                    session.add(row)
                else:
                    if row.status == "sent" and not force:
                        return True
                    row.content = content
                    row.priority = priority
                    if force and row.status != "pending":  # 已经在排队或正在发送的不用重来
                        row.status = "pending"
                        row.error = ""
                        row.retry_count = 0
                        row.next_retry_at = None
                await session.commit()
        return True

    async def cancel(self, prefix: str, *, due: bool = True) -> None:
        """删除事件 ID 以 prefix 开头、还没有送达而且还会发送的推送。due=False 保留已经到时间、正要发送的。"""
        log = NotificationLog
        unsent = or_(log.status == "pending", and_(log.status == "failed", log.retry_count < _MAX_RETRY))
        async with db.async_session_factory() as session:
            await session.execute(
                delete(NotificationLog).where(
                    NotificationLog.event_id.startswith(prefix, autoescape=True),
                    unsent if due else and_(log.status == "pending", log.next_retry_at > utcnow()),
                )
            )
            await session.commit()

    async def reset_for_resend(self, log_id: int) -> bool:
        """将已发送/失败的通知记录重置为待发送（由 Bot 进程发送）。"""
        async with db.async_session_factory() as session:
            row = await session.get(NotificationLog, log_id)
            if row is None:
                return False
            row.status = "pending"
            row.error = ""
            row.retry_count = 0
            row.next_retry_at = None
            await session.commit()
        return True

    async def history(
        self,
        limit: int = 50,
        status: str | None = None,
        event_id: str | None = None,
        target_id: str | None = None,
        target_type: str | None = None,
    ) -> list[dict[str, Any]]:
        try:
            async with db.async_session_factory() as session:
                stmt = select(NotificationLog).order_by(NotificationLog.created_at.desc()).limit(limit)
                if status:
                    stmt = stmt.where(NotificationLog.status == status)
                if event_id:
                    stmt = stmt.where(NotificationLog.event_id == event_id)
                if target_id:
                    stmt = stmt.where(NotificationLog.target_id == str(target_id))
                if target_type:
                    stmt = stmt.where(NotificationLog.target_type == target_type)
                rows = (await session.execute(stmt)).scalars().all()
                return [
                    {
                        "id": r.id,
                        "event_id": r.event_id,
                        "target_type": r.target_type,
                        "target_id": r.target_id,
                        "content": r.content,
                        "status": r.status,
                        "priority": r.priority or "normal",
                        "retry_count": r.retry_count,
                        "error": r.error,
                        "created_at": r.created_at,
                        "sent_at": r.sent_at,
                        "send_at": r.next_retry_at if r.status == "pending" else None,
                    }
                    for r in rows
                ]
        except Exception as e:  # noqa: BLE001
            logger.warning("notification_history_failed", error=repr(e))
            return []


# 全局通知器单例
notifier = Notifier()

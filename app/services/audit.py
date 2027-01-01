"""操作记录：所有会改变数据的动作都从这里写入，自动带上 IP、设备与账号。"""

from __future__ import annotations

from typing import Any

import structlog
from sqlalchemy import or_, select

import app.database as db
from app.core import request_ctx
from app.core.timeutil import utcnow
from app.database.models_auth import AuditLog

logger = structlog.get_logger("audit")



async def write(
    action: str,
    target: Any = "",
    detail: Any = "",
    *,
    username: str | None = None,
    role: str = "",
    actor: str | None = None,
    account_id: int | None = None,
    ip: str | None = None,
) -> None:
    """写一条操作记录。未指定的来源信息取自当前请求；写入失败只记日志，不影响原操作。"""
    info = request_ctx.current()
    if info is not None:
        info.audited = True
    row = AuditLog(
        username=str((info.username if info else "") if username is None else username)[:64],
        role=str(role or "")[:32],
        action=action[:64],
        target=str(target if target is not None else "")[:128],
        detail=str(detail if detail is not None else "")[:2000],
        actor=actor or (info.actor if info else "admin"),
        account_id=account_id if account_id is not None else (info.account_id if info else None),
        ip=str((info.ip if info else "") if ip is None else ip)[:45],
        device=(info.device if info else "")[:64],
        created_at=utcnow(),
    )
    try:
        async with db.async_session_factory() as session:
            session.add(row)
            await session.commit()
    except Exception as e:  # noqa: BLE001
        logger.error("audit_write_failed", action=action, target=row.target, error=repr(e))


def describe_changes(before: dict[str, Any], after: dict[str, Any], labels: dict[str, str]) -> str:
    """把修改前后的差异写成「封禁：否 → 是；备注：a → b」。"""

    def show(v: Any) -> str:
        if isinstance(v, bool):
            return "是" if v else "否"
        return str(v) if v not in (None, "") else "空"

    return "；".join(
        f"{label}：{show(before.get(k))} → {show(after.get(k))}"
        for k, label in labels.items()
        if before.get(k) != after.get(k)
    )


def to_dict(r: AuditLog) -> dict[str, Any]:
    return {
        "id": r.id,
        "username": r.username,
        "role": r.role,
        "action": r.action,
        "target": r.target,
        "detail": r.detail,
        "actor": r.actor,
        "account_id": r.account_id,
        "ip": r.ip,
        "device": r.device,
        "created_at": r.created_at,
    }


async def search(
    *,
    actor: str = "",
    q: str = "",
    ip: str = "",
    action: str = "",
    account: tuple[int, str] | None = None,
    before_id: int | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """按条件倒序查询；account=(网站用户编号, QQ) 只返回该用户自己的记录。"""
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if actor:
        stmt = stmt.where(AuditLog.actor == actor)
    if action:
        stmt = stmt.where(AuditLog.action.startswith(action, autoescape=True))
    if ip:
        stmt = stmt.where(AuditLog.ip == ip)
    if q:
        stmt = stmt.where(
            or_(*(c.contains(q, autoescape=True) for c in (AuditLog.username, AuditLog.target, AuditLog.detail, AuditLog.action, AuditLog.ip)))
        )
    if account is not None:
        uid, qq = account
        own = (AuditLog.actor == "user") & (AuditLog.account_id == uid)
        stmt = stmt.where(or_(own, (AuditLog.actor == "qq") & (AuditLog.username == f"QQ:{qq}")) if qq else own)
    if before_id:
        stmt = stmt.where(AuditLog.id < before_id)
    async with db.async_session_factory() as session:
        return [to_dict(r) for r in (await session.execute(stmt)).scalars().all()]

"""登录会话：服务器端保存，可以随时注销。Cookie 里只有随机令牌，数据库里只有它的哈希。"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select

import app.database as db
from app.core.timeutil import utcnow
from app.database.models_auth import AdminUser
from app.database.models_web import WebSession, WebUser

ADMIN, USER = "admin", "user"
TTL = {ADMIN: timedelta(hours=24), USER: timedelta(days=7)}
_MODELS: dict[str, Any] = {ADMIN: AdminUser, USER: WebUser}


@dataclass(frozen=True)
class Current:
    session_id: int
    kind: str
    account: Any
    user_agent: str


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def create(kind: str, account_id: int, *, ip: str = "", user_agent: str = "") -> str:
    token, now = secrets.token_urlsafe(32), utcnow()
    async with db.async_session_factory() as session:
        session.add(
            WebSession(
                token_hash=hash_token(token),
                kind=kind,
                account_id=account_id,
                ip=ip[:45],
                user_agent=user_agent[:255],
                created_at=now,
                last_seen_at=now,
                expires_at=now + TTL[kind],
            )
        )
        await session.commit()
    return token


async def resolve(token: str | None) -> Current | None:
    """令牌 → 当前账号；过期、已注销、账号停用都返回 None。"""
    if not token or len(token) > 128:
        return None
    now = utcnow()
    async with db.async_session_factory() as session:
        row = (
            await session.execute(select(WebSession).where(WebSession.token_hash == hash_token(token)))
        ).scalars().first()
        if row is None or row.expires_at <= now or row.kind not in _MODELS:
            return None
        account = await session.get(_MODELS[row.kind], row.account_id)
        if account is None or not account.is_active:
            return None
        if now - row.last_seen_at > timedelta(minutes=5):
            row.last_seen_at = now
            await session.commit()
        return Current(row.id, row.kind, account, row.user_agent)


async def revoke(session_id: int, *, kind: str | None = None, account_id: int | None = None) -> bool:
    stmt = delete(WebSession).where(WebSession.id == session_id)
    if kind is not None:
        stmt = stmt.where(WebSession.kind == kind, WebSession.account_id == account_id)
    async with db.async_session_factory() as session:
        res = await session.execute(stmt)
        await session.commit()
    return bool(res.rowcount)


async def revoke_all(kind: str, account_id: int, *, keep: int | None = None) -> int:
    stmt = delete(WebSession).where(WebSession.kind == kind, WebSession.account_id == account_id)
    if keep is not None:
        stmt = stmt.where(WebSession.id != keep)
    async with db.async_session_factory() as session:
        res = await session.execute(stmt)
        await session.commit()
    return int(res.rowcount or 0)


async def clear_everyone() -> None:
    """恢复备份后调用：旧备份里可能有已注销的会话，不能让它们复活。"""
    async with db.async_session_factory() as session:
        await session.execute(delete(WebSession))
        await session.commit()


async def purge_expired() -> int:
    async with db.async_session_factory() as session:
        res = await session.execute(delete(WebSession).where(WebSession.expires_at < utcnow()))
        await session.commit()
    return int(res.rowcount or 0)


async def list_for(kind: str, account_id: int, current: int | None = None) -> list[dict[str, Any]]:
    from app.services.web_guard import describe_device

    async with db.async_session_factory() as session:
        rows = (
            await session.execute(
                select(WebSession)
                .where(WebSession.kind == kind, WebSession.account_id == account_id, WebSession.expires_at > utcnow())
                .order_by(WebSession.last_seen_at.desc())
            )
        ).scalars().all()
    return [
        {
            "id": r.id,
            "ip": r.ip,
            "device": describe_device(r.user_agent),
            "created_at": r.created_at,
            "last_seen_at": r.last_seen_at,
            "is_current": r.id == current,
        }
        for r in rows
    ]

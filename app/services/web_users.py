"""网站普通用户：注册、登录校验、QQ 绑定（由本人用 QQ 发验证码确认）、停用与注销。"""

from __future__ import annotations

import asyncio
import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError

import app.database as db
from app.core.config.settings import settings
from app.core.security import hash_password, verify_password
from app.core.timeutil import utcnow
from app.database.models_auth import AdminUser, QQUser
from app.database.models_business import MonitorRule, PlayerBinding, Subscription, SubscriptionTarget
from app.database.models_web import QQLinkCode, WebUser
from app.services import audit, web_sessions
from app.services.accounts import validate_password, validate_username

CODE_TTL = timedelta(minutes=10)
_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # 去掉容易看错的 0/O、1/I/L
_MAX_REGISTER_PER_DAY = 300  # 全站每日上限，防止有人用大量 IP 批量注册
_RESERVED = {"admin", "administrator", "root", "system", "support", "official", "bot", "guest", "owner", "moderator", "null", "undefined"}
_COMMON_PASSWORDS = {"12345678", "123456789", "1234567890", "password", "password1", "qwertyui", "qwerty123", "11111111", "88888888", "abc12345", "iloveyou", "1qaz2wsx"}

# bcrypt 很耗 CPU（服务器只有 2 核）：同时最多算 2 个，其余排队
_hash_slots = asyncio.Semaphore(2)
_register_lock = asyncio.Lock()
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def serialize(u: WebUser) -> dict[str, Any]:
    return {
        "id": u.id,
        "username": u.username,
        "is_active": bool(u.is_active),
        "suspend_reason": u.suspend_reason,
        "qq_id": u.qq_id,
        "qq_linked_at": u.qq_linked_at,
        "note": u.note,
        "register_ip": u.register_ip,
        "last_login_at": u.last_login_at,
        "last_login_ip": u.last_login_ip,
        "created_at": u.created_at,
    }


def _check_new_password(password: Any, username: str) -> str:
    pwd = validate_password(password)
    if pwd.lower() in _COMMON_PASSWORDS or len(set(pwd)) < 4:
        raise ValueError("这个密码太容易被猜到，请换一个")
    if pwd.lower() == username.lower():
        raise ValueError("密码不能和用户名相同")
    return pwd


async def hash_async(password: str) -> str:
    async with _hash_slots:
        return await asyncio.to_thread(hash_password, password)


async def verify_async(password: str, password_hash: str | None) -> bool:
    """账号不存在时也照样计算一次，避免通过响应时间判断用户名是否存在。"""
    async with _hash_slots:
        ok = await asyncio.to_thread(verify_password, password, password_hash or _DUMMY_HASH)
    return ok and password_hash is not None


async def name_taken(username: str) -> bool:
    """用户名在管理员和普通用户之间也不能重复（不区分大小写），防止冒充管理员。"""
    key = username.lower()
    async with db.async_session_factory() as session:
        admin = (await session.execute(select(AdminUser.id).where(func.lower(AdminUser.username) == key))).first()
        user = (await session.execute(select(WebUser.id).where(WebUser.username_key == key))).first()
    return admin is not None or user is not None


async def register(username: Any, password: Any, *, ip: str = "") -> WebUser:
    name = validate_username(username)
    pwd = _check_new_password(password, name)
    if name.lower() in _RESERVED:
        raise ValueError("这个用户名已被使用")
    day_ago = utcnow() - timedelta(days=1)
    async with _register_lock:
        async with db.async_session_factory() as session:
            recent = select(func.count(WebUser.id)).where(WebUser.created_at >= day_ago)
            total = (await session.execute(recent)).scalar() or 0
            mine = (await session.execute(recent.where(WebUser.register_ip == ip))).scalar() or 0
        if total >= _MAX_REGISTER_PER_DAY or mine >= settings.web_register_per_ip:
            raise ValueError("今天注册的账号太多了，请明天再试")
        if await name_taken(name):
            raise ValueError("这个用户名已被使用")
        user = WebUser(
            username=name, username_key=name.lower(), password_hash=await hash_async(pwd), register_ip=ip[:45], created_at=utcnow()
        )
        async with db.async_session_factory() as session:
            session.add(user)
            try:
                await session.commit()
            except IntegrityError:
                raise ValueError("这个用户名已被使用") from None
            await session.refresh(user)
    return user


async def find_by_name(username: str) -> WebUser | None:
    async with db.async_session_factory() as session:
        return (
            await session.execute(select(WebUser).where(WebUser.username_key == username.strip().lower()))
        ).scalars().first()


async def get(user_id: int) -> WebUser | None:
    async with db.async_session_factory() as session:
        return await session.get(WebUser, user_id)


async def touch_login(user_id: int, ip: str) -> None:
    async with db.async_session_factory() as session:
        user = await session.get(WebUser, user_id)
        if user is not None:
            user.last_login_at, user.last_login_ip = utcnow(), ip[:45]
            await session.commit()


async def set_password(user_id: int, new: Any, *, keep_session: int | None = None) -> None:
    user = await get(user_id)
    if user is None:
        raise ValueError("账号不存在")
    hashed = await hash_async(_check_new_password(new, user.username))
    async with db.async_session_factory() as session:
        row = await session.get(WebUser, user_id)
        row.password_hash = hashed
        await session.commit()
    # 改密码后其他设备全部退出
    await web_sessions.revoke_all(web_sessions.USER, user_id, keep=keep_session)


# ============================================================
# QQ 绑定
# ============================================================


async def create_link_code(user_id: int, *, ip: str = "") -> dict[str, Any]:
    code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
    now = utcnow()
    async with db.async_session_factory() as session:
        await session.execute(delete(QQLinkCode).where(or_(QQLinkCode.user_id == user_id, QQLinkCode.expires_at < now)))
        session.add(
            QQLinkCode(token_hash=web_sessions.hash_token(code), user_id=user_id, ip=ip[:45], created_at=now, expires_at=now + CODE_TTL)
        )
        await session.commit()
    return {"code": code, "expires_at": now + CODE_TTL}


async def redeem_link_code(qq: str, raw_code: str) -> WebUser:
    """机器人收到验证码时调用。发送者的 QQ 由协议端提供，用户无法伪造。"""
    code = "".join(ch for ch in str(raw_code or "").upper() if ch.isalnum())
    now = utcnow()
    async with db.async_session_factory() as session:
        row = (
            await session.execute(select(QQLinkCode).where(QQLinkCode.token_hash == web_sessions.hash_token(code)))
        ).scalars().first()
        user = await session.get(WebUser, row.user_id) if row is not None and row.expires_at > now else None
        if user is None or not user.is_active:
            raise ValueError("验证码不正确或已过期")
        ip, old_qq = row.ip, user.qq_id
        previous = (
            await session.execute(select(WebUser).where(WebUser.qq_id == qq, WebUser.id != user.id))
        ).scalars().first()
        if previous is not None:
            previous.qq_id = previous.qq_linked_at = None
            await session.flush()  # qq_id 唯一，必须先释放
        user.qq_id, user.qq_linked_at = qq, now
        await session.execute(delete(QQLinkCode).where(QQLinkCode.user_id == user.id))
        await session.commit()
    if previous is not None:
        await audit.write("user.qq_unlink", f"QQ {qq}", f"这个 QQ 改绑到账号「{user.username}」", username=previous.username, actor="user", account_id=previous.id, ip=ip)
    detail = "重新验证" if old_qq == qq else f"更换：QQ {old_qq} → QQ {qq}" if old_qq else "首次绑定"
    await audit.write("user.qq_link", f"QQ {qq}", detail, username=user.username, actor="user", account_id=user.id, ip=ip)
    return user


async def unlink_qq(*, user_id: int | None = None, qq: str | None = None) -> tuple[WebUser, str] | None:
    async with db.async_session_factory() as session:
        stmt = select(WebUser).where(WebUser.id == user_id if user_id is not None else WebUser.qq_id == qq)
        user = (await session.execute(stmt)).scalars().first()
        if user is None or not user.qq_id:
            return None
        old, user.qq_id, user.qq_linked_at = user.qq_id, None, None
        await session.commit()
    return user, old


async def purge_qq_data(qq: str) -> dict[str, int]:
    """删除某个 QQ 自己创建的监控、私人订阅和玩家绑定。"""
    from app.services import monitoring, subscriptions

    async with db.async_session_factory() as session:
        rules = (await session.execute(select(MonitorRule.id).where(MonitorRule.owner_qq == qq))).scalars().all()
        subs = (await session.execute(select(Subscription.id).where(Subscription.owner_qq == qq))).scalars().all()
        await session.execute(
            delete(SubscriptionTarget).where(SubscriptionTarget.target_type == "private", SubscriptionTarget.target_id == qq)
        )
        binds = await session.execute(delete(PlayerBinding).where(PlayerBinding.qq_id == qq))
        await session.commit()
    for rid in rules:
        await monitoring.delete_rule(int(rid))
    for sid in subs:
        await subscriptions.delete_subscription(int(sid))
    return {"monitors": len(rules), "subscriptions": len(subs), "bindings": int(binds.rowcount or 0)}


# ============================================================
# 管理员操作
# ============================================================


async def search(q: str = "", status: str = "", limit: int = 200) -> list[dict[str, Any]]:
    rules = (
        select(func.count(MonitorRule.id)).where(MonitorRule.owner_qq == WebUser.qq_id, WebUser.qq_id.is_not(None)).scalar_subquery()
    )
    subs = (
        select(func.count(Subscription.id)).where(Subscription.owner_qq == WebUser.qq_id, WebUser.qq_id.is_not(None)).scalar_subquery()
    )
    stmt = (
        select(WebUser, QQUser.nickname, QQUser.is_banned, rules, subs)
        .outerjoin(QQUser, QQUser.qq_id == WebUser.qq_id)
        .order_by(WebUser.id.desc())
        .limit(limit)
    )
    if q:
        stmt = stmt.where(
            or_(*(c.contains(q, autoescape=True) for c in (WebUser.username, WebUser.qq_id, WebUser.note, WebUser.register_ip, WebUser.last_login_ip)))
        )
    if status == "suspended":
        stmt = stmt.where(WebUser.is_active.is_(False))
    elif status == "unlinked":
        stmt = stmt.where(WebUser.qq_id.is_(None))
    async with db.async_session_factory() as session:
        rows = (await session.execute(stmt)).all()
    return [
        {**serialize(u), "qq_nickname": nick or "", "qq_banned": bool(banned), "monitors": int(m or 0), "subscriptions": int(s or 0)}
        for u, nick, banned, m, s in rows
    ]


async def update(user_id: int, *, is_active: bool | None = None, suspend_reason: str | None = None, note: str | None = None) -> tuple[WebUser, dict, dict] | None:
    async with db.async_session_factory() as session:
        user = await session.get(WebUser, user_id)
        if user is None:
            return None
        before = serialize(user)
        if note is not None:
            user.note = note.strip()[:255]
        if is_active is not None:
            user.is_active = is_active
            user.suspend_reason = "" if is_active else (suspend_reason or "").strip()[:255]
        await session.commit()
        after = serialize(user)
    if is_active is False:
        await web_sessions.revoke_all(web_sessions.USER, user_id)
    return user, before, after


async def remove(user_id: int) -> WebUser | None:
    async with db.async_session_factory() as session:
        user = await session.get(WebUser, user_id)
        if user is None:
            return None
        await session.execute(delete(QQLinkCode).where(QQLinkCode.user_id == user_id))
        await session.delete(user)
        await session.commit()
    await web_sessions.revoke_all(web_sessions.USER, user_id)
    return user

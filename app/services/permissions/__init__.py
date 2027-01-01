"""QQ/群聊访问控制与权限服务。

- 超级管理员来自可信配置 SUPERUSERS；QQ 管理员/白名单/封禁由 Web 后台管理（qq_users）
- 群白名单/黑名单/功能开关（group_configs）；支持全局群聊/私聊白名单模式
- 机器人收到消息时自动记录活跃 QQ 与群（供后台列表选择）
"""

from __future__ import annotations

import time
from typing import Any

import structlog

import app.database as db
from app.core.cache import AsyncTTLCache
from app.core.config.settings import settings
from app.core.timeutil import utcnow
from app.database.models_auth import GroupConfig, QQUser
from app.database.models_business import PlayerBinding
from sqlalchemy import select

logger = structlog.get_logger("permissions")

FEATURES: list[dict[str, str]] = [
    {"key": "query", "label": "基础和 Hypixel 查询", "commands": "/ping /mc /skin /hypixel /online /bw /sw 等小游戏"},
    {"key": "skyblock", "label": "SkyBlock 档案", "commands": "/sb /skill /dungeon /slayer /pet /collection /museum /garden /exp /expguide /missing /mayor /sm /skycrypt"},
    {"key": "networth", "label": "总资产", "commands": "/nw /coop /coophistory"},
    {"key": "market", "label": "市场行情", "commands": "/bazaar /ah /ahs /inspect /flip /bztop /ahtrend /ahrefresh"},
    {"key": "monitor", "label": "价格监控", "commands": "/monitor ..."},
    {"key": "updates", "label": "更新查询", "commands": "/updates /latest"},
    {"key": "subscribe", "label": "订阅管理", "commands": "/sub ..."},
]

_user_cache: AsyncTTLCache[dict[str, Any] | None] = AsyncTTLCache(maxsize=2048, default_ttl=20.0)
_group_cache: AsyncTTLCache[dict[str, Any] | None] = AsyncTTLCache(maxsize=1024, default_ttl=20.0)
_last_touch: dict[str, float] = {}


async def invalidate_cache() -> None:
    await _user_cache.clear()
    await _group_cache.clear()


def is_superuser(qq: str) -> bool:
    return str(qq) in settings.superuser_set


async def get_qq_user(qq: str) -> dict[str, Any] | None:
    qq = str(qq)
    cached = await _user_cache.get(qq)
    if isinstance(cached, dict):
        return cached
    try:
        async with db.async_session_factory() as session:
            row = (await session.execute(select(QQUser).where(QQUser.qq_id == qq))).scalars().first()
            data = user_dict(row) if row is not None else None
    except Exception as e:  # noqa: BLE001
        logger.debug("qq_user_load_failed", error=repr(e))
        return None
    if isinstance(data, dict):
        await _user_cache.set(qq, data)
    return data


async def get_group(group_id: str) -> dict[str, Any] | None:
    gid = str(group_id)
    cached = await _group_cache.get(gid)
    if isinstance(cached, dict):
        return cached
    try:
        async with db.async_session_factory() as session:
            row = (await session.execute(select(GroupConfig).where(GroupConfig.group_id == gid))).scalars().first()
            data = group_dict(row) if row is not None else None
    except Exception as e:  # noqa: BLE001
        logger.debug("group_load_failed", error=repr(e))
        return None
    if isinstance(data, dict):
        await _group_cache.set(gid, data)
    return data


def user_dict(r: QQUser) -> dict[str, Any]:
    return {
        "id": r.id,
        "qq_id": r.qq_id,
        "is_admin": bool(r.is_admin),
        "is_super_admin": bool(r.is_super_admin),
        "is_banned": bool(r.is_banned),
        "is_whitelisted": bool(r.is_whitelisted),
        "nickname": r.nickname or "",
        "note": r.note or "",
        "last_active_at": r.last_active_at,
    }


def group_dict(r: GroupConfig) -> dict[str, Any]:
    return {
        "id": r.id,
        "group_id": r.group_id,
        "group_name": r.group_name or "",
        "is_whitelisted": bool(r.is_whitelisted),
        "is_blacklisted": bool(r.is_blacklisted),
        "is_muted": bool(r.is_muted),
        "push_muted": bool(r.push_muted),
        "join_review": bool(r.join_review),
        "welcome": r.welcome or "",
        "features_enabled": r.features_enabled or "",
        "note": r.note or "",
        "last_active_at": r.last_active_at,
    }


async def is_admin(qq: str) -> bool:
    if is_superuser(qq):
        return True
    user = await get_qq_user(qq)
    return bool(user and user.get("is_admin"))


async def can_manage_chat(event: Any) -> bool:
    """能不能替这个聊天决定机器人的开关：机器人管理员、群主和群管理员；私聊是本人。"""
    if await is_admin(str(event.get_user_id())):
        return True
    if getattr(event, "group_id", None) is None:
        return True
    return str(getattr(event, "role", "") or "").lower() in ("owner", "admin")


def _whitelist_mode() -> bool:
    return str(getattr(settings, "group_access_mode", "open") or "open") == "whitelist"


def group_enabled(g: dict[str, Any] | None) -> bool:
    """机器人在不在这个群工作：不在黑名单；只回复白名单群时，还要在白名单里。"""
    g = g or {}
    return not g.get("is_blacklisted") and (not _whitelist_mode() or bool(g.get("is_whitelisted")))


def mute_level(g: dict[str, Any] | None) -> str:
    """off 正常　push 不主动推送　all 什么都不发"""
    g = g or {}
    return "all" if g.get("is_muted") else "push" if g.get("push_muted") else "off"


async def _change_group(group_id: str, values: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """修改一个群的设置，返回改之前和改之后。values 是要改的字段。"""
    async with db.async_session_factory() as session:
        row = (await session.execute(select(GroupConfig).where(GroupConfig.group_id == group_id))).scalars().first()
        if row is None:
            row = GroupConfig(group_id=group_id, last_active_at=utcnow())
            session.add(row)
        before = group_dict(row)
        for k, v in values.items():
            setattr(row, k, v)
        await session.commit()
        after = group_dict(row)
    await _group_cache.delete(group_id)
    return before, after


async def set_group_enabled(group_id: str, on: bool) -> bool:
    """启用或停用一个群，返回有没有改变。和后台「群聊」的名单是同一个设置：

    启用就是加入白名单；停用就是移出白名单。所有群都能用的模式下白名单不起作用，停用时改为加入黑名单。
    """
    before, after = await _change_group(group_id, {"is_whitelisted": on, "is_blacklisted": not on and not _whitelist_mode()})
    return group_enabled(before) != group_enabled(after)


async def set_group_mute(group_id: str, level: str) -> bool:
    """level 见 mute_level，返回有没有改变。"""
    before, after = await _change_group(group_id, {"is_muted": level == "all", "push_muted": level != "off"})
    return mute_level(before) != mute_level(after)


async def push_blocked(group_id: str) -> bool:
    """群停用或静音时，不推送任何消息。"""
    g = await get_group(str(group_id))
    return not group_enabled(g) or mute_level(g) != "off"


async def is_banned(qq: str) -> bool:
    if is_superuser(qq):
        return False
    user = await get_qq_user(qq)
    return bool(user and user.get("is_banned"))


async def set_banned(qq: str, banned: bool) -> bool:
    """加入或移出黑名单，返回有没有改变。"""
    if is_superuser(qq):
        raise ValueError("超级管理员不能加入黑名单")
    async with db.async_session_factory() as session:
        row = (await session.execute(select(QQUser).where(QQUser.qq_id == qq))).scalars().first()
        if row is None:
            row = QQUser(qq_id=qq)
            session.add(row)
        changed, row.is_banned = bool(row.is_banned) != banned, banned
        await session.commit()
    await _user_cache.delete(qq)
    return changed


async def banned_users() -> list[dict[str, Any]]:
    async with db.async_session_factory() as session:
        rows = (await session.execute(select(QQUser).where(QQUser.is_banned.is_(True)).order_by(QQUser.id))).scalars().all()
        return [user_dict(r) for r in rows]


async def access_allowed(event: Any) -> bool:
    """全局访问控制：封禁/黑名单/白名单模式。管理员可豁免白名单但不能豁免黑名单/封禁。"""
    qq = str(getattr(event, "user_id", "") or event.get_user_id())
    group_id = getattr(event, "group_id", None)
    g: dict[str, Any] | None = None
    if group_id is not None:
        g = await get_group(str(group_id))
        # 黑名单和 /mute all 的群，对所有人（包括超级管理员）都不回复
        if g and (g.get("is_blacklisted") or g.get("is_muted")):
            return False
    if is_superuser(qq):
        return True
    user = await get_qq_user(qq)
    if user and user.get("is_banned"):
        return False
    # 群消息
    if group_id is not None:
        group_mode = str(getattr(settings, "group_access_mode", "open") or "open")
        if group_mode == "whitelist":
            admin = bool(user and user.get("is_admin"))
            if admin:
                return True
            return bool(g and g.get("is_whitelisted"))
        return True
    private_mode = str(getattr(settings, "private_access_mode", "open") or "open")
    if private_mode == "whitelist":
        if user and user.get("is_admin"):
            return True
        return bool(user and user.get("is_whitelisted"))
    return True


async def feature_allowed(event: Any, feature: str) -> bool:
    """在 access_allowed 基础上检查群级功能开关（管理员豁免）。"""
    if not await access_allowed(event):
        return False
    qq = str(getattr(event, "user_id", "") or event.get_user_id())
    if await is_admin(qq):
        return True
    group_id = getattr(event, "group_id", None)
    if group_id is None:
        return True
    g = await get_group(str(group_id))
    if not g:
        return True
    raw = str(g.get("features_enabled") or "").strip()
    if not raw:
        return True
    tokens = {t.strip().lower() for t in raw.replace(";", ",").split(",") if t.strip()}
    return "all" in tokens or feature.lower() in tokens


async def touch_activity(qq: str, group_id: str | None = None, nickname: str = "") -> None:
    """记录活跃 QQ/群（节流：同一对象 5 分钟内不重复写库）。"""
    now_mono = time.monotonic()
    now = utcnow()
    keys: list[tuple[str, str | None]] = [("user", str(qq))]
    if group_id is not None:
        keys.append(("group", str(group_id)))
    for kind, ident in keys:
        token = f"{kind}:{ident}"
        last = _last_touch.get(token)
        # monotonic 从开机起算：默认值不能用 0，否则主机开机 5 分钟内所有活跃记录都会被跳过
        if last is not None and now_mono - last < 300:
            continue
        _last_touch[token] = now_mono
        try:
            async with db.async_session_factory() as session:
                if kind == "user":
                    row = (await session.execute(select(QQUser).where(QQUser.qq_id == ident))).scalars().first()
                    if row is None:
                        row = QQUser(qq_id=ident, nickname=(nickname or "")[:128], last_active_at=now)
                        session.add(row)
                    else:
                        row.last_active_at = now
                        if nickname and nickname != row.nickname:
                            row.nickname = nickname[:128]
                else:
                    row = (await session.execute(select(GroupConfig).where(GroupConfig.group_id == ident))).scalars().first()
                    if row is None:
                        row = GroupConfig(group_id=ident, last_active_at=now)
                        session.add(row)
                    else:
                        row.last_active_at = now
                await session.commit()
            await (_user_cache if kind == "user" else _group_cache).delete(ident)
        except Exception as e:  # noqa: BLE001
            logger.debug("touch_activity_failed", kind=kind, error=repr(e))


async def list_known_targets() -> dict[str, Any]:
    """返回可用于推送目标的已知群/QQ（合并用户、群、绑定）。"""
    async with db.async_session_factory() as session:
        users = (await session.execute(select(QQUser).order_by(QQUser.last_active_at.desc()).limit(200))).scalars().all()
        groups = (await session.execute(select(GroupConfig).order_by(GroupConfig.last_active_at.desc()).limit(200))).scalars().all()
        binds = (await session.execute(select(PlayerBinding).limit(200))).scalars().all()
    return {
        "private": [
            {"target_id": u.qq_id, "label": u.nickname or u.qq_id, "note": u.note or ""}
            for u in users
        ],
        "group": [
            {"target_id": g.group_id, "label": g.group_name or g.group_id, "note": g.note or ""}
            for g in groups
        ],
        "superusers": sorted(settings.superuser_set),
        "bindings": [
            {"qq_id": b.qq_id, "minecraft_name": b.minecraft_name}
            for b in binds
        ],
    }

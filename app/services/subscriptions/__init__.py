"""统一更新订阅服务（Phase 8）。

来源：hypixel / skyblock_version / hypixel_status / minecraft / modrinth / github / player / forge
能力：添加/删除/暂停/恢复/手动检查/事件过滤/多推送目标/历史事件/抓取日志/失败重试/手动重推/去重。
数据限制：Hypixel 没有公开的 Alpha 接口，不伪造（见 UNSUPPORTED_SOURCES）。
所有推送统一走 notifications.notifier（按事件 ID + 目标去重，失败指数退避）。
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta
from collections import defaultdict
from typing import Any

import structlog
from sqlalchemy import delete as sa_delete
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

import app.database as db
from app.core.config.settings import settings
from app.core.http_client import http_manager
from app.core.timeutil import utcnow
from app.database.models_business import (
    Subscription,
    SubscriptionTarget,
    UpdateEvent,
    UpdateFetchLog,
)
from app.services.hypixel import watch
from app.services.minecraft import player as mc_player
from app.services.notifications import notifier
from app.services.notifications.templates import render_update
from app.services.skyblock import boards, forge
from app.services.updates import github as gh_svc
from app.services.updates import hypixel as hypixel_svc
from app.services.updates import minecraft as mc_svc
from app.services.updates import modrinth as mr_svc
from app.services.updates.common import UpdateItem

logger = structlog.get_logger("subscriptions")

SOURCE_CONFIG: dict[str, dict[str, Any]] = {
    "hypixel": {
        "label": "SkyBlock 更新",
        "events": ["release", "alpha"],
        "default_events": ["release", "alpha"],
        "interval": 1800,
        "needs_ref": False,
    },
    "skyblock_version": {
        "label": "SkyBlock 版本号",
        "events": ["version"],
        "default_events": ["version"],
        "interval": 1800,
        "needs_ref": False,
    },
    "hypixel_status": {
        "label": "Hypixel 故障和维护",
        "events": ["status", "incident", "maintenance"],
        "default_events": ["status", "incident", "maintenance"],
        "interval": 600,
        "needs_ref": False,
    },
    "minecraft": {
        "label": "Minecraft 更新",
        "events": ["release", "snapshot", "pre-release", "rc"],
        "default_events": ["release", "snapshot", "pre-release", "rc"],
        "interval": 1800,
        "needs_ref": False,
    },
    "modrinth": {
        "label": "Modrinth 项目",
        "events": ["new_version", "prerelease", "beta", "alpha", "changelog", "tags"],
        "default_events": ["new_version"],
        "interval": 1800,
        "needs_ref": True,
    },
    "github": {
        "label": "GitHub 仓库",
        "events": ["release", "prerelease"],
        "default_events": ["release", "prerelease"],
        "interval": 1800,
        "needs_ref": True,
    },
    "firesale": {
        "label": "Fire Sale",
        "events": ["sale"],
        "default_events": ["sale"],
        "interval": 1800,
        "needs_ref": False,
    },
    "player": {
        "label": "玩家上下线",
        "events": ["online", "offline"],
        "default_events": ["online", "offline"],
        "interval": 60,
        "needs_ref": True,
    },
    "forge": {
        "label": "锻造完成",
        "events": ["done"],
        "default_events": ["done"],
        "interval": 60,
        "needs_ref": True,
    },
}
LIVE = ("player", "forge")  # 每分钟看一次的来源，间隔在后台「实验性功能」里统一修改
ADMIN_ONLY = frozenset({"forge"})  # 只能在后台添加，用户网站和 QQ 指令都不列出


def enabled(source: str) -> bool:
    """实验性功能默认关闭，其他来源一直可用。"""
    return {"player": settings.player_watch_enabled, "forge": settings.forge_watch_enabled}.get(source, True)


def require_enabled(source: str) -> None:
    if not enabled(source):
        raise ValueError("此功能未启用，可由超级管理员在后台「实验性功能」中开启")
SOURCE_ALIASES = {
    "玩家": "player",
    "上下线": "player",
    "fs": "firesale",
    "firesales": "firesale",
    "sb": "hypixel",
    "skyblock": "hypixel",
    "hypixel_news": "hypixel",
    "news": "hypixel",
    "version": "skyblock_version",
    "sbversion": "skyblock_version",
    "status": "hypixel_status",
    "mc": "minecraft",
    "minecraft": "minecraft",
    "mr": "modrinth",
    "modrinth": "modrinth",
    "gh": "github",
    "github": "github",
}
UNSUPPORTED_SOURCES = {
    "alpha": "Hypixel 官方 API 未提供独立 Alpha 更新日志接口；仅当官方新闻标题/链接含 Alpha 时在 hypixel 订阅中归类为 alpha。不会伪造 Alpha 内容。",
    "hypixel_alpha": "Hypixel 官方 API 未提供独立 Alpha 更新日志接口；仅当官方新闻标题/链接含 Alpha 时归类为 alpha，不会伪造。",
}
SOURCE_NOTES = {
    "hypixel": "SkyBlock 的正式更新和 Alpha 更新，只有标题和链接",
    "skyblock_version": "SkyBlock 换版本号时通知，例如 0.28.0.14 → 0.28.0.15。小修复也会换，比更新公告早",
    "hypixel_status": "服务器故障、维护公告和恢复通知",
    "minecraft": "Java 版的正式版、快照和预发布版",
    "modrinth": "Modrinth 上某个项目的新版本",
    "github": "GitHub 上某个仓库的新版本",
    "firesale": "SkyBlock 公布新的 Fire Sale 时通知，包含时间、数量和价格",
    "player": "玩家登录或退出 Hypixel 时通知，对方须公开在线状态",
    "forge": "玩家的锻造完成时通知，完成时间相近的合成一条",
}
TARGET_TYPES = ("private", "group")
_locks: dict[int, asyncio.Lock] = {}


class DuplicateSubscriptionError(ValueError):
    """同一个人重复订阅同一个项目。"""

_locks_guard = asyncio.Lock()


def normalize_source(source: str) -> str:
    s = (source or "").strip().lower()
    if s in UNSUPPORTED_SOURCES:
        raise ValueError(UNSUPPORTED_SOURCES[s])
    src = SOURCE_ALIASES.get(s, s)
    if src not in SOURCE_CONFIG:
        raise ValueError(f"不支持的订阅来源：{source}（可用：{', '.join(SOURCE_CONFIG)}）")
    return src


def parse_events(source: str, events: str | list[str] | None) -> list[str]:
    cfg = SOURCE_CONFIG[source]
    allowed = set(cfg["events"])
    if events is None or events == "" or events == []:
        return list(cfg["default_events"])
    raw = events if isinstance(events, list) else str(events).replace(";", ",").split(",")
    out: list[str] = []
    for e in raw:
        e_norm = str(e).strip().lower()
        if not e_norm:
            continue
        if e_norm == "all":
            out.extend(x for x in cfg["events"] if x not in out)
            continue
        if e_norm not in allowed:
            raise ValueError(f"来源 {source} 不支持事件 {e_norm}（可用：{', '.join(cfg['events'])}）")
        if e_norm not in out:
            out.append(e_norm)
    return out or list(cfg["default_events"])


def normalize_targets(targets: list[Any] | None) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for t in targets or []:
        if isinstance(t, dict):
            ttype, tid = str(t.get("target_type") or ""), str(t.get("target_id") or "")
        elif isinstance(t, (tuple, list)) and len(t) == 2:
            ttype, tid = str(t[0]), str(t[1])
        else:
            raise ValueError("推送目标格式应为 private|group + QQ号/群号")
        ttype, tid = ttype.strip().lower(), tid.strip()
        if ttype not in TARGET_TYPES:
            raise ValueError(f"不支持的推送目标类型：{ttype}")
        if not tid.isdigit():
            raise ValueError(f"推送目标 ID 必须是数字：{tid}")
        pair = (ttype, tid)
        if pair not in out:
            out.append(pair)
    return out


def parse_config(raw: str | dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError):
        return {}


def effective_interval(sub: dict[str, Any]) -> int:
    if sub.get("source") == "player":  # 所有玩家用同一个间隔，在后台「实验性功能」里改
        return max(60, settings.player_watch_interval)
    if sub.get("source") == "forge":
        return settings.forge_watch_interval
    cfg = parse_config(sub.get("config_json"))
    default = int(SOURCE_CONFIG.get(sub.get("source") or "", {}).get("interval") or settings.updates_default_check_interval)
    try:
        val = int(cfg.get("interval") or default)
    except (TypeError, ValueError):
        val = default
    return max(settings.updates_min_check_interval, val)


def _event_matches(source: str, allowed: list[str], category: str, details: dict[str, Any]) -> bool:
    if category in allowed:
        return True
    if source == "modrinth":
        vtype = str(details.get("version_type") or "").lower()
        if category == "new_version":
            return "release" in allowed
        if category == "prerelease":
            return vtype in allowed
    return False


def _safe_json_dict(raw: str | None) -> dict[str, Any]:
    try:
        data = json.loads(raw or "{}")
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError):
        return {}


def _row_to_dict(r: Subscription) -> dict[str, Any]:
    return {
        "id": r.id,
        "source": r.source,
        "ref_id": r.ref_id,
        "ref_name": r.ref_name,
        "events": r.events,
        "event_list": [e for e in (r.events or "").split(",") if e],
        "is_paused": bool(r.is_paused),
        "owner_qq": r.owner_qq,
        "config": parse_config(r.config_json),
        "config_json": r.config_json,
        "last_checked_at": r.last_checked_at,
        "last_event_at": r.last_event_at,
        "last_error": r.last_error,
        "last_content": r.last_content,
        "created_at": r.created_at,
    }


def _event_to_dict(e: UpdateEvent, include_raw: bool = False) -> dict[str, Any]:
    out = {
        "id": e.id,
        "source": e.source,
        "ref_id": e.ref_id,
        "event_key": e.event_key,
        "category": e.category,
        "title": e.title,
        "summary": e.summary,
        "url": e.url,
        "published_at": e.published_at,
        "details": _safe_json_dict(e.details_json),
        "created_at": e.created_at,
    }
    if include_raw:
        out["raw_content"] = e.raw_content
    return out


def _new_event_row(it: UpdateItem, now: Any) -> UpdateEvent:
    return UpdateEvent(
        source=it.source,
        ref_id=it.ref_id,
        event_key=it.event_key[:200],
        category=it.category[:32],
        title=str(it.title or "")[:300],
        summary=str(it.summary or ""),
        raw_content=str(it.raw_content or "")[:20000],
        url=str(it.url or "")[:600],
        published_at=it.published_at,
        details_json=json.dumps(it.details or {}, ensure_ascii=False, default=str)[:20000],
        created_at=now,
    )


async def _get_sub_row(sub_id: int) -> Subscription | None:
    async with db.async_session_factory() as session:
        return await session.get(Subscription, sub_id)


async def _get_sub_targets(sub_id: int) -> list[tuple[str, str]]:
    async with db.async_session_factory() as session:
        rows = (
            await session.execute(
                select(SubscriptionTarget)
                .where(SubscriptionTarget.subscription_id == sub_id)
                .order_by(SubscriptionTarget.id.asc())
            )
        ).scalars().all()
        return [(r.target_type, r.target_id) for r in rows]


# ============================================================
# CRUD
# ============================================================


async def _watchable(name: str) -> tuple[str, str]:
    """要监控的玩家：(UUID, 玩家名)。不能监控时说明原因。"""
    require_enabled("player")
    if not name:
        raise ValueError("请填写玩家名")
    uuid, real = await mc_player.identify(name)
    watched = {s["ref_id"] for s in await list_subscriptions() if s["source"] == "player"}
    if uuid not in watched:
        if len(watched) >= watch.MAX_PLAYERS:
            raise ValueError(f"监控的玩家已达上限（{watch.MAX_PLAYERS} 名）")
        await watch.require_visible(uuid)
    return uuid, real


async def _forge_watchable(name: str) -> tuple[str, str]:
    require_enabled("forge")
    if not name:
        raise ValueError("请填写玩家名")
    uuid, real = await mc_player.identify(name)
    watched = {s["ref_id"] for s in await list_subscriptions() if s["source"] == "forge"}
    if uuid not in watched and len(watched) >= forge.MAX_PLAYERS:
        raise ValueError(f"监控的玩家已达上限（{forge.MAX_PLAYERS} 名）")
    return uuid, real


async def add_subscription(
    source: str,
    ref: str = "",
    *,
    owner_qq: str = "",
    targets: list[Any] | None = None,
    events: str | list[str] | None = None,
    config: dict[str, Any] | None = None,
    baseline: bool = True,
    admin: bool = False,
) -> dict[str, Any]:
    """添加订阅：解析项目、验证事件与目标、写库并初始化基线（不推送旧消息）。admin 只由管理后台和 /forgemonitor 传入。"""
    src = normalize_source(source)
    if src in ADMIN_ONLY and not admin:
        raise ValueError(f"「{SOURCE_CONFIG[src]['label']}」只能由管理员在后台添加")
    cfg_src = SOURCE_CONFIG[src]
    ref_raw = (ref or "").strip()
    if src == "hypixel":
        ref_id, ref_name, extra = "skyblock_news", "SkyBlock 更新", {}
    elif src == "skyblock_version":
        ref_id, ref_name, extra = "skyblock_version", "SkyBlock 版本号", {}
    elif src == "hypixel_status":
        ref_id, ref_name, extra = "status", "Hypixel 故障和维护", {}
    elif src == "firesale":
        ref_id, ref_name, extra = "firesale", "Fire Sale", {}
    elif src == "minecraft":
        ref_id, ref_name, extra = "java", "Minecraft 更新", {}
    elif src == "modrinth":
        if not ref_raw:
            raise ValueError("Modrinth 订阅需要项目 URL / ID / slug")
        project = await mr_svc.resolve_project(ref_raw)
        ref_id, ref_name = str(project["id"]), str(project["title"])
        extra = {"project_id": ref_id, "slug": project.get("slug")}
    elif src == "player":
        ref_id, ref_name = await _watchable(ref_raw)
        extra = {}
    elif src == "forge":
        ref_id, ref_name = await _forge_watchable(ref_raw)
        extra = {}
    else:
        if not ref_raw:
            raise ValueError("GitHub 订阅需要仓库 URL 或 owner/repo")
        info = await gh_svc.resolve_repo(ref_raw)
        ref_id, ref_name = str(info["ref_id"]), str(info["name"])
        extra = {"repo_url": info.get("html_url")}

    event_list = parse_events(src, events)
    target_list = normalize_targets(targets)
    conf = dict(config or {})
    conf.setdefault("limit", 10)
    conf.setdefault("interval", int(cfg_src["interval"]))
    conf["interval"] = max(settings.updates_min_check_interval, int(conf["interval"]))
    conf["source"] = src
    conf["note"] = SOURCE_NOTES[src]
    conf.update(extra)
    if baseline:
        conf[_NO_BASELINE] = True  # 成功记下「哪些是旧的」之后才去掉
    owner = str(owner_qq or "")

    async with db.async_session_factory() as session:
        dup = (
            await session.execute(
                select(Subscription).where(
                    Subscription.source == src,
                    Subscription.ref_id == ref_id,
                    Subscription.owner_qq == owner,
                )
            )
        ).scalars().first()
        if dup is not None:
            raise DuplicateSubscriptionError(
                f"已经订阅过 {ref_name}（编号 {dup.id}）"
            )
        sub = Subscription(
            source=src,
            ref_id=ref_id,
            ref_name=ref_name,
            events=",".join(event_list),
            is_paused=False,
            owner_qq=owner,
            config_json=json.dumps(conf, ensure_ascii=False),
            last_content="",
            last_error="",
        )
        session.add(sub)
        await session.flush()
        for ttype, tid in target_list:
            session.add(SubscriptionTarget(subscription_id=sub.id, target_type=ttype, target_id=tid))
        await session.commit()
        sub_id = int(sub.id)

    base_res = await initialize_baseline(sub_id) if baseline else None
    result = await get_subscription(sub_id)
    assert result is not None
    result["baseline"] = base_res
    return result


_NO_BASELINE = "no_baseline"


def _baseline_done(row: Subscription) -> None:
    conf = parse_config(row.config_json)
    if conf.pop(_NO_BASELINE, None):
        row.config_json = json.dumps(conf, ensure_ascii=False)


async def _covered_by_others(sub: Subscription, now: datetime) -> bool:
    async with db.async_session_factory() as session:
        found = await session.execute(
            select(Subscription.id)
            .where(
                Subscription.source == sub.source,
                Subscription.ref_id == sub.ref_id,
                Subscription.id != sub.id,
                Subscription.is_paused.is_(False),
                Subscription.last_error == "",
                Subscription.last_checked_at > now - timedelta(days=1),
            )
            .limit(1)
        )
        return found.first() is not None


async def initialize_baseline(sub_id: int) -> dict[str, Any]:
    """记录当前最新 N 条事件作为历史基线，不推送，避免新订阅刷屏。"""
    sub = await _get_sub_row(sub_id)
    if sub is None:
        return {"ok": False, "error": "订阅不存在"}
    started = time.time()
    now = utcnow()
    if await _covered_by_others(sub, now):
        # 别人已在正常订阅同一个项目：历史基线早就有了。这里若再写一次，会把上次检查之后
        # 刚出现的新内容也当成“旧消息”，导致其他订阅者收不到
        async with db.async_session_factory() as session:
            row = await session.get(Subscription, sub_id)
            if row is not None:
                row.last_checked_at = now
                row.last_error = ""
                _baseline_done(row)
                await session.commit()
        return {"ok": True, "fetched": 0, "stored": 0, "notified": 0, "shared": True}
    cfg = parse_config(sub.config_json)
    base_limit = max(
        10,
        int(cfg.get("limit") or 10),
        int(settings.updates_baseline_events or 0),
    )
    try:
        items = await _fetch_events(sub, force=True, limit=base_limit)
    except Exception as e:  # noqa: BLE001
        await _mark_check_error(sub_id, e)
        await _write_fetch_log(sub_id, sub.source, sub.ref_id, 0, 0, started, "error", repr(e))
        return {"ok": False, "error": repr(e)}
    items = [it for it in items if it.ref_id == sub.ref_id]
    items.sort(key=lambda x: x.published_at or 0, reverse=True)
    # 重要：基线保存当前抓取到的全部条目，避免下次检查把其余旧条误判为新事件并补推
    baseline_items = items
    stored = 0
    async with db.async_session_factory() as session:
        existing: set[str] = set()
        if baseline_items:
            rows = (
                await session.execute(
                    select(UpdateEvent.event_key).where(
                        UpdateEvent.source == sub.source,
                        UpdateEvent.ref_id == sub.ref_id,
                        UpdateEvent.event_key.in_([it.event_key for it in baseline_items]),
                    )
                )
            ).all()
            existing = {r[0] for r in rows}
        for it in baseline_items:
            if it.event_key in existing:
                continue
            session.add(_new_event_row(it, now))
            stored += 1
        row = await session.get(Subscription, sub_id)
        if row is not None:
            row.last_checked_at = now
            row.last_error = ""
            _baseline_done(row)
            if baseline_items:
                row.last_content = baseline_items[0].event_key
                row.last_event_at = baseline_items[0].published_at or now
        await session.commit()
    await _write_fetch_log(sub_id, sub.source, sub.ref_id, len(items), stored, started, "baseline", "")
    return {"ok": True, "fetched": len(items), "stored": stored, "notified": 0}


async def get_subscription(sub_id: int) -> dict[str, Any] | None:
    sub = await _get_sub_row(sub_id)
    if sub is None:
        return None
    out = _row_to_dict(sub)
    out["targets"] = [{"target_type": t, "target_id": i} for t, i in await _get_sub_targets(sub_id)]
    out["interval"] = effective_interval(out)
    return out


async def list_subscriptions(owner_qq: str | None = None, active_only: bool = False) -> list[dict[str, Any]]:
    async with db.async_session_factory() as session:
        stmt = select(Subscription).order_by(Subscription.id.asc())
        if owner_qq:
            stmt = stmt.where(Subscription.owner_qq == str(owner_qq))
        if active_only:
            stmt = stmt.where(Subscription.is_paused.is_(False))
        subs = (await session.execute(stmt)).scalars().all()
        if not subs:
            return []
        ids = [s.id for s in subs]
        trows = (
            await session.execute(select(SubscriptionTarget).where(SubscriptionTarget.subscription_id.in_(ids)))
        ).scalars().all()
    tmap: dict[int, list[dict[str, str]]] = defaultdict(list)
    for t in trows:
        tmap[t.subscription_id].append({"target_type": t.target_type, "target_id": t.target_id})
    out = []
    for s in subs:
        d = _row_to_dict(s)
        d["targets"] = tmap.get(s.id, [])
        d["interval"] = effective_interval(d)
        out.append(d)
    return out


async def update_subscription(
    sub_id: int,
    *,
    events: str | list[str] | None = None,
    interval: int | None = None,
    paused: bool | None = None,
) -> dict[str, Any] | None:
    async with db.async_session_factory() as session:
        row = await session.get(Subscription, sub_id)
        if row is None:
            return None
        if events is not None:
            row.events = ",".join(parse_events(row.source, events))
        cfg = parse_config(row.config_json)
        if interval is not None and row.source not in LIVE:
            val = int(interval)
            if val and val < settings.updates_min_check_interval:
                raise ValueError(f"interval 不能小于 {settings.updates_min_check_interval} 秒")
            cfg["interval"] = val or max(settings.updates_min_check_interval, int(SOURCE_CONFIG[row.source]["interval"]))  # 0 是恢复默认
        row.config_json = json.dumps(cfg, ensure_ascii=False)
        if paused is not None:
            row.is_paused = bool(paused)
        await session.commit()
    return await get_subscription(sub_id)


async def pause_subscription(sub_id: int, paused: bool = True) -> bool:
    async with db.async_session_factory() as session:
        row = await session.get(Subscription, sub_id)
        if row is None:
            return False
        row.is_paused = bool(paused)
        await session.commit()
    return True


async def delete_subscription(sub_id: int) -> bool:
    async with db.async_session_factory() as session:
        row = await session.get(Subscription, sub_id)
        if row is None:
            return False
        await session.execute(sa_delete(SubscriptionTarget).where(SubscriptionTarget.subscription_id == sub_id))
        await session.execute(sa_delete(UpdateFetchLog).where(UpdateFetchLog.subscription_id == sub_id))
        await session.delete(row)
        await session.commit()
    return True


async def add_target(sub_id: int, target_type: str, target_id: str) -> list[dict[str, str]] | None:
    if await _get_sub_row(sub_id) is None:
        return None
    ttype, tid = normalize_targets([(target_type, target_id)])[0]
    async with db.async_session_factory() as session:
        exists = (
            await session.execute(
                select(SubscriptionTarget).where(
                    SubscriptionTarget.subscription_id == sub_id,
                    SubscriptionTarget.target_type == ttype,
                    SubscriptionTarget.target_id == tid,
                )
            )
        ).scalars().first()
        if exists is None:
            session.add(SubscriptionTarget(subscription_id=sub_id, target_type=ttype, target_id=tid))
            await session.commit()
    return [{"target_type": t, "target_id": i} for t, i in await _get_sub_targets(sub_id)]


async def remove_target(sub_id: int, target_type: str, target_id: str) -> list[dict[str, str]] | None:
    if await _get_sub_row(sub_id) is None:
        return None
    async with db.async_session_factory() as session:
        await session.execute(
            sa_delete(SubscriptionTarget).where(
                SubscriptionTarget.subscription_id == sub_id,
                SubscriptionTarget.target_type == target_type.strip().lower(),
                SubscriptionTarget.target_id == str(target_id).strip(),
            )
        )
        await session.commit()
    return [{"target_type": t, "target_id": i} for t, i in await _get_sub_targets(sub_id)]


# ============================================================
# 抓取与检查
# ============================================================


async def _fetch_events(sub: Subscription, force: bool, limit: int = 10) -> list[UpdateItem]:
    src = sub.source
    require_enabled(src)  # 关闭后，手动检查也不查询
    if src == "hypixel":
        return await hypixel_svc.fetch_news(force=force)
    if src == "skyblock_version":
        return await hypixel_svc.fetch_version()
    if src == "hypixel_status":
        return await hypixel_svc.fetch_status(force=force)
    if src == "firesale":
        return await boards.fetch_firesales(force=force)
    if src == "minecraft":
        return await mc_svc.fetch_versions(force=force, limit=max(1, min(30, limit)))
    if src == "modrinth":
        return await mr_svc.fetch_versions(sub.ref_id, limit=max(1, min(30, limit)), force=force)
    if src == "github":
        return await gh_svc.fetch_releases(sub.ref_id, limit=max(1, min(30, limit)), force=force)
    if src == "player":
        return await watch.fetch(sub.ref_id, sub.ref_name)
    if src == "forge":
        return await forge.fetch(sub.ref_id, sub.ref_name, force=force)
    raise ValueError(f"不支持的订阅来源：{src}")


async def _sub_lock(sub_id: int) -> asyncio.Lock:
    async with _locks_guard:
        lock = _locks.get(sub_id)
        if lock is None:
            lock = asyncio.Lock()
            _locks[sub_id] = lock
        return lock


async def check_subscription(
    sub_id: int,
    *,
    force: bool = True,
    notify: bool = True,
    fetch_limit: int | None = None,
    deliver: bool = True,
) -> dict[str, Any]:
    """检查单个订阅：抓取→新事件落库→推送给订阅了同一项目的所有人。

    新事件全局只记录一次，所以必须在发现它的这一次就通知全部订阅；
    只通知当前这个订阅的话，其他人再检查时它已经是“旧事件”，永远收不到。
    """
    lock = await _sub_lock(sub_id)
    async with lock:
        sub = await _get_sub_row(sub_id)
        if sub is None:
            return {"ok": False, "error": "订阅不存在"}
        started = time.time()
        now = utcnow()
        cfg = parse_config(sub.config_json)
        if cfg.get(_NO_BASELINE):  # 添加时没有读到：现在看到的都是旧消息，不推送
            return {"new_events": 0, "matched_events": 0, "existing": 0, **await initialize_baseline(sub_id), "subscription_id": sub_id, "duration_ms": int((time.time() - started) * 1000)}
        limit = int(fetch_limit or cfg.get("limit") or 10)
        try:
            items = await _fetch_events(sub, force=force, limit=limit)
        except Exception as e:  # noqa: BLE001
            await _mark_check_error(sub_id, e)
            await _write_fetch_log(sub_id, sub.source, sub.ref_id, 0, 0, started, "error", repr(e))
            return {"ok": False, "subscription_id": sub_id, "error": repr(e)}
        items = [it for it in items if it.ref_id == sub.ref_id]
        new_events: list[UpdateEvent] = []
        new_items: list[tuple[UpdateEvent, dict[str, Any]]] = []
        existing_count = 0
        allowed = [e for e in (sub.events or "").split(",") if e]

        async with db.async_session_factory() as session:
            rows = (
                await session.execute(
                    select(UpdateEvent.event_key).where(
                        UpdateEvent.source == sub.source,
                        UpdateEvent.ref_id == sub.ref_id,
                        UpdateEvent.event_key.in_([it.event_key for it in items]),
                    )
                )
            ).all()
            existing_keys = {r[0] for r in rows}
            prev_by_vid: dict[str, UpdateEvent] = {}
            if sub.source == "modrinth":
                vids = {
                    str(it.details.get("version_id"))
                    for it in items
                    if it.details.get("version_id") and it.event_key not in existing_keys
                }
                for vid in vids:
                    prev = (
                        await session.execute(
                            select(UpdateEvent)
                            .where(
                                UpdateEvent.source == "modrinth",
                                UpdateEvent.ref_id == sub.ref_id,
                                UpdateEvent.event_key.like(f"v:{vid}:%"),
                            )
                            .order_by(UpdateEvent.id.desc())
                            .limit(1)
                        )
                    ).scalars().first()
                    if prev is not None:
                        prev_by_vid[vid] = prev

            for it in reversed(items):  # 旧 → 新，保证推送顺序
                if it.event_key in existing_keys:
                    existing_count += 1
                    continue
                category = it.category
                title = it.title
                summary = it.summary
                if sub.source == "modrinth":
                    vid = str(it.details.get("version_id") or "")
                    prev = prev_by_vid.get(vid)
                    if prev is not None:
                        prev_d = _safe_json_dict(prev.details_json)
                        cl_changed = str(prev_d.get("changelog") or "") != str(it.details.get("changelog") or "")
                        tag_changed = any(
                            prev_d.get(k) != it.details.get(k)
                            for k in ("game_versions", "loaders", "version_type", "version_number")
                        ) or prev_d.get("files") != it.details.get("files")
                        if cl_changed:
                            category = "changelog"
                            title = f"{title}（更新日志变更）"
                            summary = "Modrinth 版本更新日志发生变化：" + summary
                        elif tag_changed:
                            category = "tags"
                            title = f"{title}（版本/标签变更）"
                            summary = "Modrinth 版本/标签信息发生变化：" + summary
                new_item = UpdateItem(
                    source=it.source,
                    ref_id=it.ref_id,
                    event_key=it.event_key,
                    category=category,
                    title=title,
                    summary=summary,
                    raw_content=it.raw_content,
                    url=it.url,
                    published_at=it.published_at,
                    details={**(it.details or {}), "original_category": it.category},
                )
                row = _new_event_row(new_item, now)
                existing_keys.add(it.event_key)
                new_events.append(row)
                new_items.append((row, it.details or {}))
            same_project = select(Subscription).where(
                Subscription.source == sub.source,
                Subscription.ref_id == sub.ref_id,
                or_(Subscription.id == sub_id, Subscription.is_paused.is_(False)),
            )
            followers = (await session.execute(same_project)).scalars().all()
            audiences = [
                (int(f.id), f.ref_name, [e for e in (f.events or "").split(",") if e]) for f in followers if not f.is_paused
            ]

        # 先把所有目标排进队列，再记下「已经处理过」：中途重启时，下次会重新发现，已经排过的不会重复
        pushes: list[tuple[str, str, str, str, str]] = []
        for follower_id, ref_name, wanted in audiences if notify and new_items else []:
            targets = await _get_sub_targets(follower_id)
            for ev_row in [ev for ev, details in new_items if targets and _event_matches(sub.source, wanted, ev.category, details)]:
                content = await render_update(_event_to_push(ev_row), ref_name)
                event_id = f"update:{ev_row.source}:{ev_row.ref_id}:{ev_row.event_key}"
                priority = "high" if ev_row.category in ("release", "incident", "new_version") else "normal"
                pushes += [(event_id, ttype, tid, content, priority) for ttype, tid in targets]
        queued = [p for p in pushes if await notifier.enqueue(*p[:4], priority=p[4])]

        async with db.async_session_factory() as session:
            known = select(UpdateEvent.event_key).where(
                UpdateEvent.source == sub.source, UpdateEvent.ref_id == sub.ref_id, UpdateEvent.event_key.in_([ev.event_key for ev in new_events])
            )
            stored = set((await session.execute(known)).scalars())
            session.add_all(ev for ev in new_events if ev.event_key not in stored)
            # 同一项目的其他订阅这次也算检查过了，不必各自再抓一遍
            followers = (await session.execute(same_project)).scalars().all()
            newest = max(items, key=lambda x: x.published_at or datetime.min) if items else None
            for row in followers:
                row.last_checked_at = now
                row.last_error = ""
                if newest is not None:
                    row.last_content = newest.event_key
                    row.last_event_at = newest.published_at or row.last_event_at
            try:
                await session.commit()
            except IntegrityError:  # 另一个进程同时检查了同一个项目，已经记下；推送不会重复
                logger.info("update_events_stored_elsewhere", sub_id=sub_id)

        matched_new = [ev for ev, details in new_items if _event_matches(sub.source, allowed, ev.category, details)]

        notified = 0
        for event_id, ttype, tid, content, priority in queued:
            notified += not deliver or await notifier.send(event_id, ttype, tid, content, priority=priority)
        if items or sub.source != "player":  # 玩家每分钟检查一次，没有变化就不记录
            await _write_fetch_log(sub_id, sub.source, sub.ref_id, len(items), len(new_events), started, "ok", "")
        logger.info(
            "subscription_checked",
            sub_id=sub_id,
            source=sub.source,
            fetched=len(items),
            new_events=len(new_events),
            matched=len(matched_new),
            notified=notified,
        )
        return {
            "ok": True,
            "subscription_id": sub_id,
            "fetched": len(items),
            "new_events": len(new_events),
            "matched_events": len(matched_new),
            "notified": notified,
            "existing": existing_count,
            "duration_ms": int((time.time() - started) * 1000),
        }


def _event_to_push(ev: UpdateEvent) -> dict[str, Any]:
    keys = ("source", "ref_id", "event_key", "category", "title", "summary", "raw_content", "url", "published_at")
    return {**{k: getattr(ev, k) for k in keys}, "details": _safe_json_dict(ev.details_json)}


async def _mark_check_error(sub_id: int, error: Exception) -> None:
    try:
        async with db.async_session_factory() as session:
            row = await session.get(Subscription, sub_id)
            if row is not None:
                row.last_checked_at = utcnow()
                row.last_error = repr(error)[:1000]
                await session.commit()
    except Exception:  # noqa: BLE001
        pass


async def _write_fetch_log(
    sub_id: int, source: str, ref_id: str, fetched: int, new_events: int, started: float, status: str, error: str
) -> None:
    try:
        async with db.async_session_factory() as session:
            session.add(
                UpdateFetchLog(
                    subscription_id=sub_id,
                    source=source,
                    ref_id=ref_id,
                    checked_at=utcnow(),
                    status=status,
                    fetched_count=int(fetched),
                    new_events=int(new_events),
                    duration_ms=int((time.time() - started) * 1000),
                    error=error[:1000],
                )
            )
            await session.commit()
    except Exception as e:  # noqa: BLE001
        logger.debug("subscription_fetch_log_failed", error=repr(e))


async def _live_due(sub: dict[str, Any]) -> bool:
    return enabled(sub["source"]) and (sub["source"] != "forge" or await forge.needs_check(sub["ref_id"]))


async def run_due_subscriptions(players: bool = False) -> dict[str, Any]:
    """后台调度：检查到期的未暂停订阅（受每日流量预算约束）。玩家上下线和锻造看得比较勤，单独一个任务。"""
    if http_manager.budget_exceeded():
        return {"skipped": True, "reason": "budget_exceeded"}
    subs = await list_subscriptions(active_only=True)
    now = utcnow()
    checked = ok = errors = new_total = notified_total = 0
    done: set[tuple[str, str]] = set()  # 同一项目一轮只抓一次，结果会通知所有订阅者
    for sub in subs:
        if (sub["source"] in LIVE) != players or (sub["source"], sub["ref_id"]) in done:
            continue
        if players and not await _live_due(sub):
            continue
        interval = 0 if sub["source"] == "forge" else effective_interval(sub)
        last = sub.get("last_checked_at")
        if last is not None and (now - last).total_seconds() < interval - 15:  # 任务每次触发会有几秒误差
            continue
        res = await check_subscription(int(sub["id"]), force=False, notify=True)
        checked += 1
        if res.get("ok"):
            done.add((sub["source"], sub["ref_id"]))
            ok += 1
            new_total += int(res.get("new_events") or 0)
            notified_total += int(res.get("notified") or 0)
        else:
            errors += 1
    return {"checked": checked, "ok": ok, "errors": errors, "new_events": new_total, "notified": notified_total}


# ============================================================
# 历史 / 日志 / 重推 / 统计
# ============================================================


async def history_events(
    *,
    subscription_id: int | None = None,
    source: str | None = None,
    ref_id: str | None = None,
    category: str | None = None,
    limit: int = 20,
    include_raw: bool = False,
) -> list[dict[str, Any]]:
    try:
        if subscription_id is not None:
            sub = await _get_sub_row(subscription_id)
            if sub is None:
                return []
            source, ref_id = sub.source, sub.ref_id
        async with db.async_session_factory() as session:
            stmt = select(UpdateEvent).order_by(UpdateEvent.id.desc()).limit(max(1, min(100, limit)))
            if source:
                stmt = stmt.where(UpdateEvent.source == normalize_source(source))
            if ref_id:
                stmt = stmt.where(UpdateEvent.ref_id == ref_id)
            if category:
                stmt = stmt.where(UpdateEvent.category == category)
            rows = (await session.execute(stmt)).scalars().all()
            return [_event_to_dict(r, include_raw=include_raw) for r in rows]
    except Exception as e:  # noqa: BLE001
        logger.warning("update_history_failed", error=repr(e))
        return []


async def get_event(event_db_id: int) -> dict[str, Any] | None:
    async with db.async_session_factory() as session:
        row = await session.get(UpdateEvent, event_db_id)
        return _event_to_dict(row, include_raw=True) if row is not None else None


async def fetch_logs(subscription_id: int | None = None, limit: int = 30) -> list[dict[str, Any]]:
    try:
        async with db.async_session_factory() as session:
            stmt = select(UpdateFetchLog).order_by(UpdateFetchLog.id.desc()).limit(max(1, min(200, limit)))
            if subscription_id is not None:
                stmt = stmt.where(UpdateFetchLog.subscription_id == subscription_id)
            rows = (await session.execute(stmt)).scalars().all()
            return [
                {
                    "id": r.id,
                    "subscription_id": r.subscription_id,
                    "source": r.source,
                    "ref_id": r.ref_id,
                    "checked_at": r.checked_at,
                    "status": r.status,
                    "fetched_count": r.fetched_count,
                    "new_events": r.new_events,
                    "duration_ms": r.duration_ms,
                    "error": r.error,
                }
                for r in rows
            ]
    except Exception as e:  # noqa: BLE001
        logger.warning("update_fetch_logs_failed", error=repr(e))
        return []


async def resend_event(
    event_db_id: int, *, subscription_id: int | None = None, deliver: bool = True
) -> dict[str, Any]:
    """手动重推历史事件（force 重置去重，不依赖订阅检查）。"""
    ev = await get_event(event_db_id)
    if ev is None:
        return {"ok": False, "error": "事件不存在"}
    targets: list[tuple[str, str]] = []
    label = ""
    if subscription_id is not None:
        sub = await get_subscription(subscription_id)
        if sub is None:
            return {"ok": False, "error": "订阅不存在"}
        targets = [(t["target_type"], t["target_id"]) for t in sub.get("targets") or []]
        label = sub.get("ref_name") or ""
    else:
        for s in await list_subscriptions():
            if s["source"] == ev["source"] and s["ref_id"] == ev["ref_id"]:
                label = label or s["ref_name"]
                for t in s.get("targets") or []:
                    pair = (t["target_type"], t["target_id"])
                    if pair not in targets:
                        targets.append(pair)
    if not targets:
        return {"ok": False, "error": "没有可推送的目标（请先添加目标或指定订阅）"}
    content = await render_update(ev, label)
    event_id = f"update:{ev['source']}:{ev['ref_id']}:{ev['event_key']}"
    sent = 0
    prio = "high" if ev.get("category") in ("release", "incident", "new_version") else "normal"
    for ttype, tid in targets:
        if deliver:
            ok = await notifier.send(event_id, ttype, tid, content, priority=prio, force=True)
        else:
            ok = await notifier.enqueue(event_id, ttype, tid, content, priority=prio, force=True)
        if ok:
            sent += 1
    return {"ok": True, "sent": sent, "targets": len(targets)}


async def test_push(sub_id: int) -> dict[str, Any] | None:
    """推送测试：把最近一条更新发给这个订阅的所有目标，不影响以后的推送。"""
    sub = await get_subscription(sub_id)
    if sub is None:
        return None
    latest = (await history_events(subscription_id=sub_id, limit=1)) or [{"source": sub["source"], "title": sub["ref_name"], "category": (sub["events"] or "").split(",")[0]}]
    return await notifier.enqueue_test(f"sub:{sub_id}", sub["targets"], await render_update(latest[0], sub["ref_name"]))


def sources_meta() -> list[dict[str, Any]]:
    return [
        {
            "source": k,
            "label": v["label"],
            "events": v["events"],
            "default_events": v["default_events"],
            "default_interval": v["interval"],
            "needs_ref": v["needs_ref"],
            "enabled": enabled(k),
            "admin_only": k in ADMIN_ONLY,
            "note": SOURCE_NOTES.get(k, ""),
        }
        for k, v in SOURCE_CONFIG.items()
    ]


async def stats() -> dict[str, Any]:
    try:
        async with db.async_session_factory() as session:
            sub_count = (await session.execute(select(func.count(Subscription.id)))).scalar() or 0
            active = (
                await session.execute(
                    select(func.count(Subscription.id)).where(Subscription.is_paused.is_(False))
                )
            ).scalar() or 0
            events = (await session.execute(select(func.count(UpdateEvent.id)))).scalar() or 0
            logs = (await session.execute(select(func.count(UpdateFetchLog.id)))).scalar() or 0
            by_source_rows = (
                await session.execute(select(Subscription.source, func.count(Subscription.id)).group_by(Subscription.source))
            ).all()
        return {
            "subscriptions": int(sub_count),
            "active": int(active),
            "events": int(events),
            "fetch_logs": int(logs),
            "by_source": {s: int(c) for s, c in by_source_rows},
            "sources": sources_meta(),
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("subscription_stats_failed", error=repr(e))
        return {"subscriptions": 0, "active": 0, "events": 0, "fetch_logs": 0, "by_source": {}, "sources": sources_meta()}

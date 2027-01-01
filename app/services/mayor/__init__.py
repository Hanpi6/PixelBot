"""Hypixel SkyBlock 市长 / 选举 / 特殊市长服务。

数据来源：Hypixel 官方 API ``/v2/resources/skyblock/election``（实时选举数据）
- 当前市长、Perks、Minister、当前任期
- 进行中选举的候选人得票与占比（按票数降序）
- 选举时间 / 特殊市长轮换：按 SkyBlock 日历（1 SkyBlock 年 = 124 现实小时，1 日 = 20 分钟）
  以官方选举时间锚点换算为 UTC+8。锚点：SkyBlock Year 534 Late Summer 27 00:00 = 2026-12-28 10:15 CST。
  特殊市长规律：年份能被 8 整除的选举出场，顺序、例外和能力在 app/gamedata/mayors.json。
- 选举结果推送订阅：群 / 私聊目标保存在 mayor_notify_subscriptions；
  新市长当选（任期的 election_year 或姓名变化）经统一通知中心推送；首次运行只存基线不推送。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

import app.database as db
from app.core import persistent_cache as pc
from app.core.config.settings import settings
from app.core.exceptions import APINotFoundError
from app.services.hypixel.public import fetch_public
from app.core.timeutil import fmt_time, from_ms, utcnow
from app.database.models_auth import SystemSetting
from app.database.models_ops import MayorNotifySubscription
from app.gamedata import load

logger = structlog.get_logger("mayor")

# ---------- SkyBlock 日历 ----------
SB_DAY_REAL_SECONDS = 20 * 60  # 1 SkyBlock 日 = 20 分钟
SB_MONTH_DAYS = 31
SB_YEAR_DAYS = 12 * SB_MONTH_DAYS  # 372
MONTH_NAMES = [
    "Early Spring",
    "Spring",
    "Late Spring",
    "Early Summer",
    "Summer",
    "Late Summer",
    "Early Autumn",
    "Autumn",
    "Late Autumn",
    "Early Winter",
    "Winter",
    "Late Winter",
]
MONTH_LATE_SUMMER = 5
MONTH_LATE_SPRING = 2
# Year 534 Late Summer 27 00:00 → 2026-12-28 10:15 UTC+8 = 2026-12-28 02:15 UTC
_ANCHOR_UTC = datetime(2026, 12, 28, 2, 15, tzinfo=timezone.utc)
_ANCHOR_ABS_DAY = 534 * SB_YEAR_DAYS + MONTH_LATE_SUMMER * SB_MONTH_DAYS + 26

_SPECIAL = load("mayors")["special"]
UNKNOWN = "未公布"  # 轮到的人已经不再参选，官方还没有公布换成谁

_STATE_KEY = "internal:mayor_state"
_ELECTION_CACHE_KEY = "skyblock:election"
_COLOR_RE = re.compile(r"§.")


def strip_colors(text: Any) -> str:
    return _COLOR_RE.sub("", str(text or "")).strip()


# ---------- 日历换算 ----------


def _sb_abs_day(year: int, month: int, day: int) -> int:
    return int(year) * SB_YEAR_DAYS + int(month) * SB_MONTH_DAYS + (int(day) - 1)


def day_start(abs_day: float) -> datetime:
    """SkyBlock 的某一天（从第 0 年算起的天数）在现实什么时候开始，UTC。"""
    return _ANCHOR_UTC + timedelta(seconds=(abs_day - _ANCHOR_ABS_DAY) * SB_DAY_REAL_SECONDS)


def _fmt_ts(dt_utc: datetime) -> str:
    naive = dt_utc.astimezone(timezone.utc).replace(tzinfo=None)
    return fmt_time(naive)


def skyblock_now(now_utc: datetime | None = None) -> dict[str, Any]:
    """现实时间 → SkyBlock 日历（年/月/日/时刻/文本）。"""
    now = now_utc or utcnow()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    abs_day = _ANCHOR_ABS_DAY + (now - _ANCHOR_UTC).total_seconds() / SB_DAY_REAL_SECONDS
    total_day = int(abs_day // 1)
    frac = abs_day - total_day
    year = total_day // SB_YEAR_DAYS
    rem = total_day % SB_YEAR_DAYS
    month = rem // SB_MONTH_DAYS
    day = rem % SB_MONTH_DAYS + 1
    hour_float = frac * 24.0
    hour = int(hour_float)
    minute = int((hour_float - hour) * 60)
    month_name = MONTH_NAMES[month % 12]
    now_text = fmt_time(now.astimezone(timezone.utc).replace(tzinfo=None))
    sb_short = f"第 {year} 年 · {month_name} {day} {hour:02d}:{minute:02d}"
    return {
        "year": year,
        "month": month,
        "month_name": month_name,
        "day": day,
        "hour": hour,
        "minute": minute,
        "abs_day": abs_day,
        "short_text": sb_short,
        "text": f"{now_text} · SkyBlock {sb_short}",
    }


def election_window(year: int) -> tuple[datetime, datetime]:
    """选举年份 year 的投票窗口（UTC）：Late Summer 27 开票 → 次年 Late Spring 27 结束。"""
    open_day = _sb_abs_day(int(year), MONTH_LATE_SUMMER, 27)
    close_day = _sb_abs_day(int(year) + 1, MONTH_LATE_SPRING, 27)
    return day_start(open_day), day_start(close_day)


def special_mayor_for_year(year: int) -> str | None:
    """这一届的特殊市长；不是特殊年份返回 None，人选不明返回 UNKNOWN。"""
    turn, rest = divmod(int(year) - _SPECIAL["first_year"], _SPECIAL["every"])
    if rest or turn < 0:
        return None
    if name := _SPECIAL["exceptions"].get(str(year)):
        return name
    name = _SPECIAL["order"][turn % len(_SPECIAL["order"])]
    return name if year <= _SPECIAL["last_year"].get(name, year) else UNKNOWN


def left_text(until: datetime, now: datetime) -> str:
    """还有多久，例如「3 天 7 小时 5 分 20 秒」。"""
    total = max(0, int((until - now).total_seconds()))
    parts = [(total // 86400, "天"), (total // 3600 % 24, "小时"), (total // 60 % 60, "分"), (total % 60, "秒")]
    first = next((i for i, (n, _) in enumerate(parts) if n), 3)
    return " ".join(f"{n} {unit}" for n, unit in parts[first:])


def _special_ctx(year: int, now: datetime) -> dict[str, Any]:
    name = special_mayor_for_year(year) or UNKNOWN
    open_dt, close_dt = election_window(year)
    perks = _SPECIAL["perks"].get(name, [])
    ongoing = open_dt <= now <= close_dt
    return {
        "year": year,
        "name": name,
        "known": name != UNKNOWN,
        "description": "、".join(p[0] for p in perks),
        "perks": [{"name": n, "description": d} for n, d in perks],
        "open_text": _fmt_ts(open_dt),
        "close_text": _fmt_ts(close_dt),
        "wait_text": left_text(close_dt if ongoing else open_dt, now),
        "takes_office_text": f"SkyBlock 第 {year + 1} 年",
        "is_next": False,
        "is_ongoing": ongoing,
    }


def upcoming_specials(
    now_utc: datetime | None = None, *, count: int = 4, skip_years: set[int] | None = None
) -> list[dict[str, Any]]:
    """接下来 count 位特殊市长（含正在选举中的特殊年；跳过已结束的）。"""
    now = now_utc or utcnow()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    skip = skip_years or set()
    year_now = skyblock_now(now)["year"]
    n = ((int(year_now) + 7) // 8) * 8
    if n < 96:
        n = 96
    # 若当前年份的特殊选举窗口还未结束则保留（即使日历已进入下一年）
    prev = n - 8
    if prev >= 96 and election_window(prev)[1] > now:
        n = prev
    out: list[dict[str, Any]] = []
    next_marked = False
    guard = 0
    while len(out) < count and guard < 200:
        guard += 1
        if n in skip:
            n += 8
            continue
        _, close_dt = election_window(n)
        if close_dt <= now:
            n += 8
            continue
        item = _special_ctx(n, now)
        if not item["is_ongoing"] and not next_marked:
            item["is_next"] = True
            next_marked = True
        out.append(item)
        n += 8
    return out


# ---------- Hypixel 选举数据 ----------


def _normalize_perks(raw: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for p in raw or []:
        if not isinstance(p, dict):
            continue
        out.append({"name": strip_colors(p.get("name")), "description": strip_colors(p.get("description")), "minister": bool(p.get("minister"))})
    return out


def _normalize_candidates(raw: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in raw or []:
        if not isinstance(c, dict):
            continue
        try:
            votes = int(c.get("votes") or 0)
        except (TypeError, ValueError):
            votes = 0
        out.append(
            {
                "key": str(c.get("key") or ""),
                "name": str(c.get("name") or "?"),
                "votes": votes,
                "perks": _normalize_perks(c.get("perks")),
            }
        )
    return out


def normalize_election(data: dict[str, Any]) -> dict[str, Any]:
    """标准化 Hypixel /v2/resources/skyblock/election 响应。"""
    raw_mayor = data.get("mayor") or {}
    if not isinstance(raw_mayor, dict) or not raw_mayor.get("name"):
        raise APINotFoundError("Hypixel API 未返回当前市长数据")
    minister = None
    raw_min = raw_mayor.get("minister")
    if isinstance(raw_min, dict) and raw_min:
        perk = raw_min.get("perk") if isinstance(raw_min.get("perk"), dict) else {}
        minister = {
            "name": str(raw_min.get("name") or ""),
            "perk_name": strip_colors(perk.get("name") or raw_min.get("name")),
            "perk_description": strip_colors(perk.get("description")),
        }
    try:
        elected_year = int((raw_mayor.get("election") or {}).get("year") or 0)
    except (TypeError, ValueError):
        elected_year = 0
    current_raw = data.get("current") if isinstance(data.get("current"), dict) else {}
    candidates = _normalize_candidates(current_raw.get("candidates"))
    try:
        current_year = int(current_raw.get("year") or 0)
    except (TypeError, ValueError):
        current_year = 0
    current = (
        {
            "year": current_year,
            "candidates": candidates,
            "total_votes": sum(c["votes"] for c in candidates),
        }
        if (current_year or candidates)
        else None
    )
    last_updated = from_ms(data.get("lastUpdated")) if data.get("lastUpdated") else None
    return {
        "mayor": {
            "key": str(raw_mayor.get("key") or ""),
            "name": strip_colors(raw_mayor.get("name")),
            "perks": _normalize_perks(raw_mayor.get("perks")),
            "minister": minister,
            "election_year": elected_year,
            "candidates": _normalize_candidates((raw_mayor.get("election") or {}).get("candidates")),
        },
        "current": current,
        "last_updated": last_updated,
        "fetched_at": utcnow(),
    }


async def get_election(*, force: bool = False) -> dict[str, Any]:
    """获取选举数据（Hypixel API + 短期持久缓存，默认 120 秒）。"""
    ttl = max(30, int(settings.mayor_cache_ttl or 120))

    async def fetch() -> tuple[bytes, dict[str, Any]]:
        return await fetch_public("/v2/resources/skyblock/election")

    return normalize_election(
        await pc.get_or_fetch(_ELECTION_CACHE_KEY, ttl, fetch, force=force)
    )


# ---------- 输出上下文 ----------


def _candidate_rows(candidates: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    ordered = sorted(candidates, key=lambda c: -int(c.get("votes") or 0))
    total = sum(int(c.get("votes") or 0) for c in ordered)
    rows: list[dict[str, Any]] = []
    for i, c in enumerate(ordered, 1):
        votes = int(c.get("votes") or 0)
        pct = round(votes / total * 100.0, 1) if total > 0 else 0.0
        rows.append(
            {
                "rank": i,
                "name": c.get("name") or "?",
                "votes": votes,
                "votes_text": f"{votes:,}",
                "pct": pct,
                "pct_text": f"{pct:.1f}%",
                "is_leader": i == 1 and votes > 0,
                "perks": c.get("perks") or [],
            }
        )
    return rows, total


def _next_special_ctx(
    now: datetime, *, skip_years: set[int] | None = None
) -> dict[str, Any] | None:
    items = upcoming_specials(now, count=1, skip_years=skip_years)
    return items[0] if items else None


def _mayor_ctx(data: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cal = skyblock_now(now)
    mayor = data["mayor"]
    current = data.get("current") or {}
    election_year = int(current.get("year") or 0) or int(mayor.get("election_year") or 0) + 1
    open_dt, close_dt = election_window(election_year)
    is_open = open_dt <= now <= close_dt
    if now < open_dt:
        status_text = f"尚未开始，将于 {_fmt_ts(open_dt)} 开始"
    elif now <= close_dt:
        status_text = f"进行中，截止 {_fmt_ts(close_dt)}"
    else:
        status_text = f"已结束（{_fmt_ts(close_dt)}）"
    rows, total_votes = _candidate_rows(current.get("candidates") or [])
    last_rows, last_votes = _candidate_rows(mayor.get("candidates") or [])
    start_dt = election_window(election_year - 1)[1]
    updated = data.get("last_updated")
    updated_text = fmt_time(updated or now.astimezone(timezone.utc).replace(tzinfo=None))
    return {
        "calendar_text": cal["text"],
        "mayor_name": mayor["name"],
        "mayor_key": mayor.get("key") or "",
        "elected_year": mayor.get("election_year") or 0,
        "perks": mayor.get("perks") or [],
        "minister": mayor.get("minister"),
        "term_start_text": _fmt_ts(start_dt),
        "term_end_text": _fmt_ts(close_dt),
        "term_left_text": left_text(close_dt, now),
        "term_pct": max(0.0, min(100.0, (now - start_dt) / (close_dt - start_dt) * 100)),
        "open_pct": (open_dt - start_dt) / (close_dt - start_dt) * 100,
        "election_open_text": _fmt_ts(open_dt),
        "election_open": is_open,
        "election_wait_text": left_text(close_dt if is_open else open_dt, now),
        "election_year": election_year,
        "election_status_text": status_text,
        "candidates": rows,
        "total_votes": total_votes,
        "total_votes_text": f"{total_votes:,}",
        "last_candidates": last_rows,
        "last_votes_text": f"{last_votes:,}",
        "updated_at_text": updated_text,
        "next_special": _next_special_ctx(now),
    }


async def mayor_context(*, force: bool = False, now_utc: datetime | None = None) -> dict[str, Any]:
    return _mayor_ctx(await get_election(force=force), now_utc)


def special_context(now_utc: datetime | None = None, *, count: int = 4) -> dict[str, Any]:
    now = now_utc or utcnow()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cal = skyblock_now(now)
    return {
        "calendar_text": cal["text"],
        "sb_year": cal["year"],
        "specials": upcoming_specials(now, count=count),
    }


def _push_ctx_from_parts(
    mayor: dict[str, Any],
    candidates: list[dict[str, Any]],
    now: datetime,
    *,
    skip_special_years: set[int] | None = None,
) -> dict[str, Any]:
    rows, _total = _candidate_rows(candidates)
    return {
        "mayor_name": mayor.get("name") or "?",
        "elected_year": mayor.get("election_year") or 0,
        "perks": mayor.get("perks") or [],
        "minister": mayor.get("minister"),
        "candidates": rows,
        "next_special": _next_special_ctx(now, skip_years=skip_special_years),
    }


async def render_push_text(data: dict[str, Any], *, now_utc: datetime | None = None) -> str:
    """按当前数据渲染选举推送文本（后台测试推送 / 预览）。"""
    from app.services import output_system as out

    now = now_utc or utcnow()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    ctx = _push_ctx_from_parts(data["mayor"], data["mayor"].get("candidates") or [], now)
    return (await out.render("mayor.push", **ctx)).rstrip()


# ---------- 订阅管理 ----------


def _sub_row(row: MayorNotifySubscription) -> dict[str, Any]:
    return {
        "id": row.id,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "is_enabled": bool(row.is_enabled),
        "source": row.source,
        "note": row.note or "",
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


async def list_subscriptions(*, include_disabled: bool = True) -> list[dict[str, Any]]:
    async with db.async_session_factory() as session:
        stmt = select(MayorNotifySubscription).order_by(MayorNotifySubscription.id.asc())
        if not include_disabled:
            stmt = stmt.where(MayorNotifySubscription.is_enabled.is_(True))
        rows = (await session.execute(stmt)).scalars().all()
    return [_sub_row(r) for r in rows]


async def get_subscription(target_type: str, target_id: str) -> dict[str, Any] | None:
    async with db.async_session_factory() as session:
        row = (
            await session.execute(
                select(MayorNotifySubscription).where(
                    MayorNotifySubscription.target_type == target_type,
                    MayorNotifySubscription.target_id == str(target_id),
                )
            )
        ).scalars().first()
    return _sub_row(row) if row else None


def validate_target(target_type: str, target_id: str) -> tuple[str, str]:
    ttype = str(target_type or "").strip().lower()
    tid = str(target_id or "").strip()
    if ttype not in ("group", "private"):
        raise ValueError("推送目标类型只能是 group 或 private")
    if not tid.isdigit():
        raise ValueError("推送目标 ID 必须是数字（群号或 QQ 号）")
    return ttype, tid


async def set_subscription(
    target_type: str,
    target_id: str,
    enabled: bool,
    *,
    source: str = "command",
    note: str = "",
) -> dict[str, Any]:
    ttype, tid = validate_target(target_type, target_id)
    now = utcnow()
    async with db.async_session_factory() as session:
        row = (
            await session.execute(
                select(MayorNotifySubscription).where(
                    MayorNotifySubscription.target_type == ttype,
                    MayorNotifySubscription.target_id == tid,
                )
            )
        ).scalars().first()
        if row is None:
            row = MayorNotifySubscription(
                target_type=ttype,
                target_id=tid,
                is_enabled=bool(enabled),
                source=str(source or "command")[:32],
                note=str(note or "")[:160],
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                row = (
                    await session.execute(
                        select(MayorNotifySubscription).where(
                            MayorNotifySubscription.target_type == ttype,
                            MayorNotifySubscription.target_id == tid,
                        )
                    )
                ).scalars().one()
                row.is_enabled = bool(enabled)
                if note:
                    row.note = str(note)[:160]
                row.updated_at = now
                await session.commit()
        else:
            row.is_enabled = bool(enabled)
            if source and source == "admin":
                row.source = "admin"
            if note:
                row.note = str(note)[:160]
            row.updated_at = now
            await session.commit()
        await session.refresh(row)
        return _sub_row(row)


async def toggle_subscription(sub_id: int, enabled: bool) -> dict[str, Any] | None:
    async with db.async_session_factory() as session:
        row = await session.get(MayorNotifySubscription, int(sub_id))
        if row is None:
            return None
        row.is_enabled = bool(enabled)
        row.updated_at = utcnow()
        await session.commit()
        await session.refresh(row)
        return _sub_row(row)


async def delete_subscription_by_id(sub_id: int) -> bool:
    async with db.async_session_factory() as session:
        row = await session.get(MayorNotifySubscription, int(sub_id))
        if row is None:
            return False
        await session.delete(row)
        await session.commit()
    return True


# ---------- 选举结果检测与推送 ----------


async def _get_state() -> dict[str, Any]:
    """上一次的结果。读数据库失败时抛出错误，不能当成第一次运行，否则新市长不会推送。"""
    async with db.async_session_factory() as session:
        row = await session.get(SystemSetting, _STATE_KEY)
    try:
        data = json.loads(row.value) if row and row.value else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


async def _set_state(state: dict[str, Any]) -> None:
    now = utcnow()
    payload = json.dumps(state, ensure_ascii=False, default=str)
    async with db.async_session_factory() as session:
        row = await session.get(SystemSetting, _STATE_KEY)
        if row is None:
            session.add(SystemSetting(key=_STATE_KEY, value=payload, updated_at=now))
        else:
            row.value = payload
            row.updated_at = now
        await session.commit()


def _result_key(mayor: dict[str, Any]) -> str:
    return f"{mayor.get('election_year') or 0}:{mayor.get('name') or ''}"


async def _broadcast(
    event_id: str, content: str, *, priority: str = "high", only_enabled: bool = True
) -> dict[str, int]:
    from app.services.notifications import notifier

    subs = await list_subscriptions(include_disabled=not only_enabled)
    subs = [s for s in subs if s["is_enabled"]] if only_enabled else subs
    sent = 0
    for s in subs:
        try:
            ok = await notifier.send(
                event_id, s["target_type"], s["target_id"], content, priority=priority
            )
            if ok:
                sent += 1
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "mayor_push_failed",
                target=f"{s['target_type']}:{s['target_id']}",
                error=repr(e),
            )
    return {"targets": len(subs), "sent": sent}


async def check_and_notify() -> dict[str, Any]:
    """检查选举结果变化并推送（由 Bot 定时任务调用）。

    - 首次运行：保存当前结果为基线，不推送
    - 新市长当选（election_year / 姓名变化）：生成推送文本并发送给所有启用的订阅目标
    - 每次轮询都会更新候选人得票快照，用于结果推送时附上最终票数
    """
    if not settings.mayor_notify_enabled:
        return {"skipped": True, "reason": "mayor_notify_disabled"}
    data = await get_election(force=False)
    now = utcnow()
    mayor = data["mayor"]
    current = data.get("current") or {}
    snapshot = current.get("candidates") or []
    result_key = _result_key(mayor)
    old = await _get_state()
    old_key = str(old.get("result_key") or "")
    state = {
        "result_key": result_key,
        "mayor_name": mayor.get("name"),
        "election_year": mayor.get("election_year"),
        "snapshot": snapshot,
        "snapshot_year": current.get("year"),
        "updated_at": now.isoformat(),
    }
    out = {"result_key": result_key, "mayor": mayor.get("name")}
    if not old_key:  # 首次运行：只保存基线
        await _set_state(state)
        logger.info("mayor_baseline_saved", result_key=result_key)
        return {"baseline": True, **out}
    if old_key == result_key:
        await _set_state(state)
        return {"changed": False, **out}

    from app.services import output_system

    # 官方资料里有当选那一届的最终票数；没有时用投票结束前最后一次看到的，不能用下一届的
    candidates = mayor.get("candidates") or ((old.get("snapshot") or []) if old.get("snapshot_year") == mayor.get("election_year") else [])
    ctx = _push_ctx_from_parts(mayor, candidates, now, skip_special_years={int(mayor.get("election_year") or 0)})
    text = (await output_system.render("mayor.push", **ctx)).rstrip()
    event = f"mayor:elected:{result_key}"
    res = await _broadcast(event, text, priority="high")
    await _set_state({**state, "last_notified_event": event})
    logger.info("mayor_election_changed", old=old_key, new=result_key, sent=res["sent"], targets=res["targets"])
    return {"changed": True, **out, "notified": res["sent"], **res}


async def enqueue_current_push(sub_id: int | None = None) -> dict[str, Any]:
    """后台的「推送测试」：把当前的选举结果发给一个目标；不写编号时发给所有启用的目标。"""
    from app.services import output_system as out
    from app.services.notifications import notifier

    data = await get_election(force=True)
    now = utcnow()
    ctx = _push_ctx_from_parts(data["mayor"], data["mayor"].get("candidates") or [], now)
    text = (await out.render("mayor.push", **ctx)).rstrip()
    subs = [s for s in await list_subscriptions(include_disabled=sub_id is not None) if sub_id in (None, s["id"])]
    return {**await notifier.enqueue_test("mayor", subs, text), "content": text}

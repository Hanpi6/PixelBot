"""SkyBlock 日历：这个月的日历（/calendar）、这一年的活动（/events）、接下来的农业竞赛（/fc）。

时间全部由游戏历法换算（app/services/mayor 的锚点），活动资料在 app/gamedata/events.json。
竞赛的作物由 jacobs.strassburger.dev 提供（玩家在游戏里收集，只有当年的）。
后台填了「Elite 联系方式」时，缺少的场次和当季作物由 Elite SkyBlock 补上：只读取农业竞赛和 Harvest Feast，
不读取玩家资料。它的条款要求请求写明真实的联系方式，并在显示的地方附上网站链接。
两边都没有的写「未公布」；当季作物也可以由管理员用 /fc 当季 填写，只在当月有效，优先于 Elite。
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import structlog

from app.core import persistent_cache as pc
from app.core.config.settings import settings
from app.core.http_client import APIClient, http_manager
from app.core.timeutil import fmt_time, parse_dt, zone_name
from app.gamedata import load
from app.services import mayor as sb

logger = structlog.get_logger("skyblock.calendar")
_api = APIClient(name="jacob_contests", base_url="https://jacobs.strassburger.dev", rate=0.5, burst=2, timeout=8.0, max_retries=1)
_elite = APIClient(name="elite_contests", base_url="https://api.eliteskyblock.com", rate=0.5, burst=3, timeout=8.0, max_retries=1)
ELITE_LINK = "https://eliteskyblock.com/"
_CROPS_KEY, _SEASON_KEY, _CROPS_TTL = "skyblock:contests", "internal:fc_season", 3600
PER_PAGE, MOST = 20, 100
_LASTS = timedelta(minutes=20)


def _now(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    return now if now.tzinfo else now.replace(tzinfo=timezone.utc)


def _is_contest(day: int) -> bool:
    """每 3 天一次，从每年第 2 天开始；一年正好 372 天，所以不会跳动。"""
    return day % 3 == 1


def _is_auction(day: int) -> bool:
    return day % 3 == 0


def _day(year: int, month: int, day: int) -> int:
    return year * sb.SB_YEAR_DAYS + month * sb.SB_MONTH_DAYS + day - 1


def _date_text(day: int) -> str:
    rest = day % sb.SB_YEAR_DAYS
    return f"{sb.MONTH_NAMES[rest // sb.SB_MONTH_DAYS]} {rest % sb.SB_MONTH_DAYS + 1}"


# ============ 活动 ============


def _event(name: str, info: dict[str, Any], first: int, last: int, now: datetime, kind: str = "") -> dict[str, Any]:
    """first、last 是第一天和最后一天（绝对天数）。"""
    start, end = sb.day_start(first), sb.day_start(last + 1)
    state = "ended" if end <= now else "ongoing" if start <= now else "upcoming"
    return {
        "name": name, "icon": info["icon"], "about": info["about"], "kind": kind, "first": first, "last": last, "state": state,
        "sb_text": _date_text(first) if first == last else f"{_date_text(first)} 至 {_date_text(last)}", "start_text": fmt_time(start), "end_text": fmt_time(end),
        "wait_text": sb.left_text(start if state == "upcoming" else end, now) if state != "ended" else "",
    }  # fmt: skip


def _year_events(year: int, now: datetime, mayor: dict[str, Any] | None) -> list[dict[str, Any]]:
    """这一年的全部活动，按开始时间排。mayor 是现任市长（get_election 的 mayor），读不到时不列出市长活动。"""
    book, out = load("events"), []
    start, end = _day(year, 0, 1), _day(year + 1, 0, 1) - 1
    held = [(p.get("name"), mayor.get("name")) for p in (mayor or {}).get("perks") or ()]
    if minister := (mayor or {}).get("minister"):
        held.append((minister.get("perk_name"), minister.get("name")))
    replaced = set()
    if mayor and mayor.get("election_year"):
        took = _day(int(mayor["election_year"]) + 1, sb.MONTH_LATE_SPRING, 27)  # 当选后下一年的 Late Spring 27 就任，任期一年
        first, last = max(start, took), min(end, took + sb.SB_YEAR_DAYS - 1)
        for perk, who in held:
            info = book["perks"].get(perk)
            if not info or first > last:
                continue
            if "days" in info:
                for month in range(12):
                    a, b = _day(year, month, info["days"][0]), _day(year, month, info["days"][1])
                    if first <= a and b <= last:
                        out.append(_event(perk, info, a, b, now, f"{who} 任期"))
            else:
                out.append(_event(perk, info, first, last, now, f"{who} 任期"))
            if info.get("replaces") and took <= _day(year, 6, 1) <= took + sb.SB_YEAR_DAYS - 1:
                replaced.add(info["replaces"])
    for e in book["yearly"]:
        if e["name"] not in replaced:
            out.append(_event(e["name"], e, _day(year, *e["from"]), _day(year, *e["to"]), now))
    for e in book["cycles"]:
        if (year - e["first"]) % book["cycle"] == 0:
            out.append(_event(e["name"], e, start, end, now, f"每 {book['cycle']} 年一次"))
    return sorted(out, key=lambda e: (e["first"], e["last"]))


async def _mayor() -> dict[str, Any] | None:
    try:
        return (await sb.get_election()).get("mayor")
    except Exception as e:  # noqa: BLE001
        logger.info("calendar_mayor_unavailable", error=repr(e))
        return None


def events_view(now: datetime, mayor: dict[str, Any] | None) -> dict[str, Any]:
    cal = sb.skyblock_now(now)
    rows = _year_events(cal["year"], now, mayor)
    start, end = sb.day_start(_day(cal["year"], 0, 1)), sb.day_start(_day(cal["year"] + 1, 0, 1))
    return {
        "year": cal["year"], "date_text": f"{cal['month_name']} {cal['day']} {cal['hour']:02d}:{cal['minute']:02d}", "start_text": fmt_time(start), "end_text": fmt_time(end), "left_text": sb.left_text(end, now), "zone": zone_name(),
        "pct": round((now - start) / (end - start) * 100, 1), "mayor_known": mayor is not None, "events": rows,
        **{k: [e for e in rows if e["state"] == k] for k in ("ongoing", "upcoming", "ended")},
    }  # fmt: skip


async def events_context(now: datetime | None = None) -> dict[str, Any]:
    return events_view(_now(now), await _mayor())


@dataclass
class Plan:
    """已知的竞赛作物。schedule、season 是玩家收集的和管理员填的，elite、seasons 来自 Elite SkyBlock。"""

    schedule: dict[int, list[str]]
    season: dict[str, Any] | None = None
    elite: dict[int, dict[str, Any]] = field(default_factory=dict)
    seasons: list[dict[str, Any]] = field(default_factory=list)

    def lineup(self, day: int) -> dict[str, Any]:
        """这一天的竞赛作物 {crops: [{name, icon, hot}], predicted, elite(有没有用到 Elite 的资料)}；未公布时 crops 是空的。"""
        ts, book = round(sb.day_start(day).timestamp()), load("events")["crops"]
        names, extra = self.schedule.get(ts, []), None
        if not names and (extra := self.elite.get(ts)):
            names = extra["crops"]
        if manual := bool(self.season and self.season.get("month") == day // sb.SB_MONTH_DAYS):
            hot = set(self.season.get("crops") or ())
        else:
            hot = {c for s in self.seasons if s["start"] <= ts < s["end"] for c in s["crops"]}
        return {
            "crops": [{"name": c, "icon": book[c][0], "hot": c in hot} for c in names],
            "predicted": bool(extra and extra["predicted"]), "elite": bool(extra) or (not manual and bool(hot & set(names))),
        }  # fmt: skip


def calendar_view(now: datetime, mayor: dict[str, Any] | None, plan: Plan | None = None) -> dict[str, Any]:
    cal = sb.skyblock_now(now)
    first, today = _day(cal["year"], cal["month"], 1), int(cal["abs_day"] // 1)
    events = [e for e in _year_events(cal["year"], now, mayor) if e["last"] >= first and e["first"] < first + sb.SB_MONTH_DAYS]
    plan, days, credit = plan or Plan({}), [], False
    for n in range(sb.SB_MONTH_DAYS):
        day, start = first + n, sb.day_start(first + n)
        # 持续整个月的活动写在下面的清单，不在每一格重复
        here = [e for e in events if e["first"] <= day <= e["last"] and not (e["first"] <= first and e["last"] >= first + sb.SB_MONTH_DAYS - 1)]
        lineup = plan.lineup(day) if _is_contest(day) else {"crops": [], "predicted": False, "elite": False}
        credit = credit or lineup["elite"]
        days.append({
            "day": n + 1, "time": fmt_time(start, "%H:%M:%S"), "date": fmt_time(start, "%Y-%m-%d"), "state": "today" if day == today else "past" if day < today else "",
            "contest": _is_contest(day), "auction": _is_auction(day), "events": [{"name": e["name"], "icon": e["icon"]} for e in here],
            "crops": lineup["crops"], "predicted": lineup["predicted"], "contest_over": start + _LASTS <= now,
        })  # fmt: skip
    end = sb.day_start(first + sb.SB_MONTH_DAYS)
    return {
        "year": cal["year"], "month_name": cal["month_name"], "day": cal["day"], "clock": f"{cal['hour']:02d}:{cal['minute']:02d}", "start_text": fmt_time(sb.day_start(first)), "end_text": fmt_time(end),
        "left_text": sb.left_text(end, now), "zone": zone_name(), "days": days, "events": events, "link": ELITE_LINK if credit else "",
    }  # fmt: skip


async def calendar_context(now: datetime | None = None) -> dict[str, Any]:
    now = _now(now)
    mayor, plan = await asyncio.gather(_mayor(), _plan(now))
    return calendar_view(now, mayor, plan)


# ============ 农业竞赛 ============


async def _schedule() -> dict[int, list[str]]:
    """{开始时间（秒）: [作物]}；读不到时返回空的，时间照样能算。"""

    async def fetch() -> tuple[bytes, Any]:
        resp = await _api.request(http_manager.client, "GET", f"{_api.base_url}/api/jacobcontests", expect_status={200})
        return resp.content, json.loads(resp.content)

    try:
        raw = await pc.get_or_fetch(_CROPS_KEY, _CROPS_TTL, fetch)
        known = load("events")["crops"]
        return {int(c["timestamp"]) // 1000: [n for n in c["cropNames"] if n in known] for c in raw if isinstance(c, dict)}
    except Exception as e:  # noqa: BLE001
        logger.info("contest_schedule_unavailable", error=repr(e))
        return {}


def crop_name(word: str) -> str | None:
    """作物的英文名，也认得中文和不写空格的写法。"""
    low = word.lower().replace("_", "").replace("-", "").replace(" ", "")
    return next((en for en, (_, zh) in load("events")["crops"].items() if low in (en.lower().replace(" ", ""), zh)), None)


async def set_season(crops: list[str], now: datetime | None = None) -> str:
    """记下这个月的当季作物，返回到什么时候为止。"""
    month = int(sb.skyblock_now(_now(now))["abs_day"] // sb.SB_MONTH_DAYS)
    end = sb.day_start((month + 1) * sb.SB_MONTH_DAYS)
    await pc.set_json(_SEASON_KEY, {"month": month, "crops": crops}, ttl=86400)
    return fmt_time(end)


async def _elite_json(path: str) -> dict[str, Any]:
    """没有填联系方式时不请求；读不到时返回空的。"""
    contact = settings.elite_contact.strip()
    if not contact:
        return {}

    async def fetch() -> tuple[bytes, Any]:
        resp = await _elite.request(http_manager.client, "GET", f"{_elite.base_url}{path}", headers={"User-Agent": f"PixelBot/1.0 (+{contact})"}, expect_status={200})
        return resp.content, json.loads(resp.content)

    try:
        data = await pc.get_or_fetch(f"elite:{path}", _CROPS_TTL, fetch)
        return data if isinstance(data, dict) else {}
    except Exception as e:  # noqa: BLE001
        logger.info("elite_unavailable", path=path, error=repr(e))
        return {}


def _moment(value: Any) -> float | None:
    """秒、毫秒或 ISO 时间 → 秒。"""
    try:
        n = float(value)
        return n / 1000 if n > 1e11 else n
    except (TypeError, ValueError):
        at = parse_dt(value)
        return _now(at).timestamp() if at else None


def _crops(names: Any) -> list[str]:
    return [c for c in (crop_name(str(n)) for n in names or ()) if c]


async def _elite_schedule(year: int) -> dict[int, dict[str, Any]]:
    """今年和下一年的场次：{开始时间: {crops, predicted}}。"""
    out: dict[int, dict[str, Any]] = {}
    for data in await asyncio.gather(_elite_json("/contests/at/now"), _elite_json(f"/contests/at/{year + 1}")):
        for ts, names in (data.get("contests") or {}).items():
            if (at := _moment(ts)) and (crops := _crops(names)):
                out[round(at)] = {"crops": crops, "predicted": data.get("status") != "verified"}
    return out


async def _elite_seasons(year: int) -> list[dict[str, Any]]:
    """Harvest Feast 的当季作物：[{start, end, crops}]。"""
    out = []
    for data in await asyncio.gather(_elite_json("/harvest-feast/rotations"), _elite_json(f"/harvest-feast/rotations/{year + 1}")):
        for r in (data.get("rotations") or {}).values():
            start, end = _moment(r.get("start")), _moment(r.get("end"))
            if start and end:
                out.append({"start": start, "end": end, "crops": _crops(r.get("crops"))})
    return out


async def _plan(now: datetime) -> Plan:
    year = sb.skyblock_now(now)["year"]
    return Plan(*await asyncio.gather(_schedule(), pc.get_json(_SEASON_KEY), _elite_schedule(year), _elite_seasons(year)))


def contests_view(now: datetime, page: int, plan: Plan) -> dict[str, Any]:
    day = int(sb.skyblock_now(now)["abs_day"] // 1)
    while not (_is_contest(day) and sb.day_start(day) + _LASTS > now):
        day += 1
    pages = MOST // PER_PAGE
    page, rows, credit = max(1, min(page, pages)), [], False
    for i in range((page - 1) * PER_PAGE, page * PER_PAGE):
        at = day + i * 3
        start = sb.day_start(at)
        lineup = plan.lineup(at)
        credit = credit or lineup["elite"]
        rows.append({
            "index": i + 1, "start_text": fmt_time(start), "end_text": fmt_time(start + _LASTS), "sb_text": _date_text(at), "ongoing": start <= now, "wait_text": sb.left_text(start + _LASTS if start <= now else start, now),
            "predicted": lineup["predicted"], "crops": lineup["crops"],
        })  # fmt: skip
    return {"page": page, "pages": pages, "count": MOST, "zone": zone_name(), "contests": rows, "unknown": sum(not r["crops"] for r in rows), "season": sorted({c["name"] for r in rows for c in r["crops"] if c["hot"]}), "link": ELITE_LINK if credit else ""}


async def contests_context(page: int = 1, now: datetime | None = None) -> dict[str, Any]:
    now = _now(now)
    return contests_view(now, page, await _plan(now))

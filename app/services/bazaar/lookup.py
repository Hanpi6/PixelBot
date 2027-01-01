"""集市商品：显示的名字、稀有度、按名字查找，以及一段时间的均价、成交量和走势。

走势来自 SkyCofl（最近一周很细，更早的是每天一个，最远到几年前）；连不上时用机器人自己每小时的记录。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import structlog

from app.core.config.settings import settings
from app.core.exceptions import APIError
from app.core.timeutil import fmt_time, utcnow
from app.gamedata import load
from app.services import coflnet

logger = structlog.get_logger("bazaar.lookup")

ROMAN = ("", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII")
_DIGITS = {r.lower(): str(i) for i, r in enumerate(ROMAN) if r}
_KEEP_ULTIMATE = ("ULTIMATE_WISE", "ULTIMATE_JERRY")  # 名字里本来就有 Ultimate 的附魔
_BOOK_TIERS = {**dict.fromkeys(range(1, 5), "common"), 5: "uncommon", 6: "rare", 7: "epic"}  # 附魔书的稀有度只看等级
WEEK = 168.0

# ============ 名字 ============


def _title(raw: str) -> str:
    return raw.replace("_", " ").title()


def _book(product_id: str) -> tuple[str, int] | None:
    """附魔书 → (附魔, 等级)"""
    m = re.fullmatch(r"ENCHANTMENT_(.+)_(\d+)", product_id)
    if not m:
        return None
    name = m[1] if m[1] in _KEEP_ULTIMATE else m[1].removeprefix("ULTIMATE_")
    return _title(name), int(m[2])


def display_name(product_id: str, items: dict[str, Any]) -> str:
    """物品库里没有附魔书、碎片和精粹，要由编号得出名字。"""
    if book := _book(product_id):
        return f"{book[0]} {ROMAN[book[1]] if 0 < book[1] < len(ROMAN) else book[1]}"
    if product_id in load("shards"):
        return f"{load('shards')[product_id][0]} Shard"
    if product_id.startswith("ESSENCE_"):
        return f"{_title(product_id.removeprefix('ESSENCE_'))} Essence"
    name = re.sub("§.", "", str((items.get(product_id) or {}).get("name") or "")).strip()
    return name or _title(product_id)


def rarity(product_id: str, items: dict[str, Any]) -> str:
    """稀有度，小写；不知道时是空字符串。"""
    if book := _book(product_id):
        return _BOOK_TIERS.get(book[1], "")
    if product_id in load("shards"):
        return str(load("shards")[product_id][1]).lower()
    return str((items.get(product_id) or {}).get("tier") or "").lower()


# ============ 查找 ============


def _words(text: str) -> list[str]:
    """「Chimera V」和「chimera_5」当作一样。"""
    return [_DIGITS.get(w, w) for w in re.findall(r"[^\W_]+", text.lower().replace("'", ""))]


def _in_name(want: list[str], name: str) -> bool:
    return all(any(w in t if len(w) > 2 else w == t for t in _words(name)) for w in want)


@dataclass
class Found:
    best: str | None = None  # 确定就是它；有好几个都像时为 None
    others: list[str] = field(default_factory=list)  # 其他名字对得上的，成交多的在前
    guess: bool = False  # 放宽以后才找到的，不能用来自动决定（价格监控）


def find(query: str, products: Iterable[str], items: dict[str, Any], volume: Callable[[str], float]) -> Found:
    """名字完全一样 → 就是它；只写了附魔名、没写等级 → 成交最多的那一级；否则列出全部包含这些字的。

    都没有时再放宽：每个字都是名称里某个词的开头（sl ju → Sludge Juice），最后是首字母（sj）。
    只写一个词的放宽结果、只有编号对得上的结果都可能不是玩家要的，就算只有一个也列出来，不直接当作它。
    """
    want = _words(query)
    if not want:
        return Found()
    exact, levels, partial, starts, initials = [], [], [], [], []
    for pid in products:
        name, code = _words(display_name(pid, items)), _words(pid)
        if want in (name, code):
            exact.append(pid)
        elif _book(pid) and want in (name[:-1], code[1:-1]):
            levels.append(pid)
        elif all(any(w in t if len(w) > 2 else w == t for t in (*name, *code)) for w in want):
            partial.append(pid)
        elif all(any(w == t if w.isdigit() else t.startswith(w) for t in name) for w in want):  # 等级要一样，1 不是 12
            starts.append(pid)
        elif len(want) == 1 and len(want[0]) > 1 and want[0] == "".join(t[0] for t in name):
            initials.append(pid)
    if guess := not (exact or levels or partial):
        partial = starts or initials
    partial.sort(key=lambda p: -volume(p))
    best = exact[0] if exact else max(levels, key=volume) if levels else None
    if not best and len(partial) == 1 and (len(want) > 1 if guess else _in_name(want, display_name(partial[0], items))):
        best = partial[0]
    levels.sort(key=lambda p: _book(p)[1])
    return Found(best, [p for p in (*exact, *levels, *partial) if p != best], guess and bool(partial))


# ============ 时长 ============

_UNITS = {"h": 1, "小时": 1, "d": 24, "天": 24, "日": 24, "w": 168, "周": 168, "m": 720, "mo": 720, "月": 720, "个月": 720, "y": 8760, "年": 8760}
_UNIT_NAMES = {1: "小时", 24: "天", 168: "周", 720: "个月", 8760: "年"}
_SPAN = re.compile(r"(\d{1,3})(" + "|".join(sorted(_UNITS, key=len, reverse=True)) + ")")


def parse_span(word: str) -> tuple[float, str] | None:
    """「7d」「1h」「1m」「1y」「3天」→ (小时数, 显示的文字)；不是时长时返回 None。"""
    m = _SPAN.fullmatch(word.lower())
    if not m or int(m[1]) == 0:
        return None
    unit = _UNITS[m[2]]
    return float(int(m[1]) * unit), f"{int(m[1])} {_UNIT_NAMES[unit]}"


def take_span(words: list[str]) -> tuple[list[str], tuple[float, str] | None]:
    """从指令里取出时长，返回 (剩下的字, 时长)。只写一个词时它就是物品名。"""
    for i, w in enumerate(words):
        if len(words) > 1 and (span := parse_span(w)):
            return words[:i] + words[i + 1 :], span
    return words, None


def span_text(hours: float) -> str:
    return f"{round(hours / 24)} 天" if hours >= 48 else f"{max(1, round(hours))} 小时"


# ============ 一段时间的价格 ============


def _mean(values: Iterable[float | None]) -> float | None:
    known = [v for v in values if v is not None]
    return sum(known) / len(known) if known else None


def smooth_hours(hours: float) -> float:
    """均价线用多长时间平均：时间越长，线越平。"""
    return next(s for limit, s in ((1, 1 / 6), (24, 2), (WEEK, 24), (744, 72), (8760, WEEK), (1e9, 720)) if hours <= limit)


def smooth_text(hours: float) -> str:
    """均价线的说明，例如「1 天平均」。"""
    s = smooth_hours(hours)
    return f"{round(s * 60)} 分钟平均" if s < 1 else f"{round(s)} 小时平均" if s < 24 else f"{round(s / 24)} 天平均"


def rolling_mean(times: list[datetime], values: list[float], hours: float) -> list[float]:
    """每个时间点往前一段时间的平均。"""
    out, start, total = [], 0, 0.0
    for i, (at, value) in enumerate(zip(times, values)):
        total += value
        while (at - times[start]).total_seconds() > hours * 3600:
            total -= values[start]
            start += 1
        out.append(total / (i - start + 1))
    return out


def by_day(rows: list[dict[str, Any]], hours: float) -> list[tuple[str, list[dict[str, Any]]]]:
    """按后台设置的时区的日期分组，最多最近 7 天；超过一个月的按月分，最多 12 个月。不到 3 组时返回空的。"""
    monthly, groups = hours > 744, {}
    for r in rows:
        groups.setdefault(fmt_time(r["at"], "%Y-%m" if monthly else "%m-%d"), []).append(r)
    return list(groups.items())[-12 if monthly else -7 :] if len(groups) >= 3 else []


def traded(points: list[dict[str, Any]], key: str, start: datetime) -> float | None:
    """这段时间成交多少。官方只给「最近 7 天」的总量，所以：

    整周的部分直接相加；不到一周的部分 = 总量的变化 + 一周前同一段时间的量（用当时的日均估计）。
    """

    def week_at(t: datetime) -> float | None:
        before = [p for p in points if p["at"] <= t and p.get(key) is not None]
        return before[-1][key] if before else next((p[key] for p in points if p.get(key) is not None), None)

    if len(points) < 2:  # 只有一个点时看不出成交了多少
        return None
    total, at = 0.0, points[-1]["at"]
    while (left := (at - start).total_seconds() / 3600) > 0.01:
        week, step = week_at(at), min(left, WEEK)
        if week is None:
            return None
        if step > WEEK - 2:  # 采样时间不会刚好对齐，差一点也算一整周
            total += week
        else:
            old = week_at(at - timedelta(hours=step))
            total += max(0.0, week - old + old * step / WEEK)
        at -= timedelta(hours=step)
    return total


def _thin(points: list[dict[str, Any]], limit: int = 400) -> list[dict[str, Any]]:
    step = -(-len(points) // limit)
    return points if step <= 1 else [*points[:-1:step], points[-1]]


def _last_day(points: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """最近 24 小时：最低买入价、最高卖出价，以及和 24 小时前相比变了多少。"""
    ago = now - timedelta(hours=24)
    day, before = [p for p in points if p["at"] >= ago], [p for p in points if p["at"] < ago]
    first = before[-1] if before else day[0]
    if len(day) < 2 or abs((first["at"] - ago).total_seconds()) > 3 * 3600:  # 没有 24 小时前的记录
        return {}
    last = day[-1]
    return {
        "low_buy_day": min(p.get("buy_low") or p["buy"] for p in day), "high_sell_day": max(p.get("sell_high") or p["sell"] for p in day),
        "buy_change_day": last["buy"] - first["buy"], "sell_change_day": last["sell"] - first["sell"],
    }  # fmt: skip


async def window(product_id: str, hours: float, live: dict[str, Any], recorded: Callable[[str, datetime], Any]) -> dict[str, Any]:
    """最近 hours 小时的走势和统计。live 是现在的价格（analyze_product 的结果）；recorded 读机器人自己的记录。

    读不到那么久时按能读到的最久的算，hours 是实际的时长。
    """
    now = utcnow()
    since, points, source = now - timedelta(hours=hours), [], "SkyCofl"
    if settings.coflnet_enabled:
        try:
            points = await coflnet.bazaar_history(product_id, hours)
        except APIError as e:
            logger.info("bazaar_history_fallback", product=product_id, error=e.message)
    if not points:
        source = "机器人每小时的记录"
        points = [
            {"at": r["sampled_at"], "buy": r["buy_price"], "sell": r["sell_price"], "buy_week": r["buy_moving_week"], "sell_week": r["sell_moving_week"]}
            for r in await recorded(product_id, since) if r["buy_price"] and r["sell_price"]
        ]  # fmt: skip
    points = [p for p in points if since <= p["at"] <= now]
    if live.get("buy_price") and live.get("sell_price"):
        points.append({"at": now, "buy": live["buy_price"], "sell": live["sell_price"], "buy_week": live.get("buy_moving_week"), "sell_week": live.get("sell_moving_week"), "asks": live.get("buy_volume"), "bids": live.get("sell_volume")})
    out: dict[str, Any] = {"points": [], "days": [], "source": source, "hours": hours, "complete": False}
    if not points:
        return out
    start = points[0]["at"]
    # 每个点代表一段时间，第一个点会晚一点；差得不多时仍然算完整
    out["complete"] = (start - since).total_seconds() <= max(hours * 0.1, 30 if hours > WEEK else 0) * 3600
    begin = since if out["complete"] else start
    out["hours"] = (now - begin).total_seconds() / 3600
    out |= {
        "avg_buy": _mean(p["buy"] for p in points), "avg_sell": _mean(p["sell"] for p in points),
        "high": max(p["buy"] for p in points), "low": min(p["sell"] for p in points),
        "buy_volume": traded(points, "buy_week", begin), "sell_volume": traded(points, "sell_week", begin),
    }  # fmt: skip
    out["avg"] = (out["avg_buy"] + out["avg_sell"]) / 2
    for p, mean in zip(points, rolling_mean([p["at"] for p in points], [(p["buy"] + p["sell"]) / 2 for p in points], smooth_hours(hours))):
        p["avg"] = mean
    out["days"] = [{"day": d, "buy": _mean(p["buy"] for p in ps), "sell": _mean(p["sell"] for p in ps)} for d, ps in by_day(points, hours)]
    out |= _last_day(points, now) if 24 <= hours <= WEEK else {}  # 更久的每天只有一个点，算不出来
    out["points"] = _thin(points)
    return out

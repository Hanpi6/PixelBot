"""Hypixel 账号资料（/hyp）和各个小游戏的数据（/bw、/sw 等）。

游戏的名字、字段和等级规则都在 app/gamedata/hypixel_games.json，新增一个游戏不用改代码。
Hypixel 从来没有发生过的事不会写进资料，所以玩过这个游戏、但没有某个数字时就是 0；整个游戏都没有资料才是没玩过。
连胜例外：玩家可以在设置里关闭显示，没有时写「未公开」。
"""

from __future__ import annotations

import asyncio
import math
from datetime import datetime, timezone
from typing import Any

import structlog

from app.core.cache import AsyncTTLCache
from app.core.exceptions import APINotFoundError
from app.core.numbers import to_int
from app.core.timeutil import fmt_time, from_ms
from app.gamedata import load as gamedata
from app.services.hypixel import identity
from app.services.hypixel import player as api

logger = structlog.get_logger("hypixel.stats")

_raw: AsyncTTLCache[dict[str, Any]] = AsyncTTLCache(maxsize=4, default_ttl=120.0)  # 一份资料解开后有几 MB，只留最近几个
_RATIOS = {"胜利": "胜负比", "最终击杀": "FKDR", "击杀": "K/D", "拆床": "BBLR"}
_ROMAN = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X")


def games() -> list[dict[str, Any]]:
    return gamedata("hypixel_games")["games"]


async def fetch(uuid: str) -> dict[str, Any]:
    """玩家的完整资料，2 分钟内连查几个游戏只读取一次。"""
    hit = await _raw.get(uuid)
    if hit is None:
        hit = await api.fetch_player(uuid)
        await _raw.set(uuid, hit)
        await identity.remember(uuid, hit)
    return hit


# ---------- 读取字段 ----------
def _get(root: dict[str, Any], path: Any, raw: dict[str, Any]) -> float | None:
    """按 hypixel_games.json 的写法取一个数字；完全没有这个字段时返回 None。"""
    if isinstance(path, list):
        found = [v for v in (_get(root, p, raw) for p in path) if v is not None]
        return sum(found) if found else None
    if path.startswith("@"):
        value = (raw.get("achievements") or {}).get(path[1:])
    else:
        value: Any = root
        for part in path.split("."):
            value = value.get(part) if isinstance(value, dict) else None
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def ratio(a: float, b: float) -> float:
    return a / b if b else float(a)


def to_next(a: float, b: float) -> int | None:
    """再得多少次，比率（取两位小数）才会提高 0.01。"""
    if not b:
        return None
    return max(1, math.ceil((round(ratio(a, b), 2) + 0.01) * b - a - 1e-6))


def _span(seconds: float, exact: bool = True) -> str:
    """秒 → 「12 小时 5 分 8 秒」「1:23」「17 秒」。来源只精确到分钟时 exact 是 False，不写秒。"""
    total = int(seconds)
    if total >= 3600:
        return f"{total // 3600:,} 小时 {total % 3600 // 60} 分" + (f" {total % 60} 秒" if exact else "")
    return f"{total // 60}:{total % 60:02}" if total >= 60 else f"{total} 秒"


def _stat(root: dict[str, Any], raw: dict[str, Any], path: Any, kind: str = "") -> tuple[str, bool]:
    """返回 (显示的文字, 是不是有内容)。"""
    if kind == "percent":
        part, whole = (_get(root, p, raw) or 0 for p in path)
        return (f"{part / whole * 100:.1f}%", True) if whole else ("—", False)
    value = _get(root, path, raw)
    if value is None and kind == "streak":
        return "未公开", False
    value = value or 0
    if kind in ("sec", "min"):
        return _span(value * (60 if kind == "min" else 1), kind == "sec") if value else "—", bool(value)
    return f"{int(value):,}", bool(value)


# ---------- 等级 ----------
def exp_level(kind: str, exp: float) -> tuple[int, float, float]:
    """返回 (等级, 这一级已经有的经验, 升级需要的经验)。"""
    rule = gamedata("hypixel_games")["levels"][kind]
    level, left, every = rule["start"], float(exp), rule.get("every")
    if every:  # 每 100 级重新从小的开始，先整段跳过
        first, later = rule["first"], rule.get("later") or rule["first"]
        block, step = sum(first) + (every - len(first)) * rule["then"], sum(later) + (every - len(later)) * rule["then"]
        if left >= block:
            count = int((left - block) // step)
            level, left = level + every * (count + 1), left - block - count * step
    while True:
        at = level - rule["start"]
        table = rule["first"] if not every or at < every else rule.get("later") or rule["first"]
        at = at % every if every else at
        need = table[at] if at < len(table) else rule["then"]
        if at >= len(table) and not every:
            return level + int(left // need), left % need, need
        if left < need:
            return level, left, need
        level, left = level + 1, left - need


def network_level(exp: float) -> float:
    return math.sqrt(exp * 2 + 30625) / 50 - 2.5


def _pit(exp: float) -> dict[str, Any]:
    rule = gamedata("hypixel_games")["pit"]
    prestige, left = 0, float(exp)
    for prestige, pct in enumerate(rule["prestige_pct"]):  # noqa: B007
        total = sum(math.ceil(x * pct / 100) * 10 for x in rule["level_xp"])
        if left < total or prestige == len(rule["prestige_pct"]) - 1:
            break
        left -= total
    level = 0
    for i, base in enumerate(rule["level_xp"]):
        need = math.ceil(base * rule["prestige_pct"][prestige] / 100)
        gained = min(10, int(left // need))
        level, left = i * 10 + gained, left - gained * need
        if gained < 10:
            break
    level = min(120, max(1, level))
    return {"name": "等级", "value": f"{_roman(prestige)}{'-' if prestige else ''}{level}", "pct": level / 120 * 100, "left": f"第 {prestige} 次转生" if prestige else "尚未转生", "right": "满 120 级可以转生"}


def _roman(n: int) -> str:
    out = ""
    for v, s in ((50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        out, n = out + s * (n // v), n % v
    return out


def _title(kind: str, value: float, unit: str) -> dict[str, Any]:
    """按分数或胜场决定的段位；段位里可能还分 I 到 V。"""
    steps: list[tuple[int, str]] = []
    for req, name, *step in gamedata("hypixel_games")["titles"][kind]:
        steps += [(req + step[0] * i, f"{name} {_ROMAN[i]}") for i in range(5)] if step else [(req, name)]
    at = max(i for i, (req, _) in enumerate(steps) if value >= req)
    base, name = steps[at]
    out = {"name": "段位", "value": name, "pct": 100, "left": f"{int(value):,} {unit}", "right": "已达最高段位"}
    if at + 1 < len(steps):
        need, after = steps[at + 1]
        out.update(pct=(value - base) / (need - base) * 100, right=f"再 {int(need - value):,} {unit}升到 {after}")
    return out


def _level(game: dict[str, Any], root: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any] | None:
    if "title" in game:
        kind, path, unit = game["title"]
        return _title(kind, _get(root, path, raw) or 0, unit)
    if "level" not in game:
        return None
    kind, path = game["level"]
    exp = _get(root, path, raw) or 0
    if kind == "pit":
        return _pit(exp)
    level, have, need = exp_level(kind, exp)
    return {"name": "等级", "value": str(level), "pct": have / need * 100, "left": f"{int(have):,} / {int(need):,} 经验", "right": f"再 {int(need - have):,} 经验升级"}


# ---------- 一个游戏 ----------
def _modes(game: dict[str, Any], root: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any] | None:
    spec = game.get("modes")
    if not spec:
        return None
    rows = []
    for name, keys in spec["rows"]:
        keys = keys if isinstance(keys, list) else [keys]
        nums = [[_get(root, [p.replace("{m}", k) for k in keys], raw) or 0 for p in paths] for _, *paths in spec["columns"]]
        if any(n for cell in nums for n in cell):
            rows.append((max(nums[0]), [name, *(f"{ratio(*n):.2f}" if len(n) == 2 else f"{int(n[0]):,}" for n in nums)]))
            for i, (_, path, *_rest) in enumerate(spec["columns"], 1):  # 玩家关闭了连胜显示
                if "winstreak" in path and not rows[-1][1][i].strip("0"):
                    rows[-1][1][i] = "—"
    if not rows:
        return None
    limit = 14
    shown = rows if len(rows) <= limit else sorted(rows, key=lambda r: -r[0])[:limit]
    return {"columns": [c[0] for c in spec["columns"]], "rows": [r for _, r in shown], "more": len(rows) - len(shown)}


def _root(game: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    root = (raw.get("stats") or {}).get(game["root"])
    return root if isinstance(root, dict) else {}


def game_ctx(raw: dict[str, Any], key: str, player: str) -> dict[str, Any] | None:
    """一个游戏的全部内容；没玩过时返回 None。"""
    game = next(g for g in games() if g["key"] == key)
    root = _root(game, raw)
    if not root:
        return None
    versus = []
    for win, lose, a, b in game["versus"]:
        got, lost = _get(root, a, raw) or 0, _get(root, b, raw) or 0
        versus.append({"win": win, "lose": lose, "name": _RATIOS.get(win, "比率"), "got": f"{int(got):,}", "lost": f"{int(lost):,}", "ratio": f"{ratio(got, lost):.2f}", "next": to_next(got, lost)})
    groups = []
    for title, items in game.get("groups") or []:
        cells = [(name, *_stat(root, raw, *rest)) for name, *rest in items]
        if any(has for *_, has in cells):
            groups.append({"title": title, "stats": [{"name": n, "value": v} for n, v, _ in cells]})
    return {
        "player": player,
        "key": game["key"],
        "game": game["name"],
        "icon": game["icon"],
        "level": _level(game, root, raw),
        "versus": versus,
        "stats": [{"name": name, "value": _stat(root, raw, *rest)[0]} for name, *rest in game["stats"]],
        "groups": groups,
        "modes": _modes(game, root, raw),
    }


# ---------- 账号资料 ----------
async def _guild(uuid: str) -> dict[str, Any] | None:
    """所在公会；没有公会时是 {}，读不到时是 None。"""
    try:
        guild = await asyncio.wait_for(api.fetch_guild(uuid), 6.0)
    except Exception as e:  # noqa: BLE001
        logger.info("guild_unavailable", uuid=uuid, error=repr(e))
        return None
    if not guild:
        return {}
    me = next((m for m in guild.get("members") or [] if m.get("uuid") == uuid), {})
    return {"name": guild.get("name") or "", "tag": guild.get("tag") or "", "members": len(guild.get("members") or []), "rank": me.get("rank") or "", "joined": _time(me.get("joined"))}


def _time(ms: Any) -> str:
    return fmt_time(from_ms(ms)) if ms else ""


def _first_login(raw: dict[str, Any]) -> str:
    """第一次进入的时间；太早的账号没有记录，用资料编号里的时间代替。"""
    if raw.get("firstLogin"):
        return _time(raw["firstLogin"])
    try:
        return fmt_time(datetime.fromtimestamp(int(str(raw["_id"])[:8], 16), timezone.utc))
    except (KeyError, ValueError):
        return ""


async def profile_ctx(uuid: str, player: str) -> dict[str, Any]:
    raw, guild = await asyncio.gather(fetch(uuid), _guild(uuid))
    try:
        now = await identity.status_of(uuid)
    except APINotFoundError:
        raise
    except Exception as e:  # noqa: BLE001
        logger.info("status_unavailable", uuid=uuid, error=repr(e))
        now = {"status": "unknown", "game": None, "mode": None}
    exp = raw.get("networkExp") or 0
    level = network_level(exp)
    floor = int(level)
    need = ((floor + 1 + 2.5) * 50) ** 2 / 2 - 15312.5
    words = gamedata("hypixel_games")
    language = str(raw.get("userLanguage") or "")
    recent = str(raw.get("mostRecentGameType") or "")
    links = (raw.get("socialMedia") or {}).get("links") or {}
    return {
        "player": player,
        "status": now["status"],
        "playing": game_name(now.get("game"), now.get("mode")),
        "recent": game_name(recent),
        "level": f"{level:.2f}",
        "level_pct": (level - floor) * 100,
        "next_level": floor + 1,
        "next_exp": max(0, int(need - exp)),
        "first_login": _first_login(raw),
        "last_login": _time(raw.get("lastLogin")),
        "last_logout": _time(raw.get("lastLogout")),
        "achievement_points": raw.get("achievementPoints") or 0,
        "quests": sum(len(q.get("completions") or []) for q in (raw.get("quests") or {}).values() if isinstance(q, dict)),
        "challenges": sum(int(v) for v in ((raw.get("challenges") or {}).get("all_time") or {}).values()),
        "karma": raw.get("karma") or 0,
        "ranks_gifted": (raw.get("giftingMeta") or {}).get("ranksGiven") or 0,
        "language": words["languages"].get(language, language.replace("_", " ").title()),
        "reward_streak": raw.get("rewardScore") or 0,
        "reward_best": raw.get("rewardHighScore") or 0,
        "reward_total": raw.get("totalRewards") or 0,
        "guild": guild,
        "discord": str(links.get("DISCORD") or ""),
    }


def counts_ctx(data: dict[str, Any]) -> dict[str, Any]:
    """/online 的内容：全部游戏，由多到少。经典游戏合在 LEGACY 里，拆开显示，剩下的人在经典游戏大厅。"""
    counts = {str(k): to_int(v.get("players")) for k, v in (data.get("games") or {}).items() if isinstance(v, dict)}
    classic = {str(k): to_int(v) for k, v in (((data.get("games") or {}).get("LEGACY") or {}).get("modes") or {}).items()}
    if classic:
        counts |= {**classic, "LEGACY": max(0, counts["LEGACY"] - sum(classic.values()))}
    icons, places = {**gamedata("game")["game_icons"], **{g["type"]: g["icon"] for g in games()}}, gamedata("game")["game_places"]
    rows = [{"key": k, "name": game_name(k), "players": n, "icon": icons.get(k, "PAPER")} for k, n in sorted(counts.items(), key=lambda x: -x[1])]
    return {"total": to_int(data.get("playerCount")), "games": [r for r in rows if r["key"] not in places], "places": [r for r in rows if r["key"] in places]}


def game_name(game: Any, mode: Any = "") -> str:
    """BEDWARS → 起床战争 Bed Wars；SkyBlock 会加上所在的岛屿。"""
    game, mode, names = str(game or ""), str(mode or ""), gamedata("game")
    if not game:
        return ""
    name = next((g["name"] for g in games() if g["type"] == game), None) or names["games"].get(game, game.replace("_", " ").title())
    if game == "SKYBLOCK" and mode:
        name += f"，{names['areas'].get(mode, mode.replace('_', ' ').title())}"
    return name

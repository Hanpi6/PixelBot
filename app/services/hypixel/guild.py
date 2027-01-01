"""/guild：公会资料；/guild … list：成员列表；/guild … online：在线的成员。

官方接口给的成员只有 UUID：名字要一个一个问 Mojang，称号要一个一个读 /v2/player，第一次查看整份名单要一两分钟，之后几天内直接使用保存的结果。
在线状态也要一个一个读 /v2/status，而且过几分钟就要重读，所以不放在成员列表里。
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.core import persistent_cache as pc
from app.core.cache import AsyncTTLCache
from app.core.config.settings import settings
from app.core.exceptions import APINotFoundError
from app.core.timeutil import fmt_time, from_ms
from app.gamedata import load
from app.services.hypixel import player as api
from app.services.hypixel.identity import parse_rank, rank_text
from app.services.hypixel.stats import game_name
from app.services.minecraft import player as mc_player

TOP = 10
WAIT = 20.0  # 等名字和称号最多这么久，来不及的在后台继续读，再查一次就有；整份名单按人数再加
STATE_TTL = 180.0  # 在线状态保留多久（秒）
RANK_TTL = 3 * 86400  # 一个公会最多 125 人，每天重读一次太多
_MASTER = {"guild master", "guildmaster"}
_guilds: AsyncTTLCache[dict[str, Any]] = AsyncTTLCache(maxsize=32, default_ttl=300.0)
_states: AsyncTTLCache[dict[str, Any]] = AsyncTTLCache(maxsize=1024, default_ttl=STATE_TTL)
_reading: dict[str, asyncio.Task] = {}
_checking: dict[str, asyncio.Task] = {}
_slots = asyncio.Semaphore(3)  # 一次只占用几个 Hypixel 请求，翻成员名单时其他查询不用排队


def level_of(exp: float) -> tuple[int, float, int]:
    """(等级, 这一级的进度百分比, 升级还要多少经验)。第 15 级以后每级一样多。"""
    steps, level = load("hypixel_games")["guild_levels"], 0
    while exp >= (need := steps[min(level, len(steps) - 1)]):
        exp, level = exp - need, level + 1
    return level, exp / need * 100, int(need - exp)


async def _get(**by: str) -> dict[str, Any]:
    key = repr(by).lower()
    guild = await _guilds.get(key)
    if guild is None:
        guild = await api.fetch_guild(**by)
        if guild:
            await _guilds.set(key, guild)
    return guild


async def find(text: str, *, by_name: bool = False) -> tuple[dict[str, Any], str]:
    """返回 (公会, 查到它的玩家 UUID)。先当作玩家名；没有这个玩家或他没有公会时，再当作公会名。"""
    known = False
    if not by_name and " " not in text:
        try:
            uuid, _ = await mc_player.identify(text)
        except APINotFoundError:
            pass
        else:
            known = True
            if guild := await _get(player=uuid):
                return guild, uuid
    if guild := await _get(name=text):
        return guild, ""
    raise APINotFoundError(f"{text} 未加入公会，也没有同名的公会" if known else f"没有名为 {text} 的玩家或公会" if not by_name else f"公会不存在：{text}")


async def of_player(uuid: str, player: str) -> dict[str, Any]:
    if guild := await _get(player=uuid):
        return guild
    raise APINotFoundError(f"{player} 未加入公会")


def _person_key(uuid: str) -> str:
    return f"guild_person:{uuid}"


async def reading_time(guild: dict[str, Any], online: bool = False) -> int:
    """列出全部成员（online：只看谁在线）大约要读多少秒：Hypixel 每分钟能查的次数有限，已经保存过的不用再读。"""
    new = [m for m in guild.get("members") or [] if await (_states.get(m["uuid"]) if online else pc.get_json(_person_key(m["uuid"]))) is None]
    return round(len(new) * 60 / max(1, settings.hypixel_rate_limit_per_min))


async def _person(uuid: str) -> dict[str, Any]:
    """{name, rank}。rank 是 Hypixel 称号，没有称号时是 None；读不到时没有这一项。"""
    key = _person_key(uuid)
    if hit := await pc.get_json(key):
        return hit
    name = await mc_player.uuid_to_name(uuid)
    try:
        async with _slots:
            raw = await api.fetch_player(uuid)
    except Exception:  # noqa: BLE001 - 称号读不到时仍然显示名字
        return {"name": name or ""}
    out = {"name": name or raw.get("displayname") or "", "rank": parse_rank(raw)}
    if (raw.get("lastLogout") or 0) > (raw.get("lastLogin") or 0):  # 已经下线的不用再读状态
        await _states.set(uuid, {"online": False, "game": ""})
    await pc.set_json(key, out, RANK_TTL)
    return out


async def _state(uuid: str) -> dict[str, Any]:
    """{online, game: 正在玩的游戏}。关闭了在线状态的玩家，接口一律说不在线。"""
    if hit := await _states.get(uuid):
        return hit
    async with _slots:
        session = await api.fetch_session(uuid)
    online = bool(session.get("online"))
    hit = {"online": online, "game": game_name(session.get("gameType"), session.get("mode")) if online else ""}
    await _states.set(uuid, hit)
    return hit


async def _collect(running: dict[str, asyncio.Task], read: Any, uuids: list[str], wait: float) -> dict[str, dict[str, Any]]:
    """同时读几个人，返回来得及的。来不及的继续在后台读，下一次就能直接用。"""
    for u in uuids:
        if u not in running:
            running[u] = asyncio.create_task(read(u))
            running[u].add_done_callback(lambda _, u=u: running.pop(u, None))
    tasks = {u: running[u] for u in uuids}
    if tasks:
        await asyncio.wait(tasks.values(), timeout=wait)
    return {u: t.result() for u, t in tasks.items() if t.done() and not t.cancelled() and not t.exception()}


async def people_of(uuids: list[str], wait: float) -> dict[str, dict[str, Any]]:
    """名字和称号；来不及的先显示已经查到的名字。"""
    return {**{u: {"name": mc_player.known_name(u)} for u in uuids}, **await _collect(_reading, _person, uuids, wait)}


def _week(m: dict[str, Any]) -> int:
    return sum(int(v or 0) for v in (m.get("expHistory") or {}).values())


def _when(ms: Any) -> str:
    return fmt_time(from_ms(ms)) if ms else ""


async def online_ctx(guild: dict[str, Any], uuid: str = "", wait: float = WAIT) -> dict[str, Any]:
    """/guild … online。先看全部成员谁在线，只读在线的人的称号。"""
    uuids = [m["uuid"] for m in guild.get("members") or []]
    states = await _collect(_checking, _state, uuids, wait)
    here = [u for u in uuids if (states.get(u) or {}).get("online")]
    people = await people_of(here, WAIT)
    rows = [{"name": people[u].get("name") or "", "title": people[u].get("rank"), "title_text": rank_text(people[u].get("rank")), "game": states[u]["game"], "me": u == uuid} for u in here]
    rows.sort(key=lambda r: (r["game"], r["name"].lower()))
    return {
        "name": guild.get("name") or "", "tag": guild.get("tag") or "", "tag_color": str(guild.get("tagColor") or "GRAY").lower(), "count": len(uuids),
        "members": rows, "unchecked": len(uuids) - len(states), "unread": sum("rank" not in people[u] for u in here),
    }  # fmt: skip


async def guild_ctx(guild: dict[str, Any], uuid: str = "", listing: bool = False, wait: float = WAIT) -> dict[str, Any]:
    """listing 为 True 时是全部成员的名单，否则是公会资料。"""
    members, ranks = guild.get("members") or [], guild.get("ranks") or []
    order = {str(r.get("name")).lower(): int(r.get("priority") or 0) for r in ranks}
    default = next((str(r["name"]) for r in ranks if r.get("default")), "Member")

    def rank(m: dict[str, Any]) -> str:
        name = str(m.get("rank") or "")
        return "Guild Master" if name.lower() in _MASTER else name if name.lower() in order else default  # 改过名的旧职位算默认职位

    def place(m: dict[str, Any]) -> tuple:
        r = rank(m).lower()
        return -(10**9 if r in _MASTER else order.get(r, 0)), -_week(m), m.get("joined") or 0

    people = sorted(members, key=place)
    shown = people if listing else []
    top = [] if listing else sorted((m for m in people if _week(m)), key=_week, reverse=True)[:TOP]
    master = [m for m in people[:1] if rank(m).lower() in _MASTER]
    people_info = await people_of(list(dict.fromkeys(m["uuid"] for m in [*shown, *top, *master])), wait)


    def row(m: dict[str, Any], no: int) -> dict[str, Any]:
        who = people_info.get(m["uuid"]) or {}
        return {"no": no, "name": who.get("name") or "", "title": who.get("rank"), "title_text": rank_text(who.get("rank")), "rank": rank(m), "week": _week(m), "joined": _when(m.get("joined")), "quests": m.get("questParticipation") or 0, "me": m["uuid"] == uuid}

    days: dict[str, int] = {}
    for m in members:
        for day, exp in (m.get("expHistory") or {}).items():
            days[day] = days.get(day, 0) + int(exp or 0)
    counts: dict[str, int] = {}
    for m in members:
        counts[rank(m)] = counts.get(rank(m), 0) + 1
    tags = {str(r.get("name")): r.get("tag") or "" for r in ranks}
    level, pct, left = level_of(float(guild.get("exp") or 0))
    best = guild.get("achievements") or {}
    games = sorted((guild.get("guildExpByGameType") or {}).items(), key=lambda g: g[1] or 0, reverse=True)
    return {
        "name": guild.get("name") or "", "tag": guild.get("tag") or "", "tag_color": str(guild.get("tagColor") or "GRAY").lower(), "description": guild.get("description") or "",
        "level": level, "level_pct": pct, "next_exp": left, "exp": int(guild.get("exp") or 0),
        "created": _when(guild.get("created")), "count": len(members), "joinable": bool(guild.get("joinable")),
        "master": next(((people_info.get(m["uuid"]) or {}).get("name") or "" for m in master), ""),
        "preferred": [game_name(g) for g in guild.get("preferredGames") or []],
        "week": sum(days.values()), "days": [{"date": d, "exp": days[d]} for d in sorted(days, reverse=True)],
        "games": [{"name": game_name(g), "exp": int(v)} for g, v in games if v][:10],
        "ranks": [{"name": r, "tag": tags.get(r, ""), "count": n} for r, n in sorted(counts.items(), key=lambda x: -(10**9 if x[0].lower() in _MASTER else order.get(x[0].lower(), 0)))],
        "best_exp": int(best.get("EXPERIENCE_KINGS") or 0), "best_online": int(best.get("ONLINE_PLAYERS") or 0), "best_wins": int(best.get("WINNERS") or 0),
        "top": [row(m, i) for i, m in enumerate(top, 1)], "members": [row(m, i) for i, m in enumerate(shown, 1)],
        "unread": sum("rank" not in (people_info.get(m["uuid"]) or {}) for m in [*shown, *top]),
    }  # fmt: skip

"""卡片标题里的玩家信息：Hypixel 称号、在线状态。

称号很少变，缓存 1 小时；在线状态缓存 1 分钟。读不到时卡片照常发送，状态显示为「未知」。
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import structlog

from app.core.cache import AsyncTTLCache
from app.core.timeutil import fmt_time, from_ms
from app.gamedata import load
from app.services.hypixel import player as api

logger = structlog.get_logger("hypixel.identity")

_players: AsyncTTLCache[dict[str, Any]] = AsyncTTLCache(maxsize=1024, default_ttl=3600.0)
_online: AsyncTTLCache[dict[str, Any]] = AsyncTTLCache(maxsize=1024, default_ttl=60.0)
WAIT = 5.0  # 称号和状态只是附加信息，不能让查询等太久


def parse_rank(player: dict[str, Any]) -> dict[str, Any] | None:
    """Hypixel 称号 → {"text": "MVP", "plus": "++", "color": "gold", "plus_color": "red"}；没有称号时返回 None。"""
    ranks = load("game")["ranks"]
    prefix = re.sub(r"§.|[\[\]]", "", str(player.get("prefix") or "")).strip()
    names = [player.get(k) for k in ("rank", "monthlyPackageRank", "newPackageRank", "packageRank")]
    known = next((k for k, r in ranks.items() if prefix == r["text"] + r.get("plus", "")), prefix)  # 前缀写的是显示的文字，例如 [YOUTUBE]
    key = known or next((n for n in names if n and n not in ("NONE", "NORMAL")), None)
    if not key:
        return None
    rank = dict(ranks.get(key) or {"text": str(key).replace("_", " ").title(), "color": "gray"})  # 没登记过的称号也显示出来
    if key == "SUPERSTAR" and player.get("monthlyRankColor"):
        rank["color"] = str(player["monthlyRankColor"]).lower()
    if key in ("SUPERSTAR", "MVP_PLUS") and player.get("rankPlusColor"):
        rank["plus_color"] = str(player["rankPlusColor"]).lower()
    return rank


def rank_text(rank: dict[str, Any] | None) -> str:
    """文字版的称号：[MVP++]"""
    return f"[{rank['text']}{rank.get('plus') or ''}]" if rank else ""


async def _player(uuid: str, *, fresh: bool = False) -> dict[str, Any]:
    hit = None if fresh else await _players.get(uuid)
    if hit is None:
        hit = await remember(uuid, await api.fetch_player(uuid))
    return hit


async def remember(uuid: str, raw: dict[str, Any]) -> dict[str, Any]:
    """其他地方读到完整资料时也存一份，标题就不用再读一次。"""
    hit = {"rank": parse_rank(raw), "last_login": raw.get("lastLogin"), "last_logout": raw.get("lastLogout"), "at": time.time()}
    await _players.set(uuid, hit)
    return hit


async def rank_of(uuid: str) -> dict[str, Any] | None:
    try:
        return (await asyncio.wait_for(_player(uuid.replace("-", "").lower()), WAIT))["rank"]
    except Exception as e:  # noqa: BLE001
        logger.info("rank_unavailable", uuid=uuid, error=repr(e))
        return None


async def status_of(uuid: str) -> dict[str, Any]:
    """在线状态。读取失败时抛出错误。"""
    hit = await _online.get(uuid)
    if hit is not None:
        return hit
    session = await api.fetch_session(uuid)
    if session.get("online"):
        hit = {"status": "online", "game": session.get("gameType"), "mode": session.get("mode"), "last_logout": None}
    else:
        p = await _player(uuid)
        still_in = (p["last_login"] or 0) > (p["last_logout"] or 0)  # 缓存里还是上线时的记录
        if time.time() - p["at"] > (30 if still_in else 600):
            p = await _player(uuid, fresh=True)
        # 关闭了在线状态的玩家：接口说不在线，但没有登录记录，或者登录之后没有下线
        known = p["last_logout"] and p["last_logout"] >= (p["last_login"] or 0)
        hit = {"status": "offline" if known else "unknown", "game": None, "mode": None, "last_logout": p["last_logout"] if known else None}
    await _online.set(uuid, hit)
    return hit


async def load_identity(uuid: str | None) -> dict[str, Any]:
    """返回 {"rank", "status": online/offline/unknown, "game", "mode", "last_logout"}，不会抛出错误。"""
    out: dict[str, Any] = {"rank": None, "status": "unknown", "game": None, "mode": None, "last_logout": None}
    if not uuid:
        return out
    key = uuid.replace("-", "").lower()

    async def status() -> dict[str, Any]:
        try:
            return await asyncio.wait_for(status_of(key), WAIT)
        except Exception as e:  # noqa: BLE001
            logger.info("status_unavailable", uuid=key, error=repr(e))
            return {}

    rank = await rank_of(key)  # 先读玩家资料，下面判断离线时可以直接用缓存
    return {**out, "rank": rank, **await status()}


async def people_of(uuids: list[str]) -> dict[str, dict[str, Any]]:
    """几个玩家的称号和在线状态：{uuid: load_identity 的结果}。"""
    return dict(zip(uuids, await asyncio.gather(*(load_identity(u) for u in uuids))))


def last_seen(who: dict[str, Any] | None) -> str:
    """「在线」「最后上线 2026-12-26 23:58:12」；玩家关闭了在线状态时是「上线时间未公开」。"""
    if (who or {}).get("status") == "online":
        return "在线"
    at = from_ms(who["last_logout"]) if who and who.get("last_logout") else None
    if at is None:
        return "上线时间未公开" if who else ""
    return "最后上线 " + fmt_time(at)

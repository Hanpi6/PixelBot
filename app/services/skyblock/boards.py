"""Hypixel 公开的两块公告：Fire Sale（限时商店）和本期 Bingo。

/firesale 和 /bingo 用；Fire Sale 也是更新订阅的一个来源，公布新的一批时推送。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from app.core import persistent_cache as pc
from app.core.exceptions import APINotFoundError
from app.core.numbers import to_int
from app.core.timeutil import fmt_time, from_ms, now_ms, zone_name
from app.services.hypixel.public import fetch_public
from app.services.skyblock import items
from app.services.skyblock import player as sb_player
from app.services.skyblock.extras import count, span
from app.services.skyblock.format import pretty_id
from app.services.updates.common import UpdateItem

_FIRESALE_TTL, _BINGO_TTL = 600, 600


def _guess_name(item: str) -> str:
    """新皮肤通常还没有加进官方的物品资料，用编号写成名字。"""
    pet = item.removeprefix("PET_SKIN_")
    return f"{pretty_id(pet)} Pet Skin" if pet != item else pretty_id(item)


async def _sales(force: bool = False) -> list[dict[str, Any]]:
    """正在进行和已经公布的 Fire Sale，按开始时间排。"""
    data = await pc.get_or_fetch("skyblock:firesales", _FIRESALE_TTL, lambda: fetch_public("/v2/skyblock/firesales"), force=force)
    out = []
    for s in data.get("sales") or []:
        item = str(s.get("item_id") or "")
        out.append({"id": item, "name": await items.item_name(item, _guess_name(item)), "start": to_int(s.get("start")), "end": to_int(s.get("end")), "amount": to_int(s.get("amount")), "price": to_int(s.get("price"))})
    return sorted(out, key=lambda s: (s["start"], s["name"]))


async def firesale_context() -> dict[str, Any]:
    now, sales = now_ms(), []
    for s in await _sales():
        state = "ended" if s["end"] <= now else "ongoing" if s["start"] <= now else "upcoming"
        wait = {"ended": "已结束", "ongoing": f"剩余 {span(s['end'] - now)}", "upcoming": f"{span(s['start'] - now)}后开始"}[state]
        sales.append({"name": s["name"], "icon": s["id"], "amount": s["amount"], "price": s["price"], "state": state, "wait_text": wait, "start_text": fmt_time(from_ms(s["start"])), "end_text": fmt_time(from_ms(s["end"]))})
    return {"sales": sales, "zone": zone_name()}


async def fetch_firesales(force: bool = False) -> list[UpdateItem]:
    """同一时间开始的算一批，一批只推送一次。"""
    batches: dict[int, list[dict[str, Any]]] = {}
    for s in await _sales(force):
        batches.setdefault(s["start"], []).append(s)
    return [
        UpdateItem(
            source="firesale", ref_id="firesale", event_key=f"sale:{start}:{'+'.join(s['id'] for s in batch)}"[:180], category="sale", title="、".join(s["name"] for s in batch)[:200], summary="",
            published_at=None, details={"start": start, "end": batch[0]["end"], "items": [{k: s[k] for k in ("name", "amount", "price")} for s in batch]},
        )
        for start, batch in sorted(batches.items(), reverse=True)
    ]  # fmt: skip


def _plain(text: Any) -> str:
    return re.sub(r"§.", "", str(text or "")).replace("  ", " ").strip()


def bingo_view(board: dict[str, Any], event: dict[str, Any] | None, now: datetime | None = None) -> dict[str, Any]:
    """本期 Bingo。event 是玩家在这一期的记录；没有查玩家时是 None。"""
    done = set((event or {}).get("completed_goals") or [])
    goals = []
    for g in board.get("goals") or []:
        tiers, now_at = g.get("tiers") or [], to_int(g.get("progress"))
        tier = sum(now_at >= t for t in tiers)
        goals.append({
            "name": _plain(g.get("name")), "about": _plain(g.get("lore")), "community": bool(tiers), "done": str(g.get("id")) in done, "tier": tier, "tiers": len(tiers),
            "progress": now_at, "goal": tiers[-1] if tiers else 0, "pct": min(100.0, now_at / tiers[-1] * 100) if tiers else None,
        })  # fmt: skip
    start, end = to_int(board.get("start")), to_int(board.get("end"))
    at = now_ms() if now is None else int(now.timestamp() * 1000)
    state = "已结束" if end <= at else f"剩余 {span(end - at)}" if start <= at else f"{span(start - at)}后开始"
    own = [g for g in goals if not g["community"]]
    return {
        "name": str(board.get("name") or ""), "number": board.get("id"), "modifier": str(board.get("modifier") or "NORMAL").replace("_", " ").title(), "start_text": fmt_time(from_ms(start)), "end_text": fmt_time(from_ms(end)), "state": state, "ongoing": start <= at < end,
        "personal": own, "community": [g for g in goals if g["community"]], "completed": sum(g["done"] for g in own), "points": (event or {}).get("points"), "joined": event is not None,
    }  # fmt: skip


async def bingo_context(uuid: str = "") -> dict[str, Any]:
    board = await pc.get_or_fetch("skyblock:bingo", _BINGO_TTL, lambda: fetch_public("/v2/resources/skyblock/bingo"))
    if not uuid:
        return {**bingo_view(board, None), "asked": False, "past": 0, "past_points": 0}
    try:
        events = await sb_player.get_bingo(uuid)
    except APINotFoundError:  # 没有参加过 Bingo 的玩家，官方返回 404
        events = []
    mine = next((e for e in events if to_int(e.get("key")) == to_int(board.get("id"))), None)
    return {**bingo_view(board, mine), "asked": True, "past": len(events), "past_points": sum(to_int(e.get("points")) for e in events)}


def push_note(details: dict[str, Any]) -> str:
    """订阅推送里的说明：时间、数量和价格。"""
    if not details.get("start"):
        return ""
    lines = [f"{fmt_time(from_ms(details['start']))} 至 {fmt_time(from_ms(details['end']))}"]
    return "\n".join(lines + [f"· {i['name']}：{i['price']:,} Gems，限量 {count(i['amount'])}" for i in details.get("items") or []])

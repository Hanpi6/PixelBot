"""玩家上架的物品（/ah）和单件物品的详情（/inspect）。

优先读 Hypixel 官方接口（需要密钥，资料最完整，有物品说明原文）；没有密钥或连不上时用 SkyCofl。
"""

from __future__ import annotations

import asyncio
from datetime import timezone
from typing import Any

from app.core.config.settings import settings
from app.core.cpu import run_cpu
from app.core.exceptions import APIError
from app.core.timeutil import now_ms, parse_dt
from app.services import coflnet
from app.services.auction import parse_auction
from app.services.hypixel import player as hypixel


def _ms(value: Any) -> int | None:
    at = parse_dt(value)
    return int(at.replace(tzinfo=timezone.utc).timestamp() * 1000) if at else None


def _official(raw: dict[str, Any]) -> dict[str, Any]:
    """官方的一条拍卖记录。"""
    data = raw.get("item_bytes")
    item = parse_auction({**raw, "item_bytes": data.get("data") if isinstance(data, dict) else data})
    pet = (item.get("pet_info") or {}).get("type")
    bids = sorted(raw.get("bids") or [], key=lambda b: b["timestamp"], reverse=True)
    return {
        "uuid": raw["uuid"], "item_name": raw.get("item_name"), "item_id": f"PET_{pet}" if pet else item["item_id"], "tier": raw.get("tier") or "", "bin": item["bin"],
        "starting": raw.get("starting_bid"), "highest": raw.get("highest_bid_amount") or 0, "start_ms": raw.get("start"), "end_ms": raw.get("end"),
        "seller": raw.get("auctioneer"), "claimed": bool(raw.get("claimed")), "lore": raw.get("item_lore") or "", "enchantments": item["enchantments"], "count": item.get("count"),
        "bids": [{"bidder": b["bidder"], "amount": b["amount"], "at_ms": b["timestamp"]} for b in bids],
    }  # fmt: skip


def _cofl(raw: dict[str, Any]) -> dict[str, Any]:
    """SkyCofl 的一条拍卖记录。玩家列表里的字段比较少。"""
    bids = sorted(raw.get("bids") or [], key=lambda b: b["amount"], reverse=True)
    return {
        "uuid": raw.get("uuid") or raw.get("auctionId"), "item_name": raw.get("itemName"), "item_id": raw.get("tag"), "tier": raw.get("tier") or "", "bin": bool(raw.get("bin")),
        "starting": raw.get("startingBid"), "highest": raw.get("highestBidAmount") or raw.get("highestBid") or 0, "start_ms": _ms(raw.get("start")), "end_ms": _ms(raw.get("end")),
        "seller": raw.get("auctioneerId"), "claimed": False, "lore": "", "count": raw.get("count"), "created_ms": _ms(raw.get("itemCreatedAt")),
        "item_uuid": (raw.get("flatNbt") or {}).get("uuid"),
        "enchantments": {str(e["type"]).lower(): int(e.get("level") or 0) for e in raw.get("enchantments") or []},
        "bids": [{"bidder": b["bidder"], "amount": b["amount"], "at_ms": _ms(b.get("timestamp"))} for b in bids],
    }  # fmt: skip


def state(a: dict[str, Any]) -> str:
    """active 在售，sold 已售出，expired 到期没有卖出。"""
    if a["highest"] and (a["bin"] or (a["end_ms"] or 0) <= now_ms()):
        return "sold"
    return "active" if (a["end_ms"] or 0) > now_ms() else "expired"


async def by_player(uuid: str) -> tuple[list[dict[str, Any]], str]:
    """返回 (还没有领取的拍卖, 来源)。来源是 SkyCofl 时只有在售的，因为它不知道有没有领取。"""
    if settings.hypixel_api_key:
        try:
            raw = (await hypixel._get("/v2/skyblock/auction", {"player": uuid})).get("auctions") or []
            rows = await run_cpu(lambda: [_official(a) for a in raw if not a.get("claimed")])
            return rows, "Hypixel"
        except APIError:
            if not settings.coflnet_enabled:
                raise
    rows: list[dict[str, Any]] = []
    for page in range(4):  # 每页 10 个，结束时间晚的在前面
        got = [_cofl(a) for a in await coflnet.player_auctions(uuid, page)]
        rows += [a for a in got if state(a) == "active"]
        if len(got) < 10 or (got[-1]["end_ms"] or 0) <= now_ms():
            break
    return rows, "SkyCofl"


async def one(auction: str) -> dict[str, Any] | None:
    """一件物品的详情；两个来源合在一起，都读不到时返回 None 或抛出错误。"""

    async def official() -> dict[str, Any] | None:
        found = (await hypixel._get("/v2/skyblock/auction", {"uuid": auction})).get("auctions") or []
        return await run_cpu(_official, found[0]) if found else None

    async def cofl() -> dict[str, Any] | None:
        raw = await coflnet.auction(auction)
        return _cofl(raw) if raw else None

    jobs = [f() for f, on in ((cofl, settings.coflnet_enabled), (official, bool(settings.hypixel_api_key))) if on]
    if not jobs:
        raise APIError("SkyCofl 已关闭，且未配置 Hypixel 密钥")
    got = await asyncio.gather(*jobs, return_exceptions=True)
    out: dict[str, Any] = {}
    for part in got:
        if isinstance(part, dict):  # 官方的在后面，两边都有时用官方的
            out |= {k: v for k, v in part.items() if v not in (None, "", {}, [])} if out else part
    if not out and (error := next((e for e in got if isinstance(e, BaseException)), None)):
        raise error
    return out or None

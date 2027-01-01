"""SkyCofl（sky.coflnet.com）公开 API：按物品查询全服最低 BIN 与历史成交价。

- 免费、无需 Key；限额每 IP 100 次/分钟、30 次/10 秒，要求带 User-Agent，展示时注明来源
- 仅限个人非商业用途，不得转售或批量再分发数据
- 官方 AH 接口只能整页下载（约 45 页、每页 1.3MB），这里一次查询只有几十 KB 且覆盖全服
- 连续失败时暂停 5 分钟，由调用方改走官方扫描，避免每次查询都等待超时
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

import structlog

from app.core.cache import AsyncTTLCache
from app.core.config.settings import settings
from app.core.cpu import run_cpu
from app.core.exceptions import APIError
from app.core.http_client import APIClient, http_manager
from app.core.timeutil import now_ms, parse_dt, utcnow
from app.services.skyblock import items as item_db

logger = structlog.get_logger("coflnet")

_BASE = "https://sky.coflnet.com/api"
_COOLDOWN = 300.0
_MAX_PRICE = 50_000_000_000

_api = APIClient(name="coflnet", base_url=_BASE, rate=1.0, burst=3, timeout=8.0, max_retries=0)
_bins_cache: AsyncTTLCache[list[dict[str, Any]]] = AsyncTTLCache(maxsize=64, default_ttl=120.0)
_history_cache: AsyncTTLCache[list[dict[str, Any]]] = AsyncTTLCache(maxsize=64, default_ttl=3600.0)
_bazaar_cache: AsyncTTLCache[list[dict[str, Any]]] = AsyncTTLCache(maxsize=32, default_ttl=300.0)
_listing_cache: AsyncTTLCache[tuple[list[dict[str, Any]], int]] = AsyncTTLCache(maxsize=32, default_ttl=120.0)
_tag_cache: AsyncTTLCache[str] = AsyncTTLCache(maxsize=256, default_ttl=86400.0)
_down_until = 0.0
_failures = 0  # 连续失败的次数。偶尔一次超时不停用，连续两次才暂停


class _BadRequest(APIError):
    """物品或筛选条件不被识别（4xx）；服务本身正常，不触发冷却。"""


async def _get(path: str, params: dict[str, Any] | None = None) -> Any:
    global _down_until, _failures
    if time.monotonic() < _down_until:
        raise APIError("SkyCofl 暂不可用")
    try:
        resp = await _api.request(
            http_manager.client,
            "GET",
            f"{_BASE}{path}",
            params=params,
            headers={"User-Agent": settings.modrinth_user_agent},
            expect_status={200, 400, 404},
        )
        if resp.status_code in (400, 404):
            raise _BadRequest(f"SkyCofl 无法识别该查询：{path}")
        if resp.status_code != 200:
            raise APIError(f"SkyCofl 返回 HTTP {resp.status_code}")
        data = json.loads(resp.text)
        _failures = 0
        return data
    except _BadRequest:
        raise
    except (APIError, ValueError) as e:
        _failures += 1
        if _failures >= 2:
            _failures, _down_until = 0, time.monotonic() + _COOLDOWN
        logger.warning("coflnet_unavailable", error=str(e), paused=_down_until > time.monotonic())
        raise e if isinstance(e, APIError) else APIError("SkyCofl 返回了无法解析的内容") from e


def _normalize(text: str) -> str:
    return text.strip().upper().replace(" ", "_").replace("-", "_")


async def resolve_tag(query: str) -> str | None:
    """物品名或 ID → SkyBlock 物品标签。先查本地物品库，没有完全匹配时用 SkyCofl 搜索。"""
    query = query.strip()
    if not query:
        return None
    try:
        items = await item_db.get_items_map(sync_if_empty=False)
    except Exception:  # noqa: BLE001
        items = {}
    tag = _normalize(query)
    if tag in items:
        return tag
    lowered = query.lower()
    for item in items.values():
        if str(item["name"]).lower() == lowered:
            return str(item["id"])
    cached = await _tag_cache.get(lowered)
    if cached:
        return cached
    try:
        found = await _get(f"/item/search/{quote(query, safe='')}")
    except _BadRequest:
        return None
    first = next((x for x in found or [] if isinstance(x, dict) and x.get("id")), None)
    if first is None:
        return None
    await _tag_cache.set(lowered, str(first["id"]))
    return str(first["id"])


async def same_name_tags(tag: str) -> list[str]:
    """游戏改版时会留下名字一样的旧物品（God Potion 有新旧两个编号），查询时要一起找。tag 排第一。"""
    try:
        items = await item_db.get_items_map(sync_if_empty=False)
    except Exception:  # noqa: BLE001
        items = {}
    name = (items.get(tag) or {}).get("name")
    return [tag, *(i for i, it in items.items() if i != tag and name and it["name"] == name)][:8]


def _filter_params(
    min_price: float | None,
    max_price: float | None,
    stars: int | None,
    reforge: str | None,
    enchant: str | None,
) -> dict[str, str]:
    params: dict[str, str] = {}
    if min_price is not None or max_price is not None:
        params["StartingBid"] = f"{int(min_price or 0)}-{int(max_price or _MAX_PRICE)}"
    if stars is not None:
        params["Stars"] = str(int(stars))
    if reforge:
        params["Reforge"] = reforge
    if enchant:
        name, _, level = str(enchant).lower().partition(":")
        params[name] = f"{int(level) if level.isdigit() else 1}-10"
    return params


def _parse(auction: dict[str, Any]) -> dict[str, Any]:
    """转换为与 auction.parse_auction 相同的结构。"""
    end = parse_dt(auction.get("end"))
    end_ms = int(end.replace(tzinfo=timezone.utc).timestamp() * 1000) if end else None
    nbt = auction.get("flatNbt") or {}
    stars = str(nbt.get("upgrade_level") or "")
    reforge = str(auction.get("reforge") or "").lower()
    return {
        "uuid": auction.get("uuid"),
        "item_name": auction.get("itemName"),
        "item_id": auction.get("tag"),
        "tier": auction.get("tier"),
        "bin": True,
        "price": auction.get("startingBid"),
        "end_ms": end_ms,
        "auctioneer": auction.get("auctioneerId"),
        "modifier": reforge if reforge and reforge != "none" else None,
        "stars": int(stars) if stars.isdigit() else None,
        "enchantments": {
            str(e.get("type")).lower(): int(e.get("level") or 0)
            for e in auction.get("enchantments") or []
            if isinstance(e, dict)
        },
    }


async def active_bins(
    tag: str,
    *,
    min_price: float | None = None,
    max_price: float | None = None,
    stars: int | None = None,
    reforge: str | None = None,
    enchant: str | None = None,
) -> list[dict[str, Any]]:
    """全服最低的 10 条在售 BIN（按价格升序）。"""
    params = _filter_params(min_price, max_price, stars, reforge, enchant)
    key = f"{tag}?{sorted(params.items())}"
    bins = await _bins_cache.get(key)
    if bins is None:
        path = f"/auctions/tag/{quote(tag, safe='')}/active/bin"
        if reforge:
            # 远端重铸名大小写不统一（Heroic / withered），两种写法都试
            bins = []
            for name in (reforge.capitalize(), reforge.lower()):
                try:
                    bins = await _get(path, {**params, "Reforge": name})
                except _BadRequest:
                    continue
                if bins:
                    break
        else:
            bins = await _get(path, params or None)
        bins = [_parse(a) for a in bins or [] if a.get("bin") and a.get("startingBid")]
        bins.sort(key=lambda x: x["price"])
        await _bins_cache.set(key, bins)
    now = now_ms()
    return [
        {**b, "remaining_seconds": max(0, (b["end_ms"] - now) // 1000) if b["end_ms"] else None}
        for b in bins
        if not b["end_ms"] or b["end_ms"] > now
    ]


def _end_ms(value: Any) -> int | None:
    end = parse_dt(value)
    return int(end.replace(tzinfo=timezone.utc).timestamp() * 1000) if end else None


async def listings(tags: list[str], *, reforge: str | None = None, limit: int = 200, **filters: Any) -> tuple[list[dict[str, Any]], int]:
    """全服在售 BIN，从便宜到贵，返回 (最多 limit 个, 一共几个)。每次请求 100 个，约 35 KB。"""
    base = {"tags": ",".join(tags), "Bin": "true", **_filter_params(reforge=None, **filters)}
    key = f"{sorted(base.items())}|{reforge}|{limit}"
    hit = await _listing_cache.get(key)
    if hit is None:
        rows, total = [], 0
        # 远端重铸名大小写不统一（Heroic / withered），两种写法都试
        for name in dict.fromkeys((reforge.capitalize(), reforge.lower())) if reforge else (None,):
            params = {**base, **({"Reforge": name} if name else {}), "orderBy": "LOWEST_PRICE", "pageSize": "100"}
            for page in range(-(-limit // 100)):
                try:
                    data = await _get("/auctions/active/filter", {**params, "page": str(page)})
                except _BadRequest:
                    if reforge:
                        break
                    raise
                rows += data.get("items") or []
                total = int(data.get("totalCount") or 0)
                if len(rows) >= total:
                    break
            if rows:
                break
        hit = [
            {
                "uuid": a.get("uuid"), "item_name": a.get("itemName"), "item_id": a.get("tag"), "tier": a.get("tier"), "price": a["startingBid"], "count": a.get("count") or 1,
                "seller": a.get("playerName") or a.get("auctioneerId"), "end_ms": _end_ms(a.get("end")),
            }
            for a in rows if a.get("bin") and a.get("startingBid")
        ][:limit], total  # fmt: skip
        await _listing_cache.set(key, hit)
    now = now_ms()
    return [{**r, "remaining_seconds": (r["end_ms"] - now) // 1000 if r["end_ms"] else None} for r in hit[0] if not r["end_ms"] or r["end_ms"] > now], hit[1]


async def player_auctions(uuid: str, page: int = 0) -> list[dict[str, Any]]:
    """这个玩家的拍卖，每页 10 个，结束时间晚的在前面。"""
    try:
        return await _get(f"/player/{uuid}/auctions", {"page": str(page)}) or []
    except _BadRequest:  # 从来没有上架过
        return []


async def auction(uuid: str) -> dict[str, Any] | None:
    try:
        return await _get(f"/auction/{uuid}") or None
    except _BadRequest:
        return None


async def bazaar_history(tag: str, hours: float) -> list[dict[str, Any]]:
    """集市最近 hours 小时的价格，从旧到新：[{at, buy, sell, buy_week, sell_week, asks, bids}]。asks、bids 是卖单和买单里一共多少个。

    一小时内每 20 秒一个点，一天内每 5 分钟，一周内每 2 小时，更久是每天一个（最远约 2000 天）。
    """
    kind = next((k for limit, k in ((1, "hour"), (24, "day"), (168, "week")) if hours <= limit), "range")
    path, params = f"/bazaar/{quote(tag, safe='')}/history", None
    if kind == "range":
        day = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        params = {"start": (day - timedelta(hours=hours)).isoformat() + "Z", "end": (day + timedelta(days=1)).isoformat() + "Z"}
    else:
        path += f"/{kind}"
    key = f"{path}?{params}"
    cached = await _bazaar_cache.get(key)
    if cached is not None:
        return [dict(p) for p in cached]

    def parse(rows: Any) -> list[dict[str, Any]]:
        points = [
            {"at": _naive(r["timestamp"]), "buy": r["buy"], "sell": r["sell"], "buy_week": r.get("buyMovingWeek"), "sell_week": r.get("sellMovingWeek"), "asks": r.get("buyVolume"), "bids": r.get("sellVolume"),
             "buy_low": r.get("minBuy"), "sell_high": r.get("maxSell")}
            for r in rows or [] if r.get("buy") and r.get("sell") and r.get("timestamp")
        ]  # fmt: skip
        return sorted(points, key=lambda p: p["at"])

    try:
        rows = await _get(path, params)
    except _BadRequest:
        rows = []
    points = await run_cpu(parse, rows)
    await _bazaar_cache.set(key, points, ttl=60.0 if kind == "hour" else 300.0)
    return [dict(p) for p in points]


def _naive(text: str) -> datetime:
    """SkyCofl 的时间是 UTC；秒的小数位数不固定，只取到秒。"""
    return datetime.fromisoformat(re.sub(r"(\.\d+)?Z?$", "", text))


async def sold_history(tag: str, span: str = "month") -> list[dict[str, Any]]:
    """成交记录：[{at, min, avg, volume}]（时间升序，跳过没有成交的）。

    span：day、week 是每小时，month 是近 30 天每天，full 是从 2020 年开始每天（约 180 KB）。
    """
    cached = await _history_cache.get(f"{tag}:{span}")
    if cached is not None:
        return cached
    rows = await _get(f"/item/price/{quote(tag, safe='')}/history/{span}")
    days = [
        {"at": parse_dt(r.get("time")), "min": float(r["min"]), "avg": float(r.get("avg") or r["min"]), "volume": int(r["volume"])}
        for r in rows or []
        if r.get("volume") and r.get("min")
    ]
    days.sort(key=lambda d: d["at"])
    await _history_cache.set(f"{tag}:{span}", days)
    return days


async def sold_median(tag: str) -> tuple[float, float] | None:
    """近两天的成交中位数和每天成交量，不含用过 R3K 的；没有成交时返回 None。"""
    try:
        data = await _get(f"/item/price/{quote(tag, safe='')}", {"Recombobulated": "false"})
    except _BadRequest:
        return None
    price, volume = float((data or {}).get("median") or 0), float((data or {}).get("volume") or 0)
    return (price, volume) if price > 0 and volume > 0 else None

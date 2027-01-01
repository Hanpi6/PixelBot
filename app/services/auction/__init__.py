"""Auction House（拍卖行）服务。

流量说明：/v2/skyblock/auctions 每页压缩后约 1.27MB（1000 条），全部约 45 页。
因此本模块：
- 单页结果持久缓存（默认 15 分钟）+ 进程内缓存 + 单飞锁
- 单次搜索默认只拉 AH_MAX_PAGES_PER_QUERY（默认 2）页
- 拉到的每一页都会顺手更新本地价格索引（ah_price_index）与价格历史
- Networth 只读本地索引，不会触发行情抓取
"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from statistics import median
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import app.database as db
from app.core import persistent_cache as pc
from app.core.cache import AsyncTTLCache
from app.core.config.settings import settings
from app.core.cpu import run_cpu
from app.core.exceptions import APIError
from app.core.numbers import to_float
from app.core.timeutil import from_ms, now_ms, utcnow
from app.database.models_business import AhPriceHistory, AhPriceIndex, AhRecentPrice
from app.services import coflnet
from app.services.bazaar.lookup import by_day
from app.services.hypixel.public import fetch_public
from app.services.skyblock import items as item_db
from app.services.skyblock import leveling as lv
from app.services.skyblock.nbt import decode_item_bytes

logger = structlog.get_logger("ah")

_mem_pages: AsyncTTLCache[dict[str, Any]] = AsyncTTLCache(
    maxsize=4, default_ttl=float(settings.ah_page_cache_ttl)
)
# 已解析的 BIN 列表（同一页 NBT 只解析一次）；key 含 lastUpdated，页面刷新后自动失效
_parsed_pages: AsyncTTLCache[list[dict[str, Any]]] = AsyncTTLCache(
    maxsize=4, default_ttl=float(settings.ah_page_cache_ttl)
)
# 单页只保留后续会用到的字段；item_lore / bids / coop 等占大半体积且从不读取
_AUCTION_FIELDS = (
    "uuid",
    "auctioneer",
    "item_name",
    "tier",
    "category",
    "bin",
    "starting_bid",
    "highest_bid_amount",
    "end",
    "item_bytes",
)
_index_mem: AsyncTTLCache[dict[str, dict[str, Any]]] = AsyncTTLCache(maxsize=1, default_ttl=60.0)
_locks: dict[str, asyncio.Lock] = {}
_ended_mem: AsyncTTLCache[dict[str, Any]] = AsyncTTLCache(maxsize=1, default_ttl=120.0)
_recent_mem: AsyncTTLCache[dict[str, dict[str, Any]]] = AsyncTTLCache(maxsize=1, default_ttl=30.0)
_META_KEY = "skyblock:ah:meta"
_INDEX_META_KEY = "skyblock:ah:index_meta"


def _lock(key: str) -> asyncio.Lock:
    lock = _locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _locks[key] = lock
    return lock


def _now_ms() -> int:
    return now_ms()


def _slim_page(raw_data: dict[str, Any], page: int) -> dict[str, Any]:
    """裁剪单页响应中用不到的字段。"""
    return {
        "page": raw_data.get("page", page),
        "totalPages": raw_data.get("totalPages") or 1,
        "totalAuctions": raw_data.get("totalAuctions") or 0,
        "lastUpdated": raw_data.get("lastUpdated"),
        "auctions": [
            {k: a.get(k) for k in _AUCTION_FIELDS} for a in raw_data.get("auctions") or []
        ],
    }


def _parse_bins(auctions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [parse_auction(a) for a in auctions if a.get("bin")]


async def _page_bins(page: int, data: dict[str, Any]) -> list[dict[str, Any]]:
    """返回某页已解析的 BIN（调用方不得修改列表内的 dict）。"""
    key = f"{page}:{data.get('lastUpdated')}"
    cached = await _parsed_pages.get(key)
    if cached is not None:
        return cached
    parsed = await run_cpu(_parse_bins, data.get("auctions") or [])
    await _parsed_pages.set(key, parsed)
    return parsed


async def fetch_page_data(page: int, force: bool = False, *, index: bool = True) -> dict[str, Any]:
    """获取单页 AH 数据：{auctions, totalPages, totalAuctions, lastUpdated}。

    index=True 时对网络新拉取的页面做增量索引（只下调价格，不会抬高）；全量刷新请传 index=False 并统一汇总，
    此时超出日常搜索范围的页面不写缓存（避免一次扫描把几十 MB 写进 SQLite 与内存）。
    """
    cache_key = f"skyblock:ah:page:{page}"
    if not force:
        mem = await _mem_pages.get(cache_key)
        if mem is not None:
            return mem
        try:
            raw = await pc.get_raw(cache_key)
        except Exception:  # noqa: BLE001
            raw = None
        if raw is not None:
            try:
                data = await run_cpu(json.loads, raw)
                await _mem_pages.set(cache_key, data)
                return data
            except ValueError:
                pass

    async with _lock(cache_key):
        if not force:
            mem = await _mem_pages.get(cache_key)
            if mem is not None:
                return mem
        _, raw_data = await fetch_public("/v2/skyblock/auctions", {"page": page})
        data = _slim_page(raw_data, page)
        if index or page < settings.ah_max_pages_per_query:
            try:
                await pc.set_raw(
                    cache_key, await run_cpu(pc.dump_json, data), settings.ah_page_cache_ttl
                )
            except Exception as e:  # noqa: BLE001
                logger.warning("ah_page_cache_failed", error=repr(e))
            await _mem_pages.set(cache_key, data)
        if page == 0:
            try:
                await pc.set_json(
                    _META_KEY,
                    {
                        "total_pages": data["totalPages"],
                        "total_auctions": data["totalAuctions"],
                        "last_updated": data["lastUpdated"],
                        "fetched_at": utcnow().isoformat(),
                    },
                )
            except Exception:  # noqa: BLE001
                pass
        # 新拉到的一页顺手更新价格索引与历史（不阻塞主流程错误；全量扫描传 index=False 统一汇总）
        if index:
            try:
                await _index_page(data["auctions"], await _page_bins(page, data))
            except Exception as e:  # noqa: BLE001
                logger.warning("ah_index_update_failed", page=page, error=repr(e))
        return data


def _remaining_seconds(end_ms: Any, now: int) -> int | None:
    return max(0, int((int(end_ms) - now) / 1000)) if isinstance(end_ms, (int, float)) else None


def parse_auction(auction: dict[str, Any]) -> dict[str, Any]:
    """解析单条拍卖记录（含 NBT 字段）。"""
    nbt = decode_item_bytes(auction.get("item_bytes")) or {}
    end_ms = auction.get("end")
    remaining = _remaining_seconds(end_ms, _now_ms())
    bin_price = auction.get("starting_bid") if auction.get("bin") else None
    pet_info = nbt.get("pet_info")
    result: dict[str, Any] = {
        "uuid": auction.get("uuid"),
        "item_name": auction.get("item_name"),
        "item_id": nbt.get("item_id"),
        "count": nbt.get("count"),
        "tier": auction.get("tier"),
        "category": auction.get("category"),
        "bin": bool(auction.get("bin")),
        "price": bin_price if bin_price is not None else auction.get("starting_bid"),
        "starting_bid": auction.get("starting_bid"),
        "highest_bid": auction.get("highest_bid_amount"),
        "end_ms": end_ms,
        "remaining_seconds": remaining,
        "auctioneer": auction.get("auctioneer"),
        "modifier": nbt.get("modifier"),
        "stars": nbt.get("upgrade_level"),
        "enchantments": nbt.get("enchantments") or {},
        "hot_potato_count": nbt.get("hot_potato_count"),
        "rarity_upgrades": nbt.get("rarity_upgrades"),
        "soulbound": bool(nbt.get("soulbound")),
        "pet_info": pet_info,
        "extra": nbt.get("extra"),
    }
    if pet_info and pet_info.get("type"):
        tier = str(pet_info.get("tier") or "common").lower()
        lvl_info = lv.pet_level(str(pet_info["type"]), tier, pet_info.get("exp"))
        result["pet_level"] = lvl_info["level"]
        result["pet_key"] = f"PET:{str(pet_info['type']).upper()}:{tier.upper()}:{lvl_info['level']}"
    return result


def aggregate_lowest_bin(parsed_items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """从解析后的 BIN 拍卖中聚合同一物品的最低一口价。"""
    agg: dict[str, dict[str, Any]] = {}
    for it in parsed_items:
        if not it.get("bin"):
            continue
        price = it.get("price")
        if price is None or price <= 0:
            continue
        try:
            price_f = float(price)
        except (TypeError, ValueError):
            continue
        keys: list[str] = []
        if it.get("item_id"):
            keys.append(str(it["item_id"]).upper())
        if it.get("pet_key") and it.get("price"):
            keys.append(it["pet_key"])
        for key in keys:
            cur = agg.get(key)
            if cur is None:
                agg[key] = {
                    "lowest_bin": price_f,
                    "item_name": it.get("item_name") or "",
                    "sample_count": 1,
                }
            else:
                cur["sample_count"] += 1
                if price_f < cur["lowest_bin"]:
                    cur["lowest_bin"] = price_f
                    cur["item_name"] = it.get("item_name") or cur["item_name"]
    return agg


def _aggregate_page(auctions: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return aggregate_lowest_bin(_parse_bins(auctions))


async def _index_page(
    auctions: list[dict[str, Any]], parsed: list[dict[str, Any]] | None = None
) -> None:
    """按需搜索拉到的单页：仅把低于现有索引的价格写入（绝不用单页较高价覆盖全局较低价）。"""
    if parsed is None:
        parsed = await run_cpu(_parse_bins, auctions)
    agg = aggregate_lowest_bin(parsed)
    if not agg:
        return
    now = utcnow()
    keys = list(agg.keys())
    async with db.async_session_factory() as session:
        rows = (
            await session.execute(select(AhPriceIndex).where(AhPriceIndex.item_id.in_(keys)))
        ).scalars().all()
        existing = {r.item_id: r for r in rows}
        last_hist: dict[str, Any] = {}
        if existing:
            hist_rows = (
                await session.execute(
                    select(AhPriceHistory.item_id, func.max(AhPriceHistory.recorded_at))
                    .where(AhPriceHistory.item_id.in_(list(existing.keys())))
                    .group_by(AhPriceHistory.item_id)
                )
            ).all()
            last_hist = {iid: ts for iid, ts in hist_rows}
        new_count = 0
        lowered: list[tuple[str, str, float, int]] = []
        for key, val in agg.items():
            price = float(val["lowest_bin"])
            name = (val["item_name"] or "")[:160]
            row = existing.get(key)
            if row is None:
                session.add(
                    AhPriceIndex(
                        item_id=key,
                        item_name=name,
                        lowest_bin=price,
                        sample_count=int(val["sample_count"]),
                        updated_at=now,
                    )
                )
                new_count += 1
                lowered.append((key, name, price, int(val["sample_count"])))
            elif price < float(row.lowest_bin or 0):
                old = float(row.lowest_bin or 0)
                row.lowest_bin = price
                row.item_name = name
                row.updated_at = now
                row.sample_count = max(int(row.sample_count or 0), int(val["sample_count"]))
                if old <= 0 or abs(price - old) / old > 0.01:
                    lowered.append((key, name, price, int(val["sample_count"])))
        for key, name, price, cnt in lowered:
            prev = last_hist.get(key)
            if prev is None or (now - prev).total_seconds() >= settings.ah_history_min_gap:
                session.add(
                    AhPriceHistory(
                        item_id=key,
                        item_name=name,
                        lowest_bin=price,
                        sample_count=cnt,
                        recorded_at=now,
                    )
                )
        await session.commit()
    if new_count or lowered:
        await _index_mem.clear()
        try:
            await pc.set_json(
                _INDEX_META_KEY, {"updated_at": now.isoformat(), "items_indexed": len(agg)}
            )
        except Exception:  # noqa: BLE001
            pass
        logger.info("ah_index_patched", page_items=len(agg), new_items=new_count, lowered=len(lowered))


_INDEX_FRESH = timedelta(days=1)


async def _apply_scan_index(
    agg: dict[str, dict[str, Any]], scan_start: Any, *, full_scan: bool, whole_item: bool = False
) -> dict[str, int]:
    """应用一次完整/部分扫描的全局聚合结果（全局最低 BIN），返回统计。

    full_scan=True 时删除本次扫描未再出现的旧索引（这些物品当前没有在售 BIN）。
    whole_item=True 表示已经看过这些物品的全部拍卖，价格可以升高。
    """
    now = utcnow()
    keys = list(agg.keys())
    stats = {"indexed": 0, "changed": 0, "removed": 0}
    history_rows: list[tuple[str, str, float, int]] = []
    async with db.async_session_factory() as session:
        existing_rows = (
            await session.execute(select(AhPriceIndex).where(AhPriceIndex.item_id.in_(keys)))
        ).scalars().all()
        existing = {r.item_id: r for r in existing_rows}
        if keys:
            hist_rows = (
                await session.execute(
                    select(AhPriceHistory.item_id, func.max(AhPriceHistory.recorded_at))
                    .where(AhPriceHistory.item_id.in_(keys))
                    .group_by(AhPriceHistory.item_id)
                )
            ).all()
            last_hist = {iid: ts for iid, ts in hist_rows}
        else:
            last_hist = {}
        for key, val in agg.items():
            price = float(val["lowest_bin"])
            name = (val["item_name"] or "")[:160]
            sample_count = int(val["sample_count"])
            row = existing.get(key)
            if row is None:
                session.add(
                    AhPriceIndex(
                        item_id=key,
                        item_name=name,
                        lowest_bin=price,
                        sample_count=sample_count,
                        updated_at=now,
                    )
                )
                history_rows.append((key, name, price, sample_count))
            else:
                old = float(row.lowest_bin or 0)
                if not full_scan and not whole_item and 0 < old <= price and row.updated_at > now - _INDEX_FRESH:
                    continue  # 只扫描了前几页，更便宜的可能在后面
                changed = old <= 0 or abs(price - old) / old > 0.01
                row.lowest_bin = price  # 完整扫描以本次全局最低为准（可升可降）
                row.item_name = name
                row.sample_count = sample_count
                row.updated_at = now
                if changed:
                    history_rows.append((key, name, price, sample_count))
            stats["indexed"] += 1
        for key, name, price, cnt in history_rows:
            prev = last_hist.get(key)
            if prev is None or (now - prev).total_seconds() >= settings.ah_history_min_gap:
                session.add(
                    AhPriceHistory(
                        item_id=key,
                        item_name=name,
                        lowest_bin=price,
                        sample_count=cnt,
                        recorded_at=now,
                    )
                )
        await session.flush()  # 先落盘本次更新（否则 autoflush=False 下 DELETE 会误删待更新行）
        if full_scan:
            # 本次完整扫描未覆盖到的旧行 → 当前没有在售 BIN，移除避免长期陈旧
            from sqlalchemy import delete

            res = await session.execute(
                delete(AhPriceIndex).where(AhPriceIndex.updated_at < scan_start)
            )
            stats["removed"] = int(res.rowcount or 0)
        await session.commit()
        stats["changed"] = len(history_rows)
    await _index_mem.clear()
    try:
        await pc.set_json(
            _INDEX_META_KEY,
            {"updated_at": now.isoformat(), "items_indexed": stats["indexed"]},
        )
    except Exception:  # noqa: BLE001
        pass
    return stats


def match_auction(
    item: dict[str, Any],
    query: str,
    *,
    min_price: float | None = None,
    max_price: float | None = None,
    stars: int | None = None,
    reforge: str | None = None,
    enchant: str | None = None,
    bin_only: bool = True,
) -> bool:
    """判断一条已解析拍卖是否匹配搜索条件（纯函数，便于测试）。"""
    if bin_only and not item.get("bin"):
        return False
    q = (query or "").strip().lower()
    q_id = (query or "").strip().upper().replace(" ", "_").replace("-", "_")
    name = (item.get("item_name") or "").lower()
    iid = (item.get("item_id") or "").upper()
    if q and not (q in name or (iid and (q_id in iid))):
        return False
    price = item.get("price")
    if price is None:
        return False
    try:
        price_f = float(price)
    except (TypeError, ValueError):
        return False
    if min_price is not None and price_f < float(min_price):
        return False
    if max_price is not None and price_f > float(max_price):
        return False
    if stars is not None and int(item.get("stars") or 0) != int(stars):
        return False
    if reforge and str(item.get("modifier") or "").lower() != reforge.lower():
        return False
    if enchant:
        en = str(enchant).lower()
        enchants = {str(k).lower(): v for k, v in (item.get("enchantments") or {}).items()}
        if ":" in en:
            name_part, _, lvl_part = en.partition(":")
            if name_part not in enchants:
                return False
            if lvl_part.isdigit() and int(enchants[name_part]) < int(lvl_part):
                return False
        elif en not in enchants:
            return False
    return True


async def _coflnet_search(
    query: str, filters: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    """通过 SkyCofl 查询全服最低 BIN；无法确定物品或服务不可用时返回 None（改走官方扫描）。"""
    try:
        tag = await coflnet.resolve_tag(query)
        if tag is None:
            return None
        for same in await coflnet.same_name_tags(tag):
            if items := await coflnet.active_bins(same, **filters):
                break
    except APIError as e:
        logger.info("coflnet_fallback", query=query, error=e.message)
        return None
    # 远端已筛选，这里再校验一次，避免筛选名不被识别时混入不符合的结果
    items = [it for it in items if match_auction(it, "", **filters)]
    await _learn_lowest(items, filters)
    return items, dict(_COFL_META)


_COFL_META = {"source": "coflnet", "scope_text": "全服在售，数据来自 SkyCofl", "pages_scanned": 0, "total_pages": 0, "total_auctions": None, "last_updated": None, "partial": False}


async def _learn_lowest(items: list[dict[str, Any]], filters: dict[str, Any]) -> None:
    """无筛选时拿到的就是真实最低价：直接校正本地索引（可升可降），供 Networth 兜底使用。"""
    if not items or str(items[0]["item_id"]).startswith("PET_") or any(v is not None for v in filters.values()):
        return
    lowest = items[0]
    try:
        await _apply_scan_index({lowest["item_id"]: {"lowest_bin": lowest["price"], "item_name": lowest["item_name"], "sample_count": len(items)}}, utcnow(), full_scan=False, whole_item=True)
    except Exception as e:  # noqa: BLE001
        logger.warning("ah_index_update_failed", tag=lowest["item_id"], error=repr(e))


async def list_bins(query: str, *, limit: int = 200, **filters: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """/ahs 用：全服在售的一口价，从便宜到贵，最多 limit 个；SkyCofl 用不了时改为扫描官方的前几页。"""
    if settings.coflnet_enabled:
        try:
            tag = await coflnet.resolve_tag(query)
            if tag is not None:
                items, total = await coflnet.listings(await coflnet.same_name_tags(tag), limit=limit, **filters)
                await _learn_lowest(items, filters)
                return items, {**_COFL_META, "total_auctions": total}
        except APIError as e:
            logger.info("coflnet_fallback", query=query, error=e.message)
    return await search_item(query, limit=limit, **filters)


async def search_item(
    query: str,
    max_pages: int | None = None,
    *,
    scan_pages: int | None = None,
    bin_only: bool = True,
    min_price: float | None = None,
    max_price: float | None = None,
    stars: int | None = None,
    reforge: str | None = None,
    enchant: str | None = None,
    limit: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """搜索 AH 物品，返回 (结果列表, 元信息)。

    默认用 SkyCofl 按物品直接查全服最低 BIN（几十 KB）；查不到物品或服务不可用时改为扫描官方
    AH 前 scan_pages 页（每页约 1.3MB）。显式指定 max_pages 时只走官方扫描。
    """
    if max_pages is None and bin_only and settings.coflnet_enabled:
        found = await _coflnet_search(
            query,
            {
                "min_price": min_price,
                "max_price": max_price,
                "stars": stars,
                "reforge": reforge,
                "enchant": enchant,
            },
        )
        if found is not None:
            return found[0][:limit], found[1]
    pages_limit = max(1, int(max_pages or scan_pages or settings.ah_max_pages_per_query))
    first = await fetch_page_data(0)
    total_pages = int(first.get("totalPages") or 1)
    pages = min(pages_limit, total_pages)
    results: list[dict[str, Any]] = []
    for page in range(pages):
        data = first if page == 0 else await fetch_page_data(page)
        if bin_only:
            candidates = await _page_bins(page, data)
        else:
            candidates = await run_cpu(
                lambda rows: [parse_auction(a) for a in rows], data.get("auctions") or []
            )
        now = _now_ms()
        for parsed in candidates:
            if match_auction(
                parsed,
                query,
                min_price=min_price,
                max_price=max_price,
                stars=stars,
                reforge=reforge,
                enchant=enchant,
                bin_only=bin_only,
            ):
                # 解析结果会被缓存复用：复制一份并按当前时间重算剩余时间
                results.append(
                    {**parsed, "remaining_seconds": _remaining_seconds(parsed.get("end_ms"), now)}
                )
    results.sort(key=lambda x: float(x.get("price") or float("inf")))
    if limit is not None:
        results = results[:limit]
    meta = {
        "source": "hypixel",
        "scope_text": f"只查了 {pages}/{total_pages} 页，可能不是最低价" if pages < total_pages else "已查全部页",
        "pages_scanned": pages,
        "total_pages": total_pages,
        "total_auctions": first.get("totalAuctions"),
        "last_updated": first.get("lastUpdated"),
        "partial": pages < total_pages,
    }
    return results, meta


async def get_auctions_ended(force: bool = False) -> dict[str, Any]:
    """最近结束的拍卖（响应约 130KB，缓存 2 分钟）。"""
    if not force:
        mem = await _ended_mem.get("ended")
        if mem is not None:
            return mem

    async def fetch() -> tuple[bytes, dict[str, Any]]:
        _, raw_data = await fetch_public("/v2/skyblock/auctions_ended")
        result = {
            "lastUpdated": raw_data.get("lastUpdated"),
            "auctions": raw_data.get("auctions") or [],
        }
        return pc.dump_json(result), result

    data = await pc.get_or_fetch("skyblock:ah:ended", 120, fetch, force=force)
    await _ended_mem.set("ended", data)
    return data


async def search_ended(
    query: str, limit: int = 5, force: bool = False
) -> tuple[list[dict[str, Any]], Any]:
    """在最近结束的拍卖中按物品名/ID 匹配（作为 BIN 扫描未命中时的廉价参考，约 130KB）。"""
    data = await get_auctions_ended(force=force)
    q = (query or "").strip()
    ql = q.lower()
    qid = q.upper().replace(" ", "_").replace("-", "_")
    try:
        items_map = await item_db.get_items_map(sync_if_empty=False)
    except Exception:  # noqa: BLE001
        items_map = {}
    out: list[dict[str, Any]] = []
    for a in data.get("auctions") or []:
        nbt = decode_item_bytes(a.get("item_bytes")) or {}
        iid = str(nbt.get("item_id") or "").upper()
        if not iid:
            continue
        name = (items_map.get(iid) or {}).get("name") or iid.replace("_", " ").title()
        pet = nbt.get("pet_info") or {}
        if pet.get("type"):
            tier = str(pet.get("tier") or "common").lower()
            lvl_info = lv.pet_level(str(pet["type"]), tier, pet.get("exp"))
            name = f"[Lv{lvl_info['level']}] {str(pet['type']).replace('_', ' ').title()} ({tier.upper()})"
        if ql and not (ql in name.lower() or (qid and qid in iid)):
            continue
        out.append(
            {
                "item_name": name,
                "item_id": iid,
                "price": to_float(a.get("price")),
                "bin": bool(a.get("bin")),
                "timestamp": a.get("timestamp"),
                "modifier": nbt.get("modifier"),
                "stars": nbt.get("upgrade_level"),
            }
        )
    out.sort(key=lambda x: -(x.get("timestamp") or 0))
    return out[:limit], data.get("lastUpdated")


async def ingest_auctions_ended(force: bool = True) -> int:
    """拉取最近结束拍卖（约 130KB），把 BIN 成交价写入 ah_recent_prices。

    仅记录 bin=True 的成交；同一物品保留最近一次成交价。
    """
    data = await get_auctions_ended(force=force)
    try:
        items_map = await item_db.get_items_map(sync_if_empty=False)
    except Exception:  # noqa: BLE001
        items_map = {}
    now = utcnow()
    latest: dict[str, dict[str, Any]] = {}
    for a in data.get("auctions") or []:
        if not a.get("bin"):
            continue
        price = to_float(a.get("price"))
        if price is None or price <= 0:
            continue
        nbt = decode_item_bytes(a.get("item_bytes")) or {}
        iid = str(nbt.get("item_id") or "").upper()
        if not iid:
            continue
        sold_at = from_ms(a.get("timestamp")) or now
        name = (items_map.get(iid) or {}).get("name") or iid.replace("_", " ").title()
        candidates = [(iid, name)]
        pet = nbt.get("pet_info") or {}
        if pet.get("type"):
            tier = str(pet.get("tier") or "common").lower()
            lvl_info = lv.pet_level(str(pet["type"]), tier, pet.get("exp"))
            pet_name = (
                f"[Lv{lvl_info['level']}] {str(pet['type']).replace('_', ' ').title()} "
                f"({tier.upper()})"
            )
            candidates.append(
                (
                    f"PET:{str(pet['type']).upper()}:{tier.upper()}:{lvl_info['level']}",
                    pet_name,
                )
            )
        for key, disp in candidates:
            cur = latest.get(key)
            if cur is None or sold_at >= cur["sold_at"]:
                latest[key] = {
                    "key": key,
                    "item_name": disp[:160],
                    "price": float(price),
                    "is_bin": True,
                    "sold_at": sold_at,
                    "updated_at": now,
                }
    if not latest:
        return 0
    rows = list(latest.values())
    async with db.async_session_factory() as session:
        for i in range(0, len(rows), 300):
            chunk = rows[i : i + 300]
            stmt = sqlite_insert(AhRecentPrice).values(chunk)
            stmt = stmt.on_conflict_do_update(
                index_elements=[AhRecentPrice.key],
                set_={
                    "item_name": stmt.excluded.item_name,
                    "price": stmt.excluded.price,
                    "is_bin": stmt.excluded.is_bin,
                    "sold_at": stmt.excluded.sold_at,
                    "updated_at": stmt.excluded.updated_at,
                },
                where=AhRecentPrice.sold_at < stmt.excluded.sold_at,
            )
            await session.execute(stmt)
        await session.commit()
    await _recent_mem.clear()
    logger.info("ah_recent_prices_ingested", updated=len(rows))
    return len(rows)


async def get_recent_prices() -> dict[str, dict[str, Any]]:
    """读取 AH 近期成交价（本地表，无网络流量）。"""
    mem = await _recent_mem.get("all")
    if mem is not None:
        return mem
    out: dict[str, dict[str, Any]] = {}
    try:
        async with db.async_session_factory() as session:
            rows = (await session.execute(select(AhRecentPrice))).scalars().all()
            out = {
                r.key: {
                    "price": r.price,
                    "item_name": r.item_name,
                    "sold_at": r.sold_at,
                    "is_bin": r.is_bin,
                }
                for r in rows
            }
    except Exception as e:  # noqa: BLE001
        logger.warning("ah_recent_prices_load_failed", error=repr(e))
    await _recent_mem.set("all", out)
    return out


async def get_price_index() -> dict[str, dict[str, Any]]:
    """读取本地 AH 价格索引（纯本地，不产生流量）。"""
    mem = await _index_mem.get("idx")
    if mem is not None:
        return mem
    out: dict[str, dict[str, Any]] = {}
    try:
        async with db.async_session_factory() as session:
            rows = (await session.execute(select(AhPriceIndex))).scalars().all()
            out = {
                r.item_id: {
                    "lowest_bin": r.lowest_bin,
                    "item_name": r.item_name,
                    "sample_count": int(r.sample_count or 1),
                    "updated_at": r.updated_at,
                }
                for r in rows
            }
    except Exception as e:  # noqa: BLE001
        logger.warning("ah_index_load_failed", error=repr(e))
    await _index_mem.set("idx", out)
    return out


async def get_index_stats() -> dict[str, Any]:
    try:
        idx = await get_price_index()
        latest = max((r["updated_at"] for r in idx.values()), default=None)
        return {"items": len(idx), "latest_update": latest}
    except Exception as e:  # noqa: BLE001
        logger.warning("ah_index_stats_failed", error=repr(e))
        return {"items": 0, "latest_update": None}


async def update_price_index(pages: int = 3, start_page: int = 0, force: bool = True) -> dict[str, Any]:
    """显式刷新 AH 最低 BIN 索引（每页约 1.3MB）。

    先扫描所有页并在内存中取全局最低 BIN，再一次性写库；
    覆盖全部页面时（默认）会移除本次未出现的陈旧索引，避免陈旧低价长期残留。
    """
    first = await fetch_page_data(0, force=force, index=False)
    total_pages = int(first.get("totalPages") or 1)
    start = max(0, int(start_page))
    count = max(1, int(pages))
    end = min(total_pages, start + count)
    if end <= start:
        return {"pages_scanned": 0, "total_pages": total_pages, "index_items": len(await get_price_index())}
    scan_start = utcnow()
    agg: dict[str, dict[str, Any]] = {}
    scanned = 0
    for page in range(start, end):
        data = first if page == 0 else await fetch_page_data(page, force=force, index=False)
        page_agg = await run_cpu(_aggregate_page, data.get("auctions") or [])
        for key, val in page_agg.items():
            cur = agg.get(key)
            if cur is None:
                agg[key] = dict(val)
            else:
                if val["lowest_bin"] < cur["lowest_bin"]:
                    cur["lowest_bin"] = val["lowest_bin"]
                    cur["item_name"] = val["item_name"]
                cur["sample_count"] = int(cur.get("sample_count") or 0) + int(
                    val.get("sample_count") or 0
                )
        scanned += 1
        if scanned % 5 == 0:
            logger.info("ah_scan_progress", page=page, scanned=scanned, total=end - start, keys=len(agg))
    full_scan = start == 0 and end >= total_pages
    stats = await _apply_scan_index(agg, scan_start, full_scan=full_scan)
    idx = await get_price_index()
    logger.info(
        "ah_index_rebuilt", scanned=scanned, full_scan=full_scan, **stats, keys=len(agg)
    )
    return {
        "pages_scanned": scanned,
        "total_pages": total_pages,
        "full_scan": full_scan,
        "index_items": len(idx),
        "scan_keys": len(agg),
        "changed": stats["changed"],
        "removed": stats["removed"],
    }


async def price_history(item_id: str, limit: int = 60) -> list[dict[str, Any]]:
    """物品 AH 价格历史。"""
    try:
        async with db.async_session_factory() as session:
            rows = (
                await session.execute(
                    select(AhPriceHistory)
                    .where(AhPriceHistory.item_id == item_id.upper())
                    .order_by(AhPriceHistory.recorded_at.desc())
                    .limit(limit)
                )
            ).scalars().all()
            return [
                {
                    "lowest_bin": r.lowest_bin,
                    "item_name": r.item_name,
                    "sample_count": r.sample_count,
                    "recorded_at": r.recorded_at,
                }
                for r in reversed(rows)
            ]
    except Exception as e:  # noqa: BLE001
        logger.warning("ah_history_query_failed", error=repr(e))
        return []


async def _coflnet_trend(query: str, hours: float) -> dict[str, Any] | None:
    if not settings.coflnet_enabled:
        return None
    try:
        tag = await coflnet.resolve_tag(query)
        span = next((k for limit, k in ((24, "day"), (168, "week"), (744, "month")) if hours <= limit), "full")
        since, days = utcnow() - timedelta(hours=hours), []
        for t in await coflnet.same_name_tags(tag) if tag else ():
            rows = [d for d in await coflnet.sold_history(t, span) if d["at"] >= since]
            if sum(d["volume"] for d in rows) > sum(d["volume"] for d in days):
                tag, days = t, rows
    except APIError as e:
        logger.info("coflnet_fallback", query=query, error=e.message)
        return None
    if not days:
        return None
    total, step = sum(d["volume"] for d in days), 1
    if 24 < hours <= 168:  # 成交太少时最低价会乱跳，所以几小时合成一个点，平均每个点至少 10 笔
        step = next((h for h in (1, 2, 3) if total / hours * h >= 10), 6)
    rows = _merge(days, step) if step > 1 else days
    kept, unit = _drop_outliers(rows), "天" if hours > 168 else "小时" if step == 1 else f" {step} 小时"
    dropped = len(rows) - len(kept)
    note = f"已去掉 {dropped} {'天' if hours > 168 else '个'}异常低价，" if dropped else ""
    try:
        bins = await coflnet.active_bins(tag)
    except APIError:
        bins = []
    lows, table = {id(d) for d in _drop_outliers(days)}, []
    for day, ds in by_day(days, hours):
        count = sum(d["volume"] for d in ds)
        table.append({"day": day, "min": min((d["min"] for d in ds if id(d) in lows), default=None), "avg": sum(d["avg"] * d["volume"] for d in ds) / count, "volume": count})
    return {
        **_trend_stats(kept),
        "item_id": tag,
        "samples": total,
        "lowest_bin": bins[0]["price"] if bins else None,
        "days": table,
        "volumes": [(d["at"], d["volume"]) for d in rows],
        "price_label": f"最近{'一天' if hours > 168 else '一小时' if step == 1 else unit}的最低成交价",
        "scope_text": f"每{unit}的最低成交价，{note}数据来自 SkyCofl",
    }


def _merge(rows: list[dict[str, Any]], hours: int) -> list[dict[str, Any]]:
    """从最后一笔往回数，每几小时一组，这样最后一组也是完整的。"""
    out: dict[int, dict[str, Any]] = {}
    for r in rows:
        old = out.setdefault((rows[-1]["at"] - r["at"]) // timedelta(hours=hours), {**r, "volume": 0})
        old |= {"at": r["at"], "min": min(old["min"], r["min"]), "volume": old["volume"] + r["volume"]}
    return list(out.values())


def _drop_outliers(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """去掉异常低价：不到前后各 3 个点中位数的一半，通常是有人半卖半送了一件。

    只和邻近的比，真的大跌会连续出现，不会被去掉。
    """
    return [r for i, r in enumerate(rows) if r["min"] >= median(x["min"] for x in rows[max(0, i - 3) : i + 4]) / 2]


async def price_trend(item_id: str, hours: float = 720) -> dict[str, Any]:
    """价格走势与异常检测：优先 SkyCofl 的成交记录，失败时用本地扫描记录。"""
    remote = await _coflnet_trend(item_id, hours)
    if remote is not None:
        return remote
    item_id = item_id.strip().upper().replace(" ", "_")
    since = utcnow() - timedelta(hours=hours)
    hist = [h for h in await price_history(item_id, limit=200) if h["recorded_at"] >= since]
    if not hist:
        return {"item_id": item_id, "samples": 0, "available": False}
    return {
        **_trend_stats([{"min": float(h["lowest_bin"]), "at": h["recorded_at"]} for h in hist]),
        "item_id": item_id,
        "samples": len(hist),
        "price_label": "最近一次记录的最低价",
        "scope_text": "机器人自己记录的价格",
    }


def _trend_stats(points: list[dict[str, Any]]) -> dict[str, Any]:
    prices = [p["min"] for p in points]
    day_ago = next((p["min"] for p in reversed(points) if points[-1]["at"] - p["at"] >= timedelta(hours=24)), None)
    latest = prices[-1]
    earliest = prices[0]
    avg = sum(prices) / len(prices)
    change_pct = ((latest - earliest) / earliest * 100.0) if earliest else None
    anomaly = None
    if len(prices) >= 3:
        if latest < avg * 0.5:
            anomaly = "low"
        elif latest > avg * 2:
            anomaly = "high"
    return {
        "available": True,
        "points": prices,
        "times": [p["at"] for p in points],
        "latest": latest,
        "earliest": earliest,
        "min": min(prices),
        "max": max(prices),
        "avg": avg,
        "change_pct": change_pct,
        "change_day_pct": (latest / day_ago - 1) * 100 if day_ago else None,
        "anomaly": anomaly,
        "first_at": points[0]["at"],
        "last_at": points[-1]["at"],
    }

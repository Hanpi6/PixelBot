"""Bazaar（集市）服务。

数据来源：Hypixel /v2/skyblock/bazaar（全量响应压缩后约 500KB）。
方向约定（与 Hypixel 返回字段一致，务必不要混淆）：
- buy_summary  升序 = 卖单挂单（ask），你「立即买入」按此价格成交 → buy_price
- sell_summary 降序 = 买单挂单（bid），你「立即卖出」按此价格成交 → sell_price
- quick_status.buyPrice / sellPrice 是加权均价，作为盘口缺失时的兜底

缓存：SQLite 持久缓存 TTL=BAZAAR_CACHE_TTL，并叠加进程内缓存与单飞锁。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import case, func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import app.database as db
from app.core import persistent_cache as pc
from app.core.cache import AsyncTTLCache
from app.core.config.settings import settings
from app.core.cpu import run_cpu
from app.core.numbers import to_float
from app.core.timeutil import utcnow
from app.database.models_business import BazaarPriceHistory
from app.services import item_aliases
from app.services.bazaar import lookup
from app.services.hypixel.public import fetch_public
from app.services.skyblock import items as item_db

logger = structlog.get_logger("bazaar")

_CACHE_KEY = "skyblock:bazaar"
_mem_cache: AsyncTTLCache[dict[str, Any]] = AsyncTTLCache(
    maxsize=2, default_ttl=float(settings.bazaar_cache_ttl)
)


async def get_bazaar_all(force: bool = False) -> dict[str, Any]:
    """获取全量 Bazaar 数据（带缓存），返回 {last_updated, products}。"""
    if not force:
        mem = await _mem_cache.get("all")
        if mem is not None:
            return mem

    async def fetch() -> tuple[bytes, dict[str, Any]]:
        _, raw_data = await fetch_public("/v2/skyblock/bazaar")
        result = {
            "last_updated": raw_data.get("lastUpdated"),
            "products": raw_data.get("products") or {},
        }
        return await run_cpu(pc.dump_json, result), result

    data = await pc.get_or_fetch(_CACHE_KEY, settings.bazaar_cache_ttl, fetch, force=force)
    await _mem_cache.set("all", data)
    return data


def _levels(summary: list[dict[str, Any]] | None) -> list[tuple[float, int]]:
    """提取 (价格, 数量) 列表，过滤非法项。"""
    out: list[tuple[float, int]] = []
    for entry in summary or []:
        price = entry.get("pricePerUnit")
        amount = entry.get("amount")
        if price is None or amount is None:
            continue
        try:
            p = float(price)
            a = int(amount)
        except (TypeError, ValueError):
            continue
        if p > 0 and a > 0:
            out.append((p, a))
    return out


def _ask_levels(product: dict[str, Any]) -> list[tuple[float, int]]:
    """卖单（ask）按价格升序。"""
    return sorted(_levels(product.get("buy_summary")), key=lambda x: x[0])


def _bid_levels(product: dict[str, Any]) -> list[tuple[float, int]]:
    """买单（bid）按价格降序。"""
    return sorted(_levels(product.get("sell_summary")), key=lambda x: -x[0])


def simulate_buy(levels: list[tuple[float, int]], qty: float) -> dict[str, Any]:
    """模拟吃单买入 qty 件（levels 为卖单升序），返回成交均价、总成本、实际成交量。"""
    remaining = float(qty)
    filled = 0.0
    cost = 0.0
    for price, amount in sorted(levels, key=lambda x: x[0]):
        take = min(float(amount), remaining)
        if take <= 0:
            continue
        cost += take * price
        filled += take
        remaining -= take
        if remaining <= 0:
            break
    return {
        "qty": float(qty),
        "filled": filled,
        "avg_price": (cost / filled) if filled > 0 else None,
        "total": cost,
        "unfilled": max(0.0, remaining),
    }


def simulate_sell(levels: list[tuple[float, int]], qty: float) -> dict[str, Any]:
    """模拟吃单卖出 qty 件（levels 为买单降序），返回成交均价、总收入。"""
    remaining = float(qty)
    filled = 0.0
    gross = 0.0
    for price, amount in sorted(levels, key=lambda x: -x[0]):
        take = min(float(amount), remaining)
        if take <= 0:
            continue
        gross += take * price
        filled += take
        remaining -= take
        if remaining <= 0:
            break
    return {
        "qty": float(qty),
        "filled": filled,
        "avg_price": (gross / filled) if filled > 0 else None,
        "gross": gross,
        "unfilled": max(0.0, remaining),
    }


def analyze_product(product: dict[str, Any], fee_rate: float | None = None) -> dict[str, Any]:
    """分析单个商品：盘口、价差、手续费、按当前单量可成交的即时盈亏。"""
    fee = settings.bazaar_fee_rate if fee_rate is None else fee_rate
    asks = _ask_levels(product)
    bids = _bid_levels(product)
    quick = product.get("quick_status") or {}

    # 这一边没有挂单时，官方的价格是 0，不是真的价格
    buy_price = asks[0][0] if asks else to_float(quick.get("buyPrice")) or None
    sell_price = bids[0][0] if bids else to_float(quick.get("sellPrice")) or None

    result: dict[str, Any] = {
        "product_id": product.get("product_id") or quick.get("productId"),
        "buy_price": buy_price,  # 立即买入（最低卖单价）
        "sell_price": sell_price,  # 立即卖出（最高买单价）
        "quick_buy_price": to_float(quick.get("buyPrice")),
        "quick_sell_price": to_float(quick.get("sellPrice")),
        "buy_volume": to_float(quick.get("buyVolume")),
        "sell_volume": to_float(quick.get("sellVolume")),
        "buy_moving_week": to_float(quick.get("buyMovingWeek")),
        "sell_moving_week": to_float(quick.get("sellMovingWeek")),
        "buy_orders": _int(quick.get("buyOrders")),
        "sell_orders": _int(quick.get("sellOrders")),
        "fee_rate": fee,
        "ask_levels": asks[:15],
        "bid_levels": bids[:15],
        "ask_depth": sum(a for _, a in asks[:15]),
        "bid_depth": sum(a for _, a in bids[:15]),
    }

    if buy_price is not None and sell_price is not None:
        spread = buy_price - sell_price
        fee_per_unit = buy_price * fee
        # 挂单套利：在买一价挂买单、在卖一价挂卖单，成交后卖出扣手续费
        flip_profit = buy_price * (1.0 - fee) - sell_price
        insta_cost = buy_price
        insta_revenue_net = sell_price * (1.0 - fee)
        result.update(
            {
                "spread": spread,
                "spread_pct": (spread / sell_price * 100.0) if sell_price else None,
                "fee_per_unit": fee_per_unit,
                "flip_profit_per_unit": flip_profit,
                "flip_profit_margin_pct": (flip_profit / sell_price * 100.0)
                if sell_price
                else None,
                "instant_profit_per_unit": insta_revenue_net - insta_cost,
            }
        )
    else:
        result.update(
            {
                "spread": None,
                "spread_pct": None,
                "fee_per_unit": None,
                "flip_profit_per_unit": None,
                "flip_profit_margin_pct": None,
                "instant_profit_per_unit": None,
            }
        )
    return result


def analyze_flip(
    product: dict[str, Any],
    qty: float = 1000,
    *,
    fee_rate: float | None = None,
    min_weekly_volume: float = 10000,
) -> dict[str, Any]:
    """Bazaar Flip 分析：盘口深度、滑点、成交量、手续费、流动性过滤。"""
    fee = settings.bazaar_fee_rate if fee_rate is None else fee_rate
    base = analyze_product(product, fee)
    asks = _ask_levels(product)
    bids = _bid_levels(product)
    weekly_volume = (base["buy_moving_week"] or 0) + (base["sell_moving_week"] or 0)
    hourly_volume = weekly_volume / 168.0

    # 1) 挂单套利（提供流动性）：按买一/卖一价差估算
    per_unit = base["flip_profit_per_unit"]
    # 2) 即时吃单模拟（考虑滑点）
    buy_sim = simulate_buy(asks, qty)
    sell_sim = simulate_sell(bids, buy_sim["filled"])
    filled = min(buy_sim["filled"], sell_sim["filled"])
    net_revenue = sell_sim["gross"] * (1.0 - fee)
    instant_profit = net_revenue - buy_sim["total"]

    top_bid_qty = bids[0][1] if bids else 0
    top_ask_qty = asks[0][1] if asks else 0
    capacity = min(top_bid_qty, top_ask_qty, max(0.0, hourly_volume))
    depth_ok = top_bid_qty >= 10 and top_ask_qty >= 10
    volume_ok = weekly_volume >= min_weekly_volume
    low_liquidity = not (volume_ok and depth_ok)
    inverted = bool(
        base["buy_price"] is not None
        and base["sell_price"] is not None
        and base["buy_price"] < base["sell_price"]
    )
    suspicious = inverted or low_liquidity

    return {
        **base,
        "weekly_volume": weekly_volume,
        "hourly_volume": round(hourly_volume, 1),
        "top_bid_qty": top_bid_qty,
        "top_ask_qty": top_ask_qty,
        "capacity_per_hour": round(capacity, 1),
        "sim_qty": qty,
        "sim_buy": buy_sim,
        "sim_sell": sell_sim,
        "sim_filled": filled,
        "sim_sell_net": net_revenue,
        "sim_instant_profit": instant_profit,
        "order_book_profit_per_unit": per_unit,
        "low_liquidity": low_liquidity,
        "volume_ok": volume_ok,
        "depth_ok": depth_ok,
        "inverted_book": inverted,
        "suspicious": suspicious,
    }


def flip_score(flip: dict[str, Any]) -> float:
    """流动性过滤后的 Flip 评分（单位：金币/小时量级估算）。"""
    per_unit = flip.get("order_book_profit_per_unit")
    if per_unit is None or per_unit <= 0:
        return 0.0
    if flip.get("suspicious"):
        return 0.0
    cap = min(flip.get("capacity_per_hour") or 0, 5000.0)
    return per_unit * cap


def _int(v: Any) -> int | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _weekly(product: dict[str, Any]) -> float:
    quick = product.get("quick_status") or {}
    return (to_float(quick.get("buyMovingWeek")) or 0) + (to_float(quick.get("sellMovingWeek")) or 0)


async def find_products(name: str, products: dict[str, Any]) -> lookup.Found:
    """按 ID 或显示的名字查找，见 lookup.find。"""
    return lookup.find(name, products, await _items(), lambda pid: _weekly(products[pid]))


async def alias_of(query: str, found: lookup.Found) -> str:
    """别名换成物品名。以后出了和别名同名的新物品时，以新物品为准。found 是直接查 query 的结果。"""
    if found.best and item_aliases.clean(await _display_name(found.best)) == item_aliases.clean(query):
        return query
    return item_aliases.real(query)


async def resolve_product_id(name: str, products: dict[str, Any]) -> str | None:
    """只要一个结果时使用（价格监控）：最像的，都一样像时取成交最多的；靠简写猜出来的不算。"""
    if name in products:
        return name
    found = await find_products(name, products)
    if (real := await alias_of(name, found)) != name:
        found = await find_products(real, products)
    return None if found.guess else found.best or next(iter(found.others), None)


async def query_product(product_id: str) -> dict[str, Any]:
    """单个商品的现价和分析。"""
    data = await get_bazaar_all()
    info, items = analyze_product(data["products"][product_id]), await _items()
    return {
        **info, "product_id": product_id, "item_name": lookup.display_name(product_id, items), "rarity": lookup.rarity(product_id, items),
        "npc_price": to_float((items.get(product_id) or {}).get("npc_sell_price")), "last_updated": data.get("last_updated"),
    }  # fmt: skip


async def _items() -> dict[str, Any]:
    try:
        return await item_db.get_items_map()
    except Exception:  # noqa: BLE001
        return {}


async def _display_name(product_id: str) -> str:
    return lookup.display_name(product_id, await _items())


async def brief(product_ids: list[str]) -> list[dict[str, Any]]:
    """列表里每个商品的基本资料：名字、稀有度、买卖价、一周成交量、7 日均价。"""
    products, items, stats = (await get_bazaar_all())["products"], await _items(), (await window_stats())["products"]
    out = []
    for pid in product_ids:
        info, s = analyze_product(products[pid]), stats.get(pid) or {}
        both = [v for v in (s.get("buy_7d"), s.get("sell_7d")) if v is not None]
        out.append({
            "item_name": lookup.display_name(pid, items), "product_id": pid, "rarity": lookup.rarity(pid, items), "buy_price": info["buy_price"], "sell_price": info["sell_price"],
            "weekly_volume": _weekly(products[pid]), "avg_7d": sum(both) / 2 if len(both) == 2 else None,
        })  # fmt: skip
    return out


async def product_window(product_id: str, hours: float, live: dict[str, Any]) -> dict[str, Any]:
    async def recorded(pid: str, since: datetime) -> list[dict[str, Any]]:
        return await get_product_history(pid, limit=5000, since=since)

    return await lookup.window(product_id, hours, live, recorded)


async def top_volume(limit: int = 10) -> list[dict[str, Any]]:
    """按周成交量排行。"""
    products = (await get_bazaar_all())["products"]
    return await brief(sorted(products, key=lambda pid: -_weekly(products[pid]))[:limit])


async def flip_opportunities(
    limit: int = 10,
    *,
    min_weekly_volume: float = 10000,
    qty: float = 1000,
) -> list[dict[str, Any]]:
    """筛选流动性合格的 Flip 机会（排除低流动性 / 盘口倒挂商品）。"""
    data = await get_bazaar_all()
    products = data["products"]
    out: list[dict[str, Any]] = []
    for pid, p in products.items():
        quick = p.get("quick_status") or {}
        vol = (to_float(quick.get("buyMovingWeek")) or 0) + (to_float(quick.get("sellMovingWeek")) or 0)
        if vol < min_weekly_volume:
            continue
        flip = analyze_flip(p, qty=qty, min_weekly_volume=min_weekly_volume)
        score = flip_score(flip)
        if score <= 0:
            continue
        flip["product_id"] = pid
        flip["score"] = score
        out.append(flip)
    out.sort(key=lambda x: -x["score"])
    result = out[:limit]
    for item in result:
        item["item_name"] = await _display_name(item["product_id"])
    return result


_stats_cache: AsyncTTLCache[dict[str, Any]] = AsyncTTLCache(maxsize=1, default_ttl=600.0)


async def window_stats() -> dict[str, Any]:
    """每个商品最近 1 日、7 日的平均价格，和 24 小时前的一周成交量。

    Hypixel 只提供现价和一周成交量，没有平均价，所以用机器人自己每小时保存的价格来算。
    返回 {"since": 最早一次采样, "products": {商品: {buy_1d, sell_1d, buy_7d, sell_7d, buy_week_ago, sell_week_ago}}}
    """
    hit = await _stats_cache.get("all")
    if hit is not None:
        return hit
    h, now = BazaarPriceHistory, utcnow()
    day, week = now - timedelta(days=1), now - timedelta(days=7)

    def avg(col: Any, since: datetime) -> Any:
        return func.avg(case(((h.sampled_at >= since) & (col > 0), col)))  # 以前没有挂单时记成 0

    out: dict[str, Any] = {"since": None, "products": {}}
    try:
        async with db.async_session_factory() as session:
            rows = (await session.execute(
                select(h.product_id, avg(h.buy_price, day), avg(h.sell_price, day), avg(h.buy_price, week), avg(h.sell_price, week)).where(h.sampled_at >= week).group_by(h.product_id)
            )).all()  # fmt: skip
            out["since"] = (await session.execute(select(func.min(h.sampled_at)).where(h.sampled_at >= week))).scalar()
            at = (await session.execute(select(func.max(h.sampled_at)).where(h.sampled_at <= day, h.sampled_at >= day - timedelta(hours=6)))).scalar()
            before = {r[0]: r[1:] for r in (await session.execute(select(h.product_id, h.buy_moving_week, h.sell_moving_week).where(h.sampled_at == at))).all()} if at else {}
    except Exception as e:  # noqa: BLE001
        logger.warning("bazaar_window_stats_failed", error=repr(e))
        return out
    for pid, b1, s1, b7, s7 in rows:
        old = before.get(pid) or (None, None)
        out["products"][pid] = {"buy_1d": b1, "sell_1d": s1, "buy_7d": b7, "sell_7d": s7, "buy_week_ago": old[0], "sell_week_ago": old[1]}
    await _stats_cache.set("all", out)
    return out


def day_volume(week: float | None, week_ago: float | None) -> float | None:
    """推算最近 24 小时的成交量。官方只有「最近 7 天」的总量，没有单日的。

    一周总量每天的变化 = 今天的量 - 7 天前那天的量；7 天前那天用当时的日均代替。
    没有 24 小时前的记录时，直接用日均。
    """
    if week is None:
        return None
    return max(0.0, week - week_ago + week_ago / 7) if week_ago is not None else week / 7


async def record_bazaar_snapshot(force: bool = False) -> int:
    """保存一次全量 Bazaar 价格快照（受最小间隔与流量预算约束）。"""
    try:
        async with db.async_session_factory() as session:
            last = (await session.execute(select(func.max(BazaarPriceHistory.sampled_at)))).scalar()
            now = utcnow()
            if not force and last is not None:
                gap = (now - last).total_seconds()
                if 0 <= gap < settings.bazaar_history_min_gap:
                    return 0
    except Exception as e:  # noqa: BLE001
        logger.warning("bazaar_history_check_failed", error=repr(e))
        return 0

    data = await get_bazaar_all()
    products = data["products"]
    rows = []
    for pid, p in products.items():
        q = p.get("quick_status") or {}
        rows.append(
            {
                "product_id": pid,
                "buy_price": to_float(q.get("buyPrice")) or None,  # 没有挂单时官方给 0
                "sell_price": to_float(q.get("sellPrice")) or None,
                "buy_volume": to_float(q.get("buyVolume")),
                "sell_volume": to_float(q.get("sellVolume")),
                "buy_orders": _int(q.get("buyOrders")),
                "sell_orders": _int(q.get("sellOrders")),
                "buy_moving_week": to_float(q.get("buyMovingWeek")),
                "sell_moving_week": to_float(q.get("sellMovingWeek")),
                "sampled_at": now,
            }
        )
    if not rows:
        return 0
    async with db.async_session_factory() as session:
        for i in range(0, len(rows), 500):
            await session.execute(
                sqlite_insert(BazaarPriceHistory).values(rows[i : i + 500])
            )
        await session.commit()
    logger.info("bazaar_snapshot_saved", rows=len(rows), last_updated=data.get("last_updated"))
    return len(rows)


async def _reference_snapshot(days: int = 1) -> dict[str, dict[str, Any]]:
    """取约 N 天前最近一次快照，返回 product_id → 价格。"""
    cutoff_dt = utcnow() - timedelta(days=max(0, days))
    try:
        async with db.async_session_factory() as session:
            ref_ts = (
                await session.execute(
                    select(func.max(BazaarPriceHistory.sampled_at)).where(
                        BazaarPriceHistory.sampled_at <= cutoff_dt
                    )
                )
            ).scalar()
            if ref_ts is None:
                ref_ts = (
                    await session.execute(select(func.min(BazaarPriceHistory.sampled_at)))
                ).scalar()
            if ref_ts is None:
                return {}
            rows = (
                await session.execute(
                    select(
                        BazaarPriceHistory.product_id,
                        BazaarPriceHistory.buy_price,
                        BazaarPriceHistory.sell_price,
                        BazaarPriceHistory.buy_volume,
                        BazaarPriceHistory.sell_volume,
                        BazaarPriceHistory.sampled_at,
                    ).where(BazaarPriceHistory.sampled_at == ref_ts)
                )
            ).all()
            return {
                r.product_id: {
                    "buy_price": r.buy_price,
                    "sell_price": r.sell_price,
                    "sampled_at": r.sampled_at,
                }
                for r in rows
            }
    except Exception as e:  # noqa: BLE001
        logger.warning("bazaar_reference_snapshot_failed", error=repr(e))
        return {}


async def top_movers(
    kind: str = "gainers",
    limit: int = 10,
    *,
    min_weekly_volume: float = 10000,
) -> tuple[list[dict[str, Any]], str | None]:
    """涨跌幅排行（对比约 24 小时前的历史快照）。返回 (列表, 参考时间说明)。"""
    ref = await _reference_snapshot(days=1)
    if not ref:
        return [], None
    data = await get_bazaar_all()
    products = data["products"]
    movers: list[dict[str, Any]] = []
    for pid, p in products.items():
        prev = ref.get(pid)
        if not prev or not prev.get("sell_price"):
            continue
        quick = p.get("quick_status") or {}
        vol = (to_float(quick.get("buyMovingWeek")) or 0) + (to_float(quick.get("sellMovingWeek")) or 0)
        if vol < min_weekly_volume:
            continue
        cur = to_float(quick.get("sellPrice"))
        prev_price = prev["sell_price"]
        if not cur or prev_price <= 0:
            continue
        pct = (cur - prev_price) / prev_price * 100.0
        movers.append(
            {
                "product_id": pid,
                "current": cur,
                "previous": prev_price,
                "change_pct": pct,
                "weekly_volume": vol,
                "at": prev["sampled_at"],
            }
        )
    reverse = kind != "losers"
    movers.sort(key=lambda x: x["change_pct"], reverse=reverse)
    result = [m for m in movers if (m["change_pct"] > 0 if reverse else m["change_pct"] < 0)][:limit]
    items = await _items()
    for m in result:
        m["item_name"], m["rarity"] = lookup.display_name(m["product_id"], items), lookup.rarity(m["product_id"], items)
    ref_time = next(iter(ref.values()))["sampled_at"] if ref else None
    return result, ref_time


async def get_product_history(product_id: str, limit: int = 100, since: datetime | None = None) -> list[dict[str, Any]]:
    """查询商品历史采样，从旧到新。"""
    try:
        async with db.async_session_factory() as session:
            rows = (
                await session.execute(
                    select(BazaarPriceHistory)
                    .where(BazaarPriceHistory.product_id == product_id.upper(), *([BazaarPriceHistory.sampled_at >= since] if since else []))
                    .order_by(BazaarPriceHistory.sampled_at.desc())
                    .limit(limit)
                )
            ).scalars().all()
            return [
                {
                    "buy_price": r.buy_price,
                    "sell_price": r.sell_price,
                    "buy_orders": r.buy_orders,
                    "sell_orders": r.sell_orders,
                    "buy_moving_week": r.buy_moving_week,
                    "sell_moving_week": r.sell_moving_week,
                    "sampled_at": r.sampled_at,
                }
                for r in reversed(rows)
            ]
    except Exception as e:  # noqa: BLE001
        logger.warning("bazaar_history_query_failed", error=repr(e))
        return []

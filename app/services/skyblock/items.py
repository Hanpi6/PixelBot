"""SkyBlock 物品数据库（独立于 QQ 指令 / 渲染）。

数据来源：Hypixel 官方资源端点 /v2/resources/skyblock/items（压缩后约 2MB）。
- 首次使用/超过 ITEMS_CACHE_TTL 后同步到 SQLite `items` 表
- 内存中保留精简索引（id/名称/稀有度/分类/NPC 价/可交易标记）用于快速查询
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import app.database as db
from app.core import persistent_cache as pc
from app.core.config.settings import settings
from app.core.numbers import to_float
from app.core.timeutil import utcnow
from app.database.models_business import Item
from app.services import neu
from app.services.hypixel.public import fetch_public
from app.services.skyblock.neu_build import official_accessories

logger = structlog.get_logger("skyblock.items")

_mem: dict[str, dict[str, Any]] | None = None
_sync_lock = asyncio.Lock()

_META_KEY = "items_db:meta"


def invalidate_memory_cache() -> None:
    global _mem
    _mem = None


def _opt_bool(v: Any) -> bool | None:
    if isinstance(v, bool):
        return v
    if v is None or isinstance(v, (dict, list)):
        return None
    if isinstance(v, (int, float)):
        return bool(v)
    s = str(v).strip().lower()
    if s in ("true", "1", "yes"):
        return True
    if s in ("false", "0", "no", ""):
        return False
    return None


def _soulbound_flag(v: Any) -> bool | None:
    """soulbound 字段可能是 bool，也可能是 "COOP"/"SOLO" 等字符串（表示绑定类型）。"""
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        s = v.strip().lower()
        if not s or s in ("false", "0", "no"):
            return False
        return True
    return _opt_bool(v)


async def ensure_items_synced(force: bool = False) -> int:
    """确保物品数据库是最新的（TTL 内不重复下载），返回物品数量。"""
    async with _sync_lock:
        if not force:
            try:
                meta = await pc.get_json(_META_KEY)
            except Exception:  # noqa: BLE001
                meta = None
            if (
                meta
                and int(meta.get("count") or 0) > 0
                and time.time() - float(meta.get("updated_ts") or 0) < settings.items_cache_ttl
            ):
                return int(meta["count"])

        _, data = await fetch_public("/v2/resources/skyblock/items")
        items = data.get("items") or []
        now = utcnow()
        rows: list[dict[str, Any]] = []
        for x in items:
            item_id = x.get("id")
            if not item_id:
                continue
            rows.append(
                {
                    "id": str(item_id),
                    "name": str(x.get("name") or item_id),
                    "tier": x.get("tier"),
                    "category": x.get("category"),
                    "material": x.get("material"),
                    "npc_sell_price": to_float(x.get("npc_sell_price")),
                    "can_auction": _opt_bool(x.get("can_auction")),
                    "can_trade": _opt_bool(x.get("can_trade")),
                    "soulbound": _soulbound_flag(x.get("soulbound")),
                    "stats_json": json.dumps(x.get("stats") or {}, ensure_ascii=False),
                    "recipes_json": json.dumps(x.get("recipes") or [], ensure_ascii=False),
                    "upgrade_costs_json": json.dumps(
                        x.get("upgrade_costs") or [], ensure_ascii=False, separators=(",", ":")
                    ),
                    "gemstone_slots_json": json.dumps(
                        x.get("gemstone_slots") or [], ensure_ascii=False, separators=(",", ":")
                    ),
                    "updated_at": now,
                }
            )

        update_cols = (
            "name",
            "tier",
            "category",
            "material",
            "npc_sell_price",
            "can_auction",
            "can_trade",
            "soulbound",
            "stats_json",
            "recipes_json",
            "upgrade_costs_json",
            "gemstone_slots_json",
            "updated_at",
        )
        async with db.async_session_factory() as session:
            for i in range(0, len(rows), 400):
                chunk = rows[i : i + 400]
                stmt = sqlite_insert(Item).values(chunk)
                stmt = stmt.on_conflict_do_update(
                    index_elements=[Item.id],
                    set_={c: stmt.excluded[c] for c in update_cols},
                )
                await session.execute(stmt)
            await session.commit()

        await pc.set_json(neu.OFFICIAL_KEY, official_accessories(items))
        await pc.set_json(_META_KEY, {"updated_ts": time.time(), "count": len(rows)}, ttl=None)
        invalidate_memory_cache()
        logger.info("items_db_synced", count=len(rows))
        return len(rows)


async def _load_memory(sync_if_empty: bool = True) -> dict[str, dict[str, Any]]:
    global _mem
    if _mem is not None:
        return _mem
    if sync_if_empty:
        try:
            await ensure_items_synced()
        except Exception as e:  # noqa: BLE001
            logger.warning("items_sync_failed", error=repr(e))
    try:
        async with db.async_session_factory() as session:
            result = await session.execute(
                select(
                    Item.id,
                    Item.name,
                    Item.tier,
                    Item.category,
                    Item.npc_sell_price,
                    Item.can_auction,
                    Item.can_trade,
                    Item.soulbound,
                    Item.upgrade_costs_json,
                    Item.gemstone_slots_json,
                )
            )
            _mem = {}
            for r in result.all():
                entry: dict[str, Any] = {
                    "id": r.id,
                    "name": r.name,
                    "tier": r.tier,
                    "category": r.category,
                    "npc_sell_price": r.npc_sell_price,
                    "can_auction": r.can_auction,
                    "can_trade": r.can_trade,
                    "soulbound": r.soulbound,
                }
                if r.upgrade_costs_json and r.upgrade_costs_json != "[]":
                    try:
                        entry["upgrade_costs"] = json.loads(r.upgrade_costs_json)
                    except ValueError:
                        pass
                if r.gemstone_slots_json and r.gemstone_slots_json != "[]":
                    try:
                        entry["gemstone_slots"] = json.loads(r.gemstone_slots_json)
                    except ValueError:
                        pass
                _mem[r.id] = entry
    except Exception as e:  # noqa: BLE001
        logger.warning("items_load_failed", error=repr(e))
        _mem = {}
    return _mem


async def get_items_map(sync_if_empty: bool = True) -> dict[str, dict[str, Any]]:
    return await _load_memory(sync_if_empty=sync_if_empty)


async def get_item(item_id: str) -> dict[str, Any] | None:
    if not item_id:
        return None
    items = await _load_memory()
    return items.get(item_id.upper()) or items.get(item_id)


async def item_name(item_id: str, default: str | None = None) -> str:
    item = await get_item(item_id)
    if item:
        return item["name"]
    return default if default is not None else item_id


async def npc_price(item_id: str) -> float | None:
    item = await get_item(item_id)
    if not item:
        return None
    price = item.get("npc_sell_price")
    try:
        return float(price) if price is not None else None
    except (TypeError, ValueError):
        return None


async def search_items(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """按物品 ID 或显示名模糊搜索。"""
    q = (query or "").strip()
    if not q:
        return []
    q_lower = q.lower()
    q_id = q.upper().replace(" ", "_").replace("-", "_")
    items = await _load_memory()
    exact: list[dict[str, Any]] = []
    partial: list[dict[str, Any]] = []
    for item in items.values():
        if item["id"] == q_id:
            exact.append(item)
        elif q_id in item["id"] or q_lower in item["name"].lower():
            partial.append(item)
        if len(exact) + len(partial) >= limit * 4:
            break
    return (exact + partial)[:limit]

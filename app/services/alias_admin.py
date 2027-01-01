"""修改物品别名：QQ 的 /alias 和后台「物品别名」页共用。别名的格式和查询见 item_aliases.py。"""

from __future__ import annotations

from typing import Any

from app.core.cache import AsyncTTLCache
from app.core.config.settings import settings
from app.core.exceptions import APIError
from app.gamedata import load
from app.services import app_settings, item_aliases
from app.services import bazaar as bazaar_svc
from app.services.bazaar import lookup
from app.services.skyblock import items as item_db

_products: AsyncTTLCache[list[str]] = AsyncTTLCache(maxsize=1, default_ttl=3600.0)  # 只要编号，不用每次读全部价格


async def _catalog() -> tuple[list[str], dict[str, Any], set[str]]:
    """(全部编号, 物品库, 集市编号)，集市商品、物品库和宠物都有。"""
    products = await _products.get("ids")
    if products is None:
        try:
            products = list((await bazaar_svc.get_bazaar_all())["products"])
            await _products.set("ids", products)
        except APIError:
            products = []
    items = await item_db.get_items_map()
    return list(dict.fromkeys([*products, *items, *load("pets")["tiers"]])), items, set(products)


async def resolve(name: str) -> tuple[str, list[str]]:
    """返回 (确定的物品名, 相近的物品名)。"""
    ids, items, products = await _catalog()
    found = lookup.find(name, ids, items, lambda pid: pid in products)
    return lookup.display_name(found.best, items) if found.best else "", list(dict.fromkeys(lookup.display_name(p, items) for p in found.others))


async def suggest(text: str, limit: int = 8) -> list[str]:
    """输入物品名时的建议：包含全部这些字的，开头一样的和短的在前。"""
    words = text.lower().split()
    if not words:
        return []
    ids, items, _ = await _catalog()
    names = {n for pid in ids if all(w in (n := lookup.display_name(pid, items)).lower() for w in words)}
    return sorted(names, key=lambda n: (not n.lower().startswith(words[0]), len(n), n))[:limit]


async def current() -> dict[str, list[str]]:
    """机器人和网站是两个进程，要先读数据库里最新的。"""
    await app_settings.refresh_from_db()
    try:
        return item_aliases.parse(settings.item_aliases)
    except ValueError:
        return {}


async def listing() -> list[dict[str, Any]]:
    """known：现在有没有这个物品，手动填写时可能写错。"""
    saved = await current()
    ids, items, _ = await _catalog() if saved else ([], {}, set())
    names = {item_aliases.clean(lookup.display_name(p, items)) for p in ids}
    return [{"name": n, "aliases": a, "known": item_aliases.clean(n) in names} for n, a in sorted(saved.items(), key=lambda x: x[0].lower())]


async def add(name: str, aliases: list[str], by: str) -> list[str]:
    """name 是 resolve 得到的物品名。返回这个物品现在的全部别名。"""
    _, items, products = await _catalog()
    names = {item_aliases.clean(lookup.display_name(p, items)) for p in products}
    if taken := next((a for a in aliases if a in names and a != item_aliases.clean(name)), None):
        raise ValueError(f"「{taken}」是集市里另一个物品的名称")  # 否则那个物品就查不到了；原版的 Cookie 等没有人查，可以用
    value = item_aliases.dump(await current()) + f"\n{name}={'、'.join(aliases)}"
    await app_settings.set_setting("item_aliases", value, username=by)
    return item_aliases.parse(settings.item_aliases)[name]


async def remove(alias: str, by: str) -> tuple[str, list[str]] | None:
    """返回 (物品名, 剩下的别名)，没有这个别名时返回 None。"""
    items, alias = await current(), item_aliases.clean(alias)
    name = next((n for n, a in items.items() if alias in a), None)
    if name is None:
        return None
    items[name].remove(alias)
    await app_settings.set_setting("item_aliases", item_aliases.dump(items), username=by)
    return name, items[name]

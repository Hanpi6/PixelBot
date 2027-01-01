"""玩家的物品栏（/inventory）、末影箱（/ec）和背包（/bp），以及其中一件物品的说明（/invview、/ecview、/bpview）。

格子的位置照游戏里排列：物品栏的前 9 格是快捷栏；空格子是 None。
读不到时 readable=False，不当成空的。
"""

from __future__ import annotations

import json
import re
import zlib
from typing import Any

from app.core.numbers import to_int
from app.gamedata import load
from app.services.skyblock.format import pet_view, pretty_id
from app.services.skyblock.nbt import parse_container_items, parse_slots

ARMOR = ("头盔", "胸甲", "护腿", "靴子")
EQUIPMENT = ("项链", "披风", "腰带", "手套或手镯")
_PLAIN_POWER = "NETHER_STAR"  # 不需要力量石的力量，没有对应的物品


def _data(box: Any) -> str | None:
    return box.get("data") if isinstance(box, dict) else None


def cell(it: dict[str, Any] | None) -> dict[str, Any] | None:
    """一格物品：{name, icon, rarity, count, stars}。"""
    if not it:
        return None
    icon, rarity = str(it["item_id"]), it.get("rarity") or "common"
    if pet := it.get("pet_info"):
        icon, rarity = f"PET_{pet.get('type')}", str(pet.get("tier") or rarity).lower()
    elif icon in ("RUNE", "UNIQUE_RUNE") and it.get("runes"):
        icon = f"RUNE_{next(iter(it['runes'])).upper()}"
    return {"name": it.get("display_name") or pretty_id(icon), "icon": icon, "rarity": rarity, "count": it.get("count") or 1, "stars": it.get("upgrade_level") or 0}


def _slots(data: str | None, size: int = 0) -> list[dict[str, Any] | None]:
    cells = [cell(i) for i in parse_slots(data)]
    return cells + [None] * (size - len(cells))


def backpack_slots(member: dict[str, Any]) -> int:
    """解锁了几个背包栏位：第一个默认解锁，其余用仙女之魂向 Tia 兑换；已经在用的一定算解锁。"""
    done = to_int((member.get("fairy_soul") or {}).get("fairy_exchanges"))
    used = [to_int(k) + 1 for k in (member.get("inventory") or {}).get("backpack_contents") or {}]
    return max([1 + sum(done >= n for n in load("game")["storage"]["backpack_exchanges"]), *used])


def inventory_ctx(member: dict[str, Any], pet: dict[str, Any] | None) -> dict[str, Any]:
    inv, bag, rule = member.get("inventory") or {}, member.get("accessory_bag_storage") or {}, load("game")["storage"]
    items = _slots(_data(inv.get("inv_contents")), 36)
    armor, worn = _slots(_data(inv.get("inv_armor")), 4)[:4][::-1], _slots(_data(inv.get("equipment_contents")), 4)[:4]  # 存档里靴子在前
    ender, power = _data(inv.get("ender_chest_contents")), str(bag.get("selected_power") or "")
    size = len(parse_slots(ender))
    return {
        "readable": bool(_data(inv.get("inv_contents"))),
        "power": {"name": pretty_id(power), "icon": load("xp_costs")["manual"]["power_stones"].get(power.lower(), _PLAIN_POWER)} if power else None,
        "magical_power": bag.get("highest_magical_power"),
        "backpacks": {"unlocked": backpack_slots(member), "max": len(rule["backpack_exchanges"]) + 1, "used": len(inv.get("backpack_contents") or {})},
        "ender": {"pages": -(-size // rule["ender_page"]), "max": rule["ender_pages"], "slots": size} if size else None,
        "armor": [{"slot": s, "item": i} for s, i in zip(ARMOR, armor)], "equipment": [{"slot": s, "item": i} for s, i in zip(EQUIPMENT, worn)],
        "pet": pet_view(pet), "hotbar": items[:9], "items": items[9:36],
    }  # fmt: skip


def _view(boxes: list[dict[str, Any]], number: int, **more: Any) -> dict[str, Any]:
    """boxes：[{no, name, icon, items}]，number 是要看的那一个。"""
    picked = next((b for b in boxes if b["no"] == number), None)
    after = next((b["no"] for b in boxes if b["no"] > number), None)
    return {
        "readable": bool(boxes), "number": number, "found": picked is not None, "items": picked["items"] if picked else [], "name": picked["name"] if picked else "", "icon": picked["icon"] if picked else "",
        "boxes": [{"no": b["no"], "name": b["name"], "used": sum(i is not None for i in b["items"]), "size": len(b["items"])} for b in boxes], "after": after, **more,
    }  # fmt: skip


def ender_ctx(member: dict[str, Any], number: int | None) -> dict[str, Any]:
    rule = load("game")["storage"]
    items, each = _slots(_data((member.get("inventory") or {}).get("ender_chest_contents"))), rule["ender_page"]
    boxes = [{"no": n // each + 1, "name": "末影箱", "icon": "ENDER_CHEST", "items": items[n : n + each]} for n in range(0, len(items), each)]
    return _view(boxes, number or 1, unlocked=len(boxes), max=rule["ender_pages"])


def backpack_ctx(member: dict[str, Any], number: int | None) -> dict[str, Any]:
    inv, boxes = member.get("inventory") or {}, []
    packs, icons = inv.get("backpack_contents") or {}, inv.get("backpack_icons") or {}
    for key in sorted((k for k in packs if str(k).isdigit()), key=int):
        look = next(iter(parse_container_items(_data(icons.get(key)))), None) or {"item_id": "SMALL_BACKPACK", "display_name": "背包"}
        boxes.append({"no": int(key) + 1, "name": pretty_id(look["item_id"]) if look.get("rarity") else look["display_name"], "icon": look["item_id"], "items": _slots(_data(packs[key]))})
    return _view(boxes, number or (boxes[0]["no"] if boxes else 1), unlocked=backpack_slots(member), max=len(load("game")["storage"]["backpack_exchanges"]) + 1)


# ---------- 单件物品的说明 ----------


def pack_lore(member: dict[str, Any], box: str, number: int = 1) -> bytes:
    """一张卡片里每一格的说明，压缩后约 10 KB。发出卡片时记住，之后用序号查看，存档更新了也不会对不上。"""
    inv, each = member.get("inventory") or {}, load("game")["storage"]["ender_page"]
    if box == "inv":
        slots = parse_slots(_data(inv.get("inv_contents")), lore=True)
    elif box == "ec":
        slots = parse_slots(_data(inv.get("ender_chest_contents")), lore=True)[(number - 1) * each : number * each]
    else:
        slots = parse_slots(_data((inv.get("backpack_contents") or {}).get(str(number - 1))), lore=True)
    return zlib.compress(json.dumps([i and {"lore": i["lore"], **(cell(i) or {})} for i in slots]).encode())


def slot_index(box: str, word: str) -> int | None:
    """使用者写的序号 → 第几格。物品栏由左上至右下是 1–27，快捷栏是 a–i；末影箱和背包是 1–45。"""
    if box == "inv" and re.fullmatch(r"[a-iA-I]", word):
        return ord(word.lower()) - ord("a")
    if not re.fullmatch(r"[0-9]{1,2}", word) or not 1 <= int(word) <= (27 if box == "inv" else 45):
        return None
    return int(word) + 8 if box == "inv" else int(word) - 1


def item_at(packed: bytes, index: int) -> dict[str, Any] | None:
    slots = json.loads(zlib.decompress(packed))
    return slots[index] if index < len(slots) else None

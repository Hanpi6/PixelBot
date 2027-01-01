"""SkyBlock 物品 NBT 解析（独立于 QQ 指令 / Web / 渲染）。

Hypixel API 的 item_bytes 为 base64(gzip(NBT))。本模块负责：
- decode_item_bytes: 解析单件物品（AH 拍卖项等）的 ExtraAttributes
- parse_container_items: 解析玩家容器（inventory/末影箱/背包/饰品袋等）内的物品列表
"""

from __future__ import annotations

import base64
import gzip
import io
import json
import re
from typing import Any

import structlog

logger = structlog.get_logger("skyblock.nbt")


_NBT_PATCHED = False


def _import_nbt():
    """导入 nbt 库并打补丁：部分物品 lore 含非法 UTF-8（脏字节），改用 errors=replace 避免整箱解析失败。"""
    global _NBT_PATCHED
    from nbt import nbt as nbtlib

    if not _NBT_PATCHED:
        def _patched_parse_buffer(self, buffer):  # noqa: ANN001
            length = nbtlib.TAG_Short(buffer=buffer)
            read = buffer.read(length.value)
            if len(read) != length.value:
                raise nbtlib.StructError()
            self.value = read.decode("utf-8", errors="replace")

        nbtlib.TAG_String._parse_buffer = _patched_parse_buffer
        _NBT_PATCHED = True
    return nbtlib


def find_tag(tag: Any, name: str) -> Any | None:
    """递归查找指定名称的 TAG。"""
    if hasattr(tag, "tags"):
        for t in tag.tags:
            if t.name == name:
                return t
        for t in tag.tags:
            found = find_tag(t, name)
            if found is not None:
                return found
    return None


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.lower() in ("1", "true", "yes")
    return False


def parse_extra_attributes(extra: Any) -> dict[str, Any]:
    """把 ExtraAttributes 标签解析为统一结构。"""
    result: dict[str, Any] = {}
    extra_fields: dict[str, Any] = {}
    for tag in extra.tags:
        name = tag.name
        if name == "id":
            result["item_id"] = str(tag.value)
        elif name == "uuid":
            result["uuid"] = str(tag.value)
        elif name == "modifier":
            result["modifier"] = str(tag.value).lower()
        elif name == "upgrade_level":
            try:
                result["upgrade_level"] = int(tag.value)
            except (TypeError, ValueError):
                pass
        elif name == "enchantments":
            enchants: dict[str, int] = {}
            if hasattr(tag, "tags"):
                for e in tag.tags:
                    try:
                        enchants[str(e.name).lower()] = int(e.value)
                    except (TypeError, ValueError):
                        continue
            result["enchantments"] = enchants
        elif name == "hot_potato_count":
            try:
                result["hot_potato_count"] = int(tag.value)
            except (TypeError, ValueError):
                pass
        elif name == "rarity_upgrades":
            try:
                result["rarity_upgrades"] = int(tag.value)
            except (TypeError, ValueError):
                pass
        elif name == "soulbound":
            result["soulbound"] = _as_bool(tag.value)
        elif name == "petInfo":
            raw = tag.value
            try:
                raw = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
                info = json.loads(raw)
                if isinstance(info, dict):
                    result["pet_info"] = info
            except (ValueError, UnicodeDecodeError):
                pass
        elif name == "skin":
            result["skin"] = str(tag.value)
        elif name == "runes":
            runes: dict[str, int] = {}
            if hasattr(tag, "tags"):
                for e in tag.tags:
                    runes[str(e.name).lower()] = int(e.value)
            result["runes"] = runes
        elif name == "gems":
            # gems 结构：<SLOT>=Compound{quality: "FLAWLESS", uuid: ...}，同级有 <SLOT>_gem = "JASPER"
            gems: list[dict[str, str]] = []
            unlocked: list[str] = []
            if hasattr(tag, "tags"):
                attrs = {
                    t.name: str(t.value) for t in tag.tags if not hasattr(t, "tags")
                }
                for g in tag.tags:
                    if g.name == "unlocked_slots" and hasattr(g, "tags"):
                        unlocked = [str(x.value) for x in g.tags]
                        continue
                    slot = g.name
                    if slot.endswith("_gem"):
                        continue
                    # 新格式是 {quality, uuid}，旧物品直接写成 "FINE"
                    quality = next((str(sub.value).upper() for sub in g.tags if sub.name == "quality"), None) if hasattr(g, "tags") else str(g.value).upper()
                    if not quality:
                        continue
                    gtype = attrs.get(f"{slot}_gem")
                    if not gtype:
                        base_slot = slot.rsplit("_", 1)[0] if slot.rsplit("_", 1)[-1].isdigit() else slot
                        gtype = base_slot
                    gems.append({"type": str(gtype).upper(), "quality": quality, "slot": slot})
            result["gems"] = gems
            if unlocked:
                result["gem_unlocked_slots"] = unlocked
        elif name == "ability_scroll":
            if hasattr(tag, "tags"):
                result["ability_scroll"] = [str(t.value) for t in tag.tags]
        elif name == "booster_tiers":
            if hasattr(tag, "tags"):
                result["booster_tiers"] = {str(t.name): int(t.value) for t in tag.tags}
        elif name == "boosters":
            if hasattr(tag, "tags"):
                result["boosters"] = [str(t.value) for t in tag.tags]
        elif name == "line" or name == "hook" or name == "sinker":
            if hasattr(tag, "tags"):
                part = next((str(t.value) for t in tag.tags if t.name == "part"), None)
                if part:
                    result.setdefault("rod_parts", {})[name] = part
                    if any(t.name == "donated_museum" and t.value for t in tag.tags):
                        result.setdefault("rod_parts_bound", []).append(name)
        elif name == "new_year_cake_bag_data":
            cakes = _container_items(_read_nbt(bytes(tag.value)))
            result["cake_years"] = [c["extra"]["new_years_cake"] for c in cakes if (c.get("extra") or {}).get("new_years_cake")]
        elif name == "talisman_enrichment":
            result["enrichment"] = str(tag.value).lower()
        elif name == "power_ability_scroll":
            result["power_ability_scroll"] = str(tag.value)
        elif name == "dye_item":
            result["dye_item"] = str(tag.value)
        elif name.startswith("drill_part"):
            result.setdefault("drill_parts", {})[name] = str(tag.value)
        elif name in (
            "originTag",
            "dungeon_item_level",
            "baseStatBoostPercentage",
            "item_tier",
            "boss_tier",
            "potion",
            "potion_level",
            "potion_type",
            "timestamp",
            "dungeon_skill_req",
            "farming_for_dummies_count",
            "art_of_war_count",
            "artOfPeaceApplied",
            "art_of_peace",
            "jalapeno_count",
            "mana_disintegrator_count",
            "wood_singularity_count",
            "polarvoid",
            "divan_powder_coating",
            "silex",
            "tuned_transmission",
            "ethermerge",
            "champion_combat_xp",
            "farmed_cultivating",
            "levelable_exp",
            "levelable_lvl",
            "levelable_overclocks",
            "sack_pss",
            "thunder_charge",
            "collected_coins",
            "winning_bid",
            "additional_coins",
            "donated_museum",
            "new_years_cake",
            "is_shiny",
            "edition",
            "raffle_year",
            "party_hat_color",
            "party_hat_emoji",
            "pickonimbus_durability",
        ):
            raw_val = tag.value
            if isinstance(raw_val, (bool,)):
                extra_fields[name] = raw_val
            else:
                try:
                    extra_fields[name] = int(raw_val)
                except (TypeError, ValueError):
                    extra_fields[name] = str(raw_val)
        # 其余属性按需保留少量常用项，避免无限膨胀
    if extra_fields:
        result["extra"] = extra_fields
    return result


_FORMAT = re.compile(r"§.|%%[^%]+%%")
_STARS = re.compile(r"[✪➊➋➌➍➎]")
_RARITIES = ("VERY SPECIAL", "SPECIAL", "ULTIMATE", "DIVINE", "MYTHIC", "LEGENDARY", "EPIC", "RARE", "UNCOMMON", "COMMON")
_RARITY = re.compile(r"\b(" + "|".join(_RARITIES) + r")\b")


def _lore_flags(item_tag: Any, parsed: dict[str, Any]) -> None:
    """从物品名称和 Lore 提取显示名、稀有度和少量标志，不保存 Lore 原文以省内存。"""
    display = find_tag(item_tag, "display")
    name_tag = next((t for t in getattr(display, "tags", ()) if t.name == "Name"), None)
    if name_tag is not None:
        name = " ".join(_STARS.sub("", _FORMAT.sub("", str(name_tag.value))).split())
        if name:
            parsed["display_name"] = name[:80]
    lore_tag = find_tag(item_tag, "Lore")
    if lore_tag is None or not hasattr(lore_tag, "tags"):
        return
    text = "\n".join(str(t.value) for t in lore_tag.tags[:40])
    # 只认物品上单独一行的「* Soulbound *」「* Co-op Soulbound *」；说明文字里提到 soulbound 的不算
    parsed["lore_soulbound"] = any(_FORMAT.sub("", line).strip(" *").lower() in ("soulbound", "co-op soulbound") for line in text.split("\n") if "*" in line)
    last = _FORMAT.sub("", str(lore_tag.tags[-1].value)) if lore_tag.tags else ""  # 最后一行写着稀有度和类别
    if "COSMETIC" in last:
        parsed["lore_cosmetic"] = True
    rarity = _RARITY.search(last)
    if rarity:
        parsed["rarity"] = rarity[1].lower().replace(" ", "_")
    if "ACCESSORY" in last or "HATCESSORY" in last:
        parsed["lore_accessory"] = True


def _normalize_item(item: dict[str, Any], count: int = 1) -> dict[str, Any]:
    item["count"] = max(1, int(count))
    return item


def decode_item_bytes(item_bytes: str | None) -> dict[str, Any] | None:
    """解码 base64 + gzip 的 item_bytes，返回物品属性 dict（失败返回 None）。"""
    if not item_bytes:
        return None
    try:
        nbtlib = _import_nbt()
        raw = gzip.decompress(base64.b64decode(item_bytes))
        nbt_file = nbtlib.NBTFile(buffer=io.BytesIO(raw))
        extra = find_tag(nbt_file, "ExtraAttributes")
        if extra is None:
            return None
        parsed = parse_extra_attributes(extra)
        if not parsed.get("item_id"):
            return None
        _lore_flags(nbt_file, parsed)
        count = find_tag(nbt_file, "Count")
        return _normalize_item(parsed, int(count.value) if count is not None else 1)
    except Exception as e:  # noqa: BLE001
        logger.debug("item_bytes_parse_failed", error=repr(e))
        return None


def _read_nbt(raw: bytes) -> Any | None:
    """读取 gzip 压缩的 NBT；数据损坏时返回 None。"""
    try:
        return _import_nbt().NBTFile(buffer=io.BytesIO(gzip.decompress(raw)))
    except Exception as e:  # noqa: BLE001
        logger.debug("nbt_parse_failed", error=repr(e))
        return None


def _lore_lines(item_tag: Any) -> list[str]:
    """物品的名称和说明原文，保留 § 颜色代码。"""
    tags = {t.name: t for t in getattr(find_tag(item_tag, "display"), "tags", ())}
    return [*([str(tags["Name"].value)] if "Name" in tags else []), *(str(t.value) for t in getattr(tags.get("Lore"), "tags", ()))]


def _slots(nbt_file: Any | None, lore: bool = False) -> list[dict[str, Any] | None]:
    """按格子的顺序返回物品，空格子是 None。lore=True 时加上说明原文。"""
    # 顶层通常是名为 "i" 的列表，子标签为槽位物品
    container = next((t for t in getattr(nbt_file, "tags", ()) if t.name == "i" and hasattr(t, "tags")), nbt_file)
    items: list[dict[str, Any] | None] = []
    for item_tag in getattr(container, "tags", ()):
        extra = find_tag(item_tag, "ExtraAttributes") if hasattr(item_tag, "tags") else None
        parsed = parse_extra_attributes(extra) if extra is not None else {}
        if not parsed.get("item_id"):
            items.append(None)
            continue
        _lore_flags(item_tag, parsed)
        count_tag = next((t for t in item_tag.tags if t.name == "Count"), None)
        try:
            count = int(count_tag.value) if count_tag is not None else 1
        except (TypeError, ValueError):
            count = 1
        if lore:
            parsed["lore"] = _lore_lines(item_tag)
        items.append(_normalize_item(parsed, count))
    return items


def _container_items(nbt_file: Any | None) -> list[dict[str, Any]]:
    return [i for i in _slots(nbt_file) if i is not None]


def _b64(data: str | None) -> bytes:
    try:
        return base64.b64decode(data or "")
    except ValueError:
        return b""


def parse_container_items(data_b64: str | None) -> list[dict[str, Any]]:
    """解析容器（base64 NBT）内物品列表，返回含 item_id/count/附魔/重铸/星级等的 dict 列表。"""
    raw = _b64(data_b64)
    return _container_items(_read_nbt(raw)) if raw else []


def parse_slots(data_b64: str | None, lore: bool = False) -> list[dict[str, Any] | None]:
    """和 parse_container_items 一样，但保留空格子（None），用来照游戏里的位置排列。"""
    raw = _b64(data_b64)
    return _slots(_read_nbt(raw), lore) if raw else []


def parse_toolkit(toolkit: Any) -> list[dict[str, Any]]:
    """农具箱、狩猎工具箱里的物品。正在使用的那件同时出现在背包里，所以跳过，免得算两次。"""
    if not isinstance(toolkit, dict) or not toolkit.get("IS_UNLOCKED"):
        return []
    in_use = toolkit.get("IN_USE") if isinstance(toolkit.get("IN_USE"), dict) else {}
    items: list[dict[str, Any]] = []
    for category, slots in toolkit.items():
        if category in ("IN_USE", "IS_UNLOCKED") or not isinstance(slots, (dict, list)):
            continue
        used = in_use.get(category) or {}
        for index, slot in slots.items() if isinstance(slots, dict) else enumerate(slots):
            taken = used.get(str(index)) if isinstance(used, dict) else (used[index] if isinstance(used, list) and isinstance(index, int) and index < len(used) else None)
            if taken is True or not isinstance(slot, dict):
                continue
            root = _read_nbt(_b64(slot.get("data"))) if slot.get("data") else None
            parsed = parse_extra_attributes(root) if root is not None else {}  # 工具箱只保存属性，没有名称和说明
            if parsed.get("item_id"):
                items.append(_normalize_item(parsed, 1))
    return items

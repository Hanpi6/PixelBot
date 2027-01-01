"""总资产估价（个人 + 合作存档）。

结果要能和 SkyCrypt、SkyHelper 等机器人对得上，所以完全照 SkyHelper-Networth 的算法：
- 价格：只用 SkyHelper 公开价格表（pricesV2.json）。表里没有的物品不计入，列在「未估价」里；
  整张表都下载不到时，才退回 Bazaar 卖价 → AH 最低 BIN → 近期成交价 → NPC 售价
- 物品价 = 基础价 × 数量 + 附魔、星级、宝石、重铸等修正（每一堆只加一次）
- 不计入：已经融合的属性碎片、Rift 里的物品（其他网站都不算，算进去会多出 1~2B）

合作存档：成员个人资产 + 共享物品（按 uuid 去重，只算一次）+ 合作银行（只算一次）
对照方法见 tests/networth_parity/README.md
"""

from __future__ import annotations

import asyncio
import re
from collections import defaultdict
from typing import Any

import structlog
from sqlalchemy import select

import app.database as db
from app.core.config.settings import settings
from app.core.cpu import run_cpu
from app.core.exceptions import APINotFoundError
from app.core.numbers import to_int
from app.core.timeutil import utcnow
from app.database.models_business import CoopNetworthHistory, NetworthHistory
from app.services import auction as auction_svc
from app.services import bazaar as bazaar_svc
from app.services import market_prices as market_price_svc
from app.services.minecraft.player import resolve_uuids_to_names
from app.services.skyblock import items as item_db
from app.services.skyblock import leveling as lv
from app.services.skyblock.nbt import parse_container_items, parse_toolkit
from app.services.skyblock.player import (
    _member_for,
    find_profile,
    get_museum_items_for_profile,
    get_profiles,
    in_coop,
    invited,
    left_at,
)

logger = structlog.get_logger("networth")

# 菜单/系统类物品：不参与估价，也不列为未估价
NON_TRADABLE_ITEMS = {
    "SKYBLOCK_MENU",
    "RUNEBOOK",
    "BINGO_CARD",
    "SECRET_BINGO_CARD",
    "GIFT_COMPASS",
    "MAGICAL_WATER_BUCKET",
    "DOJO_BLACK_BELT",
    "CHISEL",
    "ABIPHONE_XIII_PROGIGA",
    "BLAZETEKK_HAM_RADIO",
    "KUUDRA_SHOP_ITEM",
    "PORTAL_TO_THE_HUB",
    "DUNGEON_ORB",
}

# ============ SkyHelper 计价值常量 ============
APPLICATION_WORTH: dict[str, float] = {
    "enrichment": 0.5,
    "farmingForDummies": 0.5,
    "overclocker3000": 0.9,
    "gemstonePowerScroll": 0.5,
    "woodSingularity": 0.5,
    "artOfWar": 0.6,
    "fumingPotatoBook": 0.6,
    "gemstoneSlots": 0.6,
    "runes": 0.6,
    "tunedTransmission": 0.7,
    "pocketSackInASack": 0.7,
    "essence": 0.75,
    "silex": 0.75,
    "artOfPeace": 0.8,
    "divanPowderCoating": 0.8,
    "enchantmentUpgrades": 0.8,
    "jalapenoBook": 0.8,
    "manaDisintegrator": 0.8,
    "recombobulator": 0.8,
    "thunderInABottle": 0.8,
    "enchantments": 0.85,
    "booster": 0.8,
    "dye": 0.9,
    "gemstoneChambers": 0.9,
    "rodPart": 1,
    "drillPart": 1,
    "etherwarp": 1,
    "masterStar": 1,
    "gemstone": 1,
    "hotPotatoBook": 1,
    "abilityScroll": 1,
    "polarvoidBook": 1,
    "prestigeItem": 1,
    "reforge": 1,
    "petCandy": 0.65,
    "soulboundPetSkins": 0.8,
    "soulboundSkins": 0.8,
    "petItem": 1,
}
ENCHANTMENTS_WORTH: dict[str, float] = {
    "COUNTER_STRIKE": 0.2,
    "BIG_BRAIN": 0.35,
    "ULTIMATE_INFERNO": 0.35,
    "OVERLOAD": 0.35,
    "ULTIMATE_SOUL_EATER": 0.35,
    "ULTIMATE_FATAL_TEMPO": 0.65,
}
BLOCKED_ENCHANTMENTS: dict[str, list[str]] = {
    "BONE_BOOMERANG": ["OVERLOAD", "POWER", "ULTIMATE_SOUL_EATER"],
    "DEATH_BOW": ["OVERLOAD", "POWER", "ULTIMATE_SOUL_EATER"],
    "GARDENING_AXE": ["REPLENISH"],
    "GARDENING_HOE": ["REPLENISH"],
    "ADVANCED_GARDENING_AXE": ["REPLENISH"],
    "ADVANCED_GARDENING_HOE": ["REPLENISH"],
}
IGNORED_ENCHANTMENTS: dict[str, int] = {"SCAVENGER": 5}
STACKING_ENCHANTMENTS = {"EXPERTISE", "COMPACT", "ABSORB", "CULTIVATING", "CHAMPION", "HECATOMB", "TOXOPHILITE"}
IGNORE_SILEX = {"PROMISING_SPADE", "PROMISING_AXE"}
MASTER_STARS = [
    "FIRST_MASTER_STAR",
    "SECOND_MASTER_STAR",
    "THIRD_MASTER_STAR",
    "FOURTH_MASTER_STAR",
    "FIFTH_MASTER_STAR",
]
ALLOWED_RECOMBOBULATED_CATEGORIES = {
    "ACCESSORY",
    "NECKLACE",
    "GLOVES",
    "BRACELET",
    "BELT",
    "CLOAK",
    "VACUUM",
}
ALLOWED_RECOMBOBULATED_IDS = {
    "DIVAN_HELMET",
    "DIVAN_CHESTPLATE",
    "DIVAN_LEGGINGS",
    "DIVAN_BOOTS",
    "FERMENTO_HELMET",
    "FERMENTO_CHESTPLATE",
    "FERMENTO_LEGGINGS",
    "FERMENTO_BOOTS",
    "SHADOW_ASSASSIN_CLOAK",
    "STARRED_SHADOW_ASSASSIN_CLOAK",
}
ENCHANTMENT_UPGRADES: dict[str, list[tuple[str, int, bool]]] = {
    "SCAVENGER": [("GOLDEN_BOUNTY", 6, False)],
    "PESTERMINATOR": [("PESTHUNTING_GUIDE", 6, False)],
    "LUCK_OF_THE_SEA": [("GOLD_BOTTLE_CAP", 7, False)],
    "PISCARY": [("TROUBLED_BUBBLE", 7, False)],
    "FRAIL": [("SEVERED_PINCER", 7, False)],
    "SPIKED_HOOK": [("OCTOPUS_TENDRIL", 7, False)],
    "CHARM": [("CHAIN_END_TIMES", 6, False)],
    "SMITE": [("SEVERED_HAND", 7, False)],
    "ENDER_SLAYER": [("ENDSTONE_IDOL", 7, False)],
    "BANE_OF_ARTHROPODS": [("ENSNARED_SNAIL", 7, False)],
    "VENOMOUS": [("FATEFUL_STINGER", 7, False)],
    "THORNS": [("PRICKLY_CREEPER", 4, False)],
    "SCUBA": [("VIBRANT_CORAL", 6, False)],
    "FOREST_PLEDGE": [("WATER_HYACINTH", 6, False)],
    "KARMA": [("FORESTS_FAVOR", 6, False)],
    "STEALTH": [("DISTANT_ECHO", 6, False)],
    "BUTCHER": [("NATURE_SPIRIT", 7, False)],
    "CRITICAL": [("POINTY_EYE", 7, False)],
}
for _crop in (
    "WHEAT",
    "CARROT",
    "POTATO",
    "PUMPKIN",
    "MELON",
    "MUSHROOMS",
    "COCOA",
    "CACTI",
    "CANE",
    "WARTS",
    "SUNFLOWER",
    "MOONFLOWER",
    "ROSE",
):
    ENCHANTMENT_UPGRADES[f"TURBO_{_crop}"] = [
        ("TURBO_GOURD", 6, True),
        ("ENCHANTED_TURBO_GOURD", 7, True),
    ]

REFORGES: dict[str, str] = {
    "stiff": "HARDENED_WOOD",
    "trashy": "OVERFLOWING_TRASH_CAN",
    "salty": "SALT_CUBE",
    "aote_stone": "AOTE_STONE",
    "blazing": "BLAZEN_SPHERE",
    "waxed": "BLAZE_WAX",
    "rooted": "BURROWING_SPORES",
    "calcified": "CALCIFIED_HEART",
    "candied": "CANDY_CORN",
    "perfect": "DIAMOND_ATOM",
    "fleet": "DIAMONITE",
    "fabled": "DRAGON_CLAW",
    "spiked": "DRAGON_SCALE",
    "royal": "DWARVEN_TREASURE",
    "warped": "ENDSTONE_GEODE",
    "coldfusion": "ENTROPY_SUPPRESSOR",
    "blooming": "FLOWERING_BOUQUET",
    "fanged": "FULL_JAW_FANGING_KIT",
    "jaded": "JADERALD",
    "jerry_stone": "JERRY_STONE",
    "magnetic": "LAPIS_CRYSTAL",
    "earthy": "LARGE_WALNUT",
    "groovy": "MANGROVE_GEM",
    "fortified": "METEOR_SHARD",
    "gilded": "MIDAS_JEWEL",
    "cubic": "MOLTEN_CUBE",
    "moonglade": "MOONGLADE_JEWEL",
    "lunar": "MOONSTONE",
    "necrotic": "NECROMANCER_BROOCH",
    "fruitful": "ONYX",
    "precise": "OPTICAL_LENS",
    "mossy": "OVERGROWN_GRASS",
    "pitchin": "PITCHIN_KOI",
    "undead": "PREMIUM_FLESH",
    "blood_soaked": "PRESUMED_GALLON_OF_RED_PAINT",
    "mithraic": "PURE_MITHRIL",
    "reinforced": "RARE_DIAMOND",
    "ridiculous": "RED_NOSE",
    "loving": "RED_SCARF",
    "auspicious": "ROCK_GEMSTONE",
    "treacherous": "RUSTY_ANCHOR",
    "headstrong": "SALMON_OPAL",
    "strengthened": "SEARING_STONE",
    "glistening": "SHINY_PRISM",
    "bustling": "SKYMART_BROCHURE",
    "spiritual": "SPIRIT_DECOY",
    "squeaky": "SQUEAKY_TOY",
    "sunny": "SUNSTONE",
    "suspicious": "SUSPICIOUS_VIAL",
    "snowy": "TERRY_SNOWGLOBE",
    "dimensional": "TITANIUM_TESSERACT",
    "ambered": "AMBER_MATERIAL",
    "beady": "BEADY_EYES",
    "blessed": "BLESSED_FRUIT",
    "bulky": "BULKY_STONE",
    "buzzing": "CLIPPED_WINGS",
    "erudite": "DAEDALUS_NOTES",
    "submerged": "DEEP_SEA_ORB",
    "renowned": "DRAGON_HORN",
    "festive": "FROZEN_BAUBLE",
    "giant": "GIANT_TOOTH",
    "lustrous": "GLEAMING_CRYSTAL",
    "bountiful": "GOLDEN_BALL",
    "chomp": "KUUDRA_MANDIBLE",
    "lucky": "LUCKY_DICE",
    "mantid": "MANTID_CLAW",
    "stellar": "PETRIFIED_STARFALL",
    "scraped": "POCKET_ICEBERG",
    "ancient": "PRECURSOR_GEAR",
    "refined": "REFINED_AMBER",
    "empowered": "SADAN_BROOCH",
    "withered": "WITHER_BLOOD",
    "glacial": "FRIGID_HUSK",
    "heated": "HOT_STUFF",
    "blood_shot": "SHRIVELED_CORNEA",
    "overpriced": "OVERPRICED_DRINK",
    "deep_fried": "HASHBROWN",
    "geometric": "GEOMETRIC_ODDITY",
    "thorny": "BLOOMING_THORNS",
    "sticky": "EXTREMELY_MILD_ADHESIVE",
    "majestic": "MORNING_DEW",
    "marshy": "MARSHROOM",
    "oxidizing": "OXIDIZING_SUBSTANCE",
    "lively": "LIVING_ALLOY",
    "slimy": "SLIMERALD",
    "polished": "CROSSGUARD_POLISH",
    "dirty": "DIRT_BOTTLE",
    "moil": "MOIL_LOG",
    "toil": "TOIL_LOG",
    "greater_spook": "BOO_STONE",
    "knowledgeable": "WATERMENS_ENCYCLOPEDIA",
    "tangled": "GORDIAN_KNOT",
    "slippery": "BLADE_OIL",
}
SOULBOUND_PETS = {"GRANDMA_WOLF", "KUUDRA", "BINGO"}
BLOCKED_CANDY_REDUCE_PETS = {
    "ENDER_DRAGON",
    "GOLDEN_DRAGON",
    "SCATHA",
    "JADE_DRAGON",
    "ROSE_DRAGON",
}
MIDAS_SWORDS = {
    "MIDAS_SWORD": (50_000_000, "MIDAS_SWORD_50M"),
    "STARRED_MIDAS_SWORD": (250_000_000, "STARRED_MIDAS_SWORD_250M"),
    "MIDAS_STAFF": (100_000_000, "MIDAS_STAFF_100M"),
    "STARRED_MIDAS_STAFF": (500_000_000, "STARRED_MIDAS_STAFF_500M"),
}

# 按 SkyHelper 的规则算作装饰品、但类别和 Lore 看不出来的物品
COSMETIC_IDS = {
    "ANCIENT_ELEVATOR", "BEDROCK", "CREATIVE_MIND", "DCTR_SPACE_HELM", "DEAD_BUSH_OF_LOVE", "DUECES_BUILDER_CLAY",
    "GAME_BREAKER", "POTATO_BASKET", "RUNE", "UNIQUE_RUNE",
}  # fmt: skip

CONTAINER_LABELS: dict[str, str] = {
    "armor": "盔甲 Armor",
    "equipment": "装备 Equipment",
    "inventory": "主背包 Inventory",
    "enderchest": "末影箱 Ender Chest",
    "accessories": "饰品袋 Accessory Bag",
    "personal_vault": "个人金库 Vault",
    "fishing_bag": "钓鱼袋 Fishing Bag",
    "potion_bag": "药水袋 Potion Bag",
    "sacks_bag": "袋子 Sacks Bag",
    "candy_inventory": "糖果袋 Candy",
    "carnival_mask_inventory": "嘉年华面具 Carnival Mask",
    "quiver": "箭袋 Quiver",
    "storage": "背包 Storage",
    "wardrobe": "衣柜 Wardrobe",
    "museum": "博物馆 Museum",
    "sacks": "袋子内容 Sacks",
    "essence": "精华 Essence",
    "pets": "宠物 Pets",
    "toolkit": "工具箱 Toolkits",
}


def _num(v: Any) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    return f if f == f else 0.0


def _is_cosmetic(item: dict[str, Any], meta: dict[str, Any], item_id: str, name: str) -> bool:
    """整件都算装饰品：皮肤、染料、符文、纪念品等。"""
    text = f"{item_id}{name}".upper()
    category = str(meta.get("category") or "").upper()
    return "DYE" in text or "SKIN" in text or category in ("COSMETIC", "MEMENTO") or bool(item.get("lore_cosmetic")) or item_id in COSMETIC_IDS


def _is_soulbound(item: dict[str, Any], meta: dict[str, Any]) -> bool:
    """灵魂绑定：以物品上写的为准；没有说明文字的（工具箱）才看物品库。"""
    if item.get("soulbound") or item.get("donated_museum") or (item.get("extra") or {}).get("donated_museum"):
        return True
    return bool(item["lore_soulbound"]) if "lore_soulbound" in item else meta.get("soulbound") is True or (meta.get("can_auction") is False and meta.get("can_trade") is False)


def _variant(item_id: str, extra: dict[str, Any]) -> str | None:
    """同一个物品 ID 下，要看颜色或编号才知道价格的几种物品。"""
    has = lambda k: extra.get(k) is not None  # noqa: E731
    if item_id == "NEW_YEAR_CAKE":
        return f"NEW_YEAR_CAKE_{extra.get('new_years_cake')}"
    if item_id in ("PARTY_HAT_CRAB", "PARTY_HAT_CRAB_ANIMATED", "BALLOON_HAT_2024", "BALLOON_HAT_2025") and has("party_hat_color"):
        return f"{item_id}_{str(extra['party_hat_color']).upper()}"
    if item_id == "DCTR_SPACE_HELM":
        return "DCTR_SPACE_HELM_EDITIONED" if has("edition") else "DCTR_SPACE_HELM_RAFFLE" if has("raffle_year") else None
    if item_id == "CREATIVE_MIND" and not extra.get("edition"):
        return "CREATIVE_MIND_UNEDITIONED"
    if item_id == "ANCIENT_ELEVATOR" and has("edition"):
        return "ANCIENT_ELEVATOR_EDITIONED"
    return None


def _rarity(item: dict[str, Any], meta: dict[str, Any]) -> str:
    """稀有度：优先用物品上写的，读不到时用物品库的，再加上重组提升的一级。"""
    if item.get("rarity"):
        return str(item["rarity"])
    tier = str(meta.get("tier") or "common").lower()
    order = lv.PET_TIER_ORDER
    if to_int(item.get("rarity_upgrades")) and tier in order[:6]:
        tier = order[order.index(tier) + 1]
    return tier


# ============================================================
# 价格源
# ============================================================


class PriceProvider:
    """统一价格来源（可离线构造，便于测试注入）。

    参数顺序保持向后兼容：PriceProvider(bazaar_products, ah_index, item_meta, ...)。
    market_prices 为 SkyHelper pricesV2.json 的 dict（键为全大写）。
    """

    def __init__(
        self,
        bazaar_products: dict[str, Any] | None = None,
        ah_index: dict[str, dict[str, Any]] | None = None,
        item_meta: dict[str, dict[str, Any]] | None = None,
        *,
        bazaar_last_updated: int | None = None,
        recent_prices: dict[str, dict[str, Any]] | None = None,
        market_prices: dict[str, float] | None = None,
    ) -> None:
        self.products = bazaar_products or {}
        self.ah_index = ah_index or {}
        self.items = item_meta or {}
        self.bazaar_last_updated = bazaar_last_updated
        self.recent_prices = recent_prices or {}
        self.market_prices = market_prices or {}

    # ---------- 基础价格查询 ----------
    def market_price(self, key: str | None) -> float | None:
        if not key:
            return None
        v = self.market_prices.get(str(key).upper())
        try:
            return float(v) if v is not None and float(v) > 0 else None
        except (TypeError, ValueError):
            return None

    def bazaar_sell(self, item_id: str | None) -> float | None:
        """Bazaar 立即卖出价（最高买单方向）。"""
        if not item_id:
            return None
        product = self.products.get(item_id.upper())
        if not product:
            return None
        bids = [
            x.get("pricePerUnit")
            for x in (product.get("sell_summary") or [])
            if isinstance(x, dict) and x.get("pricePerUnit") is not None
        ]
        if bids:
            try:
                price = max(float(b) for b in bids)
                if price > 0:
                    return price
            except (TypeError, ValueError):
                pass
        quick = product.get("quick_status") or {}
        price = quick.get("sellPrice")
        try:
            return float(price) if price and float(price) > 0 else None
        except (TypeError, ValueError):
            return None

    def price_of(self, key: str | None) -> tuple[float | None, str | None]:
        """查 SkyHelper 价格表；没有这张表时，按 Bazaar → AH 索引 → 近期成交 的顺序取价。"""
        if not key:
            return None, None
        ku = str(key).upper()
        p = self.market_price(ku)
        if p is not None:
            return p, "skyhelper"
        if self.market_prices:
            return None, None  # 其他网站也不计这件物品；拿别处的挂单价来补，总值会偏高
        p = self.bazaar_sell(ku)
        if p is not None:
            return p, "bazaar"
        row = self.ah_index.get(ku)
        if row is not None:
            try:
                val = float(row.get("lowest_bin") or 0)
                if val > 0:
                    return val, "ah_lowest_bin"
            except (TypeError, ValueError):
                pass
        recent = self.recent_prices.get(ku)
        if recent is not None:
            try:
                val = float(recent.get("price") or 0)
                if val > 0:
                    return val, "ah_recent_sold"
            except (TypeError, ValueError):
                pass
        return None, None

    def k(self, key: str | None) -> float | None:
        return self.price_of(key)[0]

    def cost_of(self, key: str) -> float | None:
        """要花多少金币买：价格表没有的（例如属性碎片），用集市的立即买入价。"""
        if (price := self.k(key)) is not None:
            return price
        return self.buy_now(key)

    def buy_now(self, key: str) -> float | None:
        """集市的立即买入价；集市没有这件物品时返回 None。"""
        quick = (self.products.get(key.upper()) or {}).get("quick_status") or {}
        return float(quick.get("buyPrice") or 0) or None

    def npc_price(self, item_id: str) -> float | None:
        if self.market_prices:
            return None
        meta = self.items.get((item_id or "").upper())
        if not meta:
            return None
        price = meta.get("npc_sell_price")
        try:
            return float(price) if price and float(price) > 0 else None
        except (TypeError, ValueError):
            return None

    def item_name(self, item_id: str) -> str:
        meta = self.items.get((item_id or "").upper())
        if meta and meta.get("name"):
            return str(meta["name"])
        return (item_id or "").replace("_", " ").title()

    # ---------- 单件物品估价 ----------
    def price_item(self, item: dict[str, Any], count: int = 1, stacks: int = 1) -> dict[str, Any]:
        """估价。count 是总件数，stacks 是合并了几堆：附魔等修正每堆只加一次。"""
        item_id = str(item.get("item_id") or "").upper()
        count = max(1, int(count or item.get("count") or 1))
        if item.get("is_basic"):
            return self._price_basic(item, item_id, count)
        meta = self.items.get(item_id) or {}
        pet = item.get("pet_info")
        extra = item.get("extra") or {}

        soulbound = _is_soulbound(item, meta) or (isinstance(pet, dict) and bool(pet.get("petSoulbound")))
        npc_allowed = bool(meta) and (
            meta.get("can_auction") is False
            or meta.get("can_trade") is False
            or meta.get("soulbound") is True
        )

        if item_id == "PET" and isinstance(pet, dict) and pet.get("type"):
            result = self._price_pet(pet, meta, count)
            result["soulbound"] = bool(result.get("soulbound")) or soulbound
            return result

        name = item.get("display_name") or meta.get("name") or self.item_name(item_id)
        skin_value = 0.0
        adjustments: list[dict[str, Any]] = []
        base: float | None = None
        source: str | None = None

        if item_id == "ENCHANTED_BOOK":
            ench = item.get("enchantments") or {}
            single = len(ench) == 1
            total = 0.0
            for ename, lvl in ench.items():
                p = self.k(f"ENCHANTMENT_{str(ename).upper()}_{to_int(lvl)}")
                if p:
                    total += p if single else p * APPLICATION_WORTH["enchantments"]
                    if single:
                        name = f"附魔书 · {str(ename).replace('_', ' ').title()} {to_int(lvl)}"
            if total > 0:
                base = total
                source = "enchant_book"
            else:
                p, src = self.price_of("ENCHANTED_BOOK")
                if p:
                    base, source = p, src
        else:
            base, source = self._resolve_base_price(item, meta, extra)
            if base is not None and item.get("skin"):
                skin_value = max(0.0, base - (self.k(item_id) or 0.0))  # 带皮肤的价格里，皮肤占多少
            if base is None and npc_allowed:
                npc = self.npc_price(item_id)
                if npc is not None:
                    base, source = npc, "npc"

            base, extra_adjustments = self._apply_handlers(item, meta, extra, base)
            adjustments.extend(extra_adjustments)
            if base is None and adjustments:  # 本体没有价格（例如农具），附魔等仍然值钱
                base, source = 0.0, "adjustments"

        if base is None:
            reason = (
                "缺少 SkyHelper 价格表 / Bazaar / AH 索引 / 近期成交价"
                + ("，且 NPC 售价缺失" if npc_allowed else "（可拍卖物品不使用 NPC 售价兜底）")
            )
            return {
                "ok": False,
                "item_id": item_id,
                "item_name": name,
                "count": count,
                "soulbound": soulbound,
                "reason": reason,
            }

        share = min(1.0, max(1, stacks) / count)  # 修正按堆算，换成每件平均
        adj_sum = sum(float(a["value"]) for a in adjustments) * share
        unit_price = max(0.0, float(base) + adj_sum)
        if unit_price <= 0:
            return {
                "ok": False,
                "item_id": item_id,
                "item_name": name,
                "count": count,
                "soulbound": soulbound,
                "reason": "价格计算结果为 0（缺少有效价格数据）",
            }
        return {
            "ok": True,
            "item_id": item_id,
            "item_name": name,
            "count": count,
            "base_price": float(base),
            "adjustments": adjustments,
            "unit_price": unit_price,
            "total": unit_price * count,
            "source": source,
            "soulbound": soulbound,
            "modifier": item.get("modifier"),
            "stars": to_int(item.get("upgrade_level")) or to_int(extra.get("dungeon_item_level")) or None,
            "cosmetic": unit_price if _is_cosmetic(item, meta, item_id, name) else min(unit_price, skin_value + sum(a["value"] for a in adjustments if a.get("kind") == "cosmetic") * share),
            "bound_part": sum(a["value"] for a in adjustments if a.get("bound")) * share,
            "rarity": _rarity(item, meta),
            "icon": item_id,
        }

    def _price_basic(self, item: dict[str, Any], item_id: str, count: int) -> dict[str, Any]:
        """袋子内容 / 精华 等按数量堆叠的简单物品（对齐 BasicItemNetworthCalculator）。"""
        key = str(item.get("price_key") or item_id).upper()
        p, source = self.price_of(key)
        if p is None and self.items.get(item_id, {}).get("npc_sell_price"):
            p = self.npc_price(item_id)
            source = "npc"
        name = item.get("display_name") or self.item_name(item_id)
        if p is None:
            return {
                "ok": False,
                "item_id": item_id,
                "item_name": name,
                "count": count,
                "soulbound": False,
                "reason": "SkyHelper 价格表 / Bazaar / AH 索引中无此物品价格",
            }
        return {
            "ok": True,
            "item_id": item_id,
            "item_name": name,
            "count": count,
            "base_price": p,
            "adjustments": [],
            "unit_price": p,
            "total": p * count,
            "source": source,
            "bound_part": 0.0,
            "soulbound": False,
            "modifier": None,
            "stars": None,
            "cosmetic": p if item_id.startswith("RUNE_") else 0.0,
            "rarity": _rarity(item, self.items.get(item_id) or {}),
            "icon": item_id,
        }

    def _resolve_base_price(
        self, item: dict[str, Any], meta: dict[str, Any], extra: dict[str, Any]
    ) -> tuple[float | None, str | None]:
        """对齐 SkyHelper getItemId：皮肤/符文/蛋糕/闪亮/STARRED 等变体键。"""
        iid = str(item.get("item_id") or "").upper()
        if iid == "ENCHANTED_BOOK":
            return self.price_of(iid)
        skin = item.get("skin")
        if skin:  # 皮肤变体只有在比基础价高时才采用
            skin_p, skin_src = self.price_of(f"{iid}_SKINNED_{str(skin).upper()}")
            if skin_p is not None and skin_p > (self.k(iid) or 0.0):
                return skin_p, skin_src
        runes = item.get("runes") or {}
        if iid in ("RUNE", "UNIQUE_RUNE") and runes:
            rtype, tier = next(iter(runes.items()))
            return self.price_of(f"RUNE_{str(rtype).upper()}_{tier}")
        if iid == "PARTY_HAT_SLOTH" and extra.get("party_hat_emoji"):
            p, src = self.price_of(f"{iid}_{extra['party_hat_emoji']}")
            if p is not None:
                return p, src
        variant = _variant(iid, extra)
        if variant:
            return self.price_of(variant)
        for key in ([f"{iid}_SHINY"] if extra.get("is_shiny") else []) + [iid] + ([iid[8:]] if iid.startswith("STARRED_") else []):
            p, src = self.price_of(key)
            if p is not None:
                return p, src
        return None, None

    def _apply_handlers(
        self,
        item: dict[str, Any],
        meta: dict[str, Any],
        extra: dict[str, Any],
        base: float | None,
    ) -> tuple[float | None, list[dict[str, Any]]]:
        """对齐 SkyHelper handlers：返回 (可能被覆盖的 base, 修正列表)。"""
        out: list[dict[str, Any]] = []
        iid = str(item.get("item_id") or "").upper()
        category = str(meta.get("category") or "").upper()

        def add(name: str, value: float, kind: str = "adjust", bound: bool = False) -> None:
            if value and value > 0:
                out.append({"name": name, "value": float(value), "source": "skyhelper", "kind": kind, "bound": bound})

        # ---- Midas / Crown of Avarice 覆盖基础价 ----
        if iid in MIDAS_SWORDS:
            max_bid, key = MIDAS_SWORDS[iid]
            if _num(extra.get("winning_bid")) + _num(extra.get("additional_coins")) >= max_bid:
                p = self.k(key)
                if p:
                    base = p
        if iid == "CROWN_OF_AVARICE" and _num(extra.get("collected_coins")) > 0:
            zero = self.k("CROWN_OF_AVARICE") or 0.0
            billion = self.k("CROWN_OF_AVARICE_1B") or 0.0
            if billion > 0:
                coins = min(_num(extra.get("collected_coins")), 1_000_000_000)
                base = zero + (billion - zero) * (coins / 1_000_000_000)
        if iid == "PICKONIMBUS" and base and "pickonimbus_durability" in extra:  # 用掉的耐久要扣掉
            base *= min(1.0, _num(extra["pickonimbus_durability"]) / 2000)
        if item.get("cake_years"):
            add(f"新年蛋糕 x{len(item['cake_years'])}", sum(self.k(f"NEW_YEAR_CAKE_{y}") or 0.0 for y in item["cake_years"]))

        # ---- Recombobulator ----
        rec = to_int(item.get("rarity_upgrades"))
        if rec > 0 and not extra.get("item_tier"):
            has_ench = bool(item.get("enchantments"))
            allows = (
                category in ALLOWED_RECOMBOBULATED_CATEGORIES
                or iid in ALLOWED_RECOMBOBULATED_IDS
                or bool(item.get("lore_accessory"))
            )
            if has_ench or allows:
                p = self.k("RECOMBOBULATOR_3000")
                if p:
                    add("Recombobulator 3000", p * (0.4 if iid == "BONE_BOOMERANG" else APPLICATION_WORTH["recombobulator"]))

        # ---- Potato books ----
        hpc = to_int(item.get("hot_potato_count"))
        if hpc > 0:
            hpb = min(10, hpc)
            fpb = max(0, hpc - 10)
            p = self.k("HOT_POTATO_BOOK")
            if p and hpb:
                add(f"热土豆书 x{hpb}", p * hpb * APPLICATION_WORTH["hotPotatoBook"])
            p = self.k("FUMING_POTATO_BOOK")
            if p and fpb:
                add(f"烟熏土豆书 x{fpb}", p * fpb * APPLICATION_WORTH["fumingPotatoBook"])

        # ---- Item Enchantments ----
        ench = item.get("enchantments") or {}
        if ench and iid != "ENCHANTED_BOOK":
            applied_once: set[str] = set()
            blocked = BLOCKED_ENCHANTMENTS.get(iid, [])
            for ename, lvl in ench.items():
                name_u = str(ename).upper()
                lvl_i = to_int(lvl)
                if name_u in blocked:
                    continue
                if IGNORED_ENCHANTMENTS.get(name_u) == lvl_i:
                    continue
                eff_lvl = 1 if name_u in STACKING_ENCHANTMENTS else lvl_i
                if name_u == "EFFICIENCY" and lvl_i >= 6 and iid not in IGNORE_SILEX:
                    sil_lvl = lvl_i - (6 if iid == "STONK_PICKAXE" else 5)
                    if sil_lvl > 0:
                        p = self.k("SIL_EX")
                        if p:
                            add(f"Silex x{sil_lvl}", p * sil_lvl * APPLICATION_WORTH["silex"])
                for up_item, tier, once in ENCHANTMENT_UPGRADES.get(name_u, []):
                    if lvl_i >= tier and (not once or up_item not in applied_once):
                        p = self.k(up_item)
                        if p:
                            add(up_item.replace("_", " ").title(), p * APPLICATION_WORTH["enchantmentUpgrades"])
                            if once:
                                applied_once.add(up_item)
                p = self.k(f"ENCHANTMENT_{name_u}_{eff_lvl}")
                if p:
                    worth = ENCHANTMENTS_WORTH.get(name_u, APPLICATION_WORTH["enchantments"])
                    add(f"{name_u.replace('_', ' ').title()} {eff_lvl}", p * worth)

        # ---- Gemstones & slots ----
        gems = item.get("gems") or []
        gem_slots = meta.get("gemstone_slots") or []
        if gem_slots and (gems or item.get("gem_unlocked_slots")):
            for g in gems:
                if not isinstance(g, dict):
                    continue
                q = str(g.get("quality") or "").upper()
                t = str(g.get("type") or "").upper()
                if not q or not t:
                    continue
                p = self.k(f"{q}_{t}_GEM")
                if p:
                    add(f"{q.title()} {t.title()} Gem", p * APPLICATION_WORTH["gemstone"])
            if gem_slots:
                is_divan = iid in (
                    "DIVAN_HELMET",
                    "DIVAN_CHESTPLATE",
                    "DIVAN_LEGGINGS",
                    "DIVAN_BOOTS",
                    "DIVAN_PENDANT",
                )
                is_kuudra = bool(
                    re.match(
                        r"^((HOT|FIERY|BURNING|INFERNAL)_)?(AURORA|CRIMSON|TERROR|HOLLOW|FERVOR)_(HELMET|CHESTPLATE|LEGGINGS|BOOTS)$",
                        iid,
                    )
                )
                if is_divan or is_kuudra:
                    unlocked = [str(x).upper() for x in (item.get("gem_unlocked_slots") or [g.get("slot") or "" for g in gems])]
                    remaining_slots = [s for s in gem_slots if isinstance(s, dict)]
                    for slot in gem_slots:
                        if not isinstance(slot, dict):
                            continue
                        slot_type = str(slot.get("slot_type") or "").upper()
                        costs = slot.get("costs")
                        if not costs:
                            continue
                        matched_idx = next(
                            (i for i, u in enumerate(unlocked) if u.startswith(slot_type)), None
                        )
                        if matched_idx is None:
                            continue
                        unlocked.pop(matched_idx)
                        total = 0.0
                        for cost in costs:
                            if not isinstance(cost, dict):
                                continue
                            ctype = str(cost.get("type") or "").upper()
                            if ctype == "COINS":
                                total += _num(cost.get("coins"))
                            elif ctype == "ITEM":
                                p = self.k(str(cost.get("item_id") or "").upper())
                                if p:
                                    total += p * _num(cost.get("amount"))
                        worth = APPLICATION_WORTH["gemstoneChambers"] if is_divan else APPLICATION_WORTH["gemstoneSlots"]
                        if total > 0:
                            add(f"{slot_type} 宝石孔", total * worth)
                        if remaining_slots:
                            remaining_slots = [s for s in remaining_slots if s is not slot]

        # ---- Power Ability Scroll ----
        scroll = item.get("power_ability_scroll")
        if scroll:
            p = self.k(str(scroll).upper())
            if p:
                add(f"卷轴 {scroll}", p * APPLICATION_WORTH["gemstonePowerScroll"])

        # ---- Ability Scrolls ----
        for sc in item.get("ability_scroll") or []:
            p = self.k(str(sc).upper())
            if p:
                add(f"能力卷轴 {sc}", p * APPLICATION_WORTH["abilityScroll"])

        # ---- Enrichment ----
        if item.get("enrichment"):
            p = self.k("ACCESSORY_ENRICHMENT")
            if p:
                add("饰品强化", p * APPLICATION_WORTH["enrichment"])

        # ---- Reforge ----
        modifier = str(item.get("modifier") or "").lower()
        if modifier and category != "ACCESSORY":
            stone = REFORGES.get(modifier)
            if stone:
                p = self.k(stone)
                if p:
                    add(f"重铸 {modifier}", p * APPLICATION_WORTH["reforge"])

        # ---- Stars (Master + Essence) ----
        stars = max(to_int(item.get("upgrade_level")), to_int(extra.get("dungeon_item_level")))
        ucs = meta.get("upgrade_costs")
        if stars > 5 and ucs and len(ucs) <= 5:
            for i in range(min(5, stars - 5)):
                p = self.k(MASTER_STARS[i])
                if p:
                    add(MASTER_STARS[i].replace("_", " ").title(), p * APPLICATION_WORTH["masterStar"])
        if ucs and stars > 0:
            for star_group in ucs[:stars]:
                if not isinstance(star_group, list):
                    star_group = [star_group]
                for cost in star_group:
                    if not isinstance(cost, dict):
                        continue
                    if cost.get("essence_type"):
                        p = self.k(f"ESSENCE_{str(cost['essence_type']).upper()}")
                        if p:
                            add(
                                f"{cost['essence_type']} 精华 x{to_int(cost.get('amount'))}",
                                p * _num(cost.get("amount")) * APPLICATION_WORTH["essence"],
                            )
                    elif cost.get("item_id"):
                        p = self.k(str(cost["item_id"]).upper())
                        if p:
                            add(
                                f"{str(cost['item_id']).replace('_', ' ').title()} x{to_int(cost.get('amount'))}",
                                p * _num(cost.get("amount")),
                            )

        # ---- Drill / Rod parts ----
        for val in (item.get("drill_parts") or {}).values():
            p = self.k(str(val).upper())
            if p:
                add(f"钻头配件 {val}", p * APPLICATION_WORTH["drillPart"])
        for slot, val in (item.get("rod_parts") or {}).items():
            p = self.k(str(val).upper())
            if p:
                add(f"鱼竿配件 {val}", p * APPLICATION_WORTH["rodPart"], bound=slot in (item.get("rod_parts_bound") or []))
        if extra.get("ethermerge"):
            p = self.k("ETHERWARP_CONDUIT")
            if p:
                add("Etherwarp Conduit", p * APPLICATION_WORTH["etherwarp"])

        # ---- 强化书籍与材料 ----
        simple_fields = [
            ("farming_for_dummies_count", "FARMING_FOR_DUMMIES", "farmingForDummies", "Farming for Dummies"),
            ("art_of_war_count", "THE_ART_OF_WAR", "artOfWar", "The Art of War"),
            ("jalapeno_count", "JALAPENO_BOOK", "jalapenoBook", "Jalapeno Book"),
            ("mana_disintegrator_count", "MANA_DISINTEGRATOR", "manaDisintegrator", "Mana Disintegrator"),
            ("wood_singularity_count", "WOOD_SINGULARITY", "woodSingularity", "Wood Singularity"),
            ("tuned_transmission", "TRANSMISSION_TUNER", "tunedTransmission", "Transmission Tuner"),
            ("sack_pss", "POCKET_SACK_IN_A_SACK", "pocketSackInASack", "Pocket Sack-in-a-Sack"),
            ("polarvoid", "POLARVOID_BOOK", "polarvoidBook", "Polarvoid Book"),
        ]
        for field, price_key, worth_key, label in simple_fields:
            cnt = to_int(extra.get(field))
            if cnt > 0:
                p = self.k(price_key)
                if p:
                    add(f"{label} x{cnt}", p * cnt * APPLICATION_WORTH[worth_key])
        if to_int(extra.get("divan_powder_coating")) > 0:
            p = self.k("DIVAN_POWDER_COATING")
            if p:
                add("Divan Powder Coating", p * APPLICATION_WORTH["divanPowderCoating"])
        if to_int(extra.get("artOfPeaceApplied")) > 0 or to_int(extra.get("art_of_peace")) > 0:
            cnt = max(to_int(extra.get("artOfPeaceApplied")), to_int(extra.get("art_of_peace")))
            p = self.k("THE_ART_OF_PEACE")
            if p:
                add(f"The Art of Peace x{cnt}", p * cnt * APPLICATION_WORTH["artOfPeace"])
        if to_int(extra.get("levelable_overclocks")) > 0:
            cnt = to_int(extra.get("levelable_overclocks"))
            p = self.k("OVERCLOCKER_3000")
            if p:
                add(f"Overclocker 3000 x{cnt}", p * cnt * APPLICATION_WORTH["overclocker3000"])
        if iid == "PULSE_RING" and to_int(extra.get("thunder_charge")) > 0:
            cnt = int(min(to_int(extra.get("thunder_charge")), 5_000_000) / 50_000)
            p = self.k("THUNDER_IN_A_BOTTLE")
            if p:
                add(f"Thunder in a Bottle x{cnt}", p * cnt * APPLICATION_WORTH["thunderInABottle"])

        # ---- Boosters ----
        boosters_tiers = item.get("booster_tiers") or {}
        if isinstance(boosters_tiers, dict) and boosters_tiers:
            for booster, tier in boosters_tiers.items():
                b = str(booster).upper()
                tcount = to_int(tier)
                ids = [f"{b}_BOOSTER"]
                # 数值来自存档，不能直接当次数：数字很大时会占满内存
                ids += [f"{b}_BOOSTER_{tier_name.upper()}" for tier_name in lv.PET_TIER_ORDER[1:max(1, tcount)]]
                for bid in ids:
                    p = self.k(bid)
                    if p is None and bid.endswith("_BOOSTER"):
                        p = self.k(f"{bid}_COMMON")
                    if p:
                        add(bid.replace("_", " ").title(), p * APPLICATION_WORTH["booster"])
        elif item.get("boosters"):
            for booster in item.get("boosters") or []:
                bid = f"{str(booster).upper()}_BOOSTER"
                p = self.k(bid)
                if p:
                    add(bid.replace("_", " ").title(), p * APPLICATION_WORTH["booster"])

        # ---- Dye / Rune / Soulbound Skin ----
        dye = item.get("dye_item")
        if dye:
            p = self.k(str(dye).upper())
            if p:
                add(f"染料 {dye}", p * APPLICATION_WORTH["dye"], "cosmetic")
        runes = item.get("runes") or {}
        if runes and iid not in ("RUNE", "UNIQUE_RUNE") and not iid.startswith("RUNE_"):
            rtype, rtier = next(iter(runes.items()))
            p = self.k(f"RUNE_{str(rtype).upper()}_{rtier}")
            if p:
                add(f"符文 {rtype} {rtier}", p * APPLICATION_WORTH["runes"], "cosmetic")
        skin = item.get("skin")
        if skin and str(skin).upper() not in iid and _is_soulbound(item, meta):
            p = self.k(str(skin).upper())
            if p:
                add(f"皮肤 {skin}", p * APPLICATION_WORTH["soulboundSkins"], "cosmetic")

        return base, out

    # ---------- 宠物估价 ----------
    def _price_pet(self, pet: dict[str, Any], meta: dict[str, Any], count: int) -> dict[str, Any]:
        ptype = str(pet.get("type") or "").upper()
        tier = str(pet.get("tier") or "common").lower()
        exp = _num(pet.get("exp"))
        skin = str(pet.get("skin") or "").upper()
        held = str(pet.get("heldItem") or "").strip()
        candy = to_int(pet.get("candyUsed"))

        eff_tier = lv.pet_tier(ptype, tier, held)
        lvl_info = lv.pet_level(ptype, eff_tier, exp)
        level = int(lvl_info.get("level") or 1)
        offset = lv.PET_RARITY_OFFSET.get(eff_tier, 0)
        xp_max_to_100 = float(sum(lv.PET_LEVELS[offset : offset + 99]))

        tier_u = tier.upper()
        base_pet_id = f"{tier_u}_{ptype}"
        pet_id = f"{base_pet_id}_SKINNED_{skin}" if skin else base_pet_id

        def level_base(with_skin: bool) -> float | None:
            """按等级在 1 / 100 / 200 级的价格之间换算。"""

            def price(lvl_key: str) -> float:
                keys = [f"{lvl_key}_{base_pet_id}", *([f"{lvl_key}_{pet_id}"] if skin and with_skin else [])]
                return max((v for v in map(self.k, keys) if v is not None), default=0.0)

            lvl1, lvl100, lvl200 = price("LVL_1"), price("LVL_100"), price("LVL_200")
            if level < 100 and xp_max_to_100 > 0 and lvl100 != lvl1:
                return max(0.0, (lvl100 - lvl1) / xp_max_to_100 * exp + lvl1) or None
            if 100 < level < 200 and lvl200 != lvl100:
                return max(0.0, (lvl200 - lvl100) / 100.0 * (level - 100) + lvl100) or None
            return (lvl100 if level <= 100 else lvl200 or lvl100) or None

        pet_name = f"[Lv{level}] {ptype.replace('_', ' ').title()} ({tier_u})" + (" ✦" if skin else "")

        adjustments: list[dict[str, Any]] = []
        base = level_base(True)
        source: str | None = "skyhelper_pet" if base is not None else None
        skin_value = max(0.0, base - (level_base(False) or 0.0)) if skin and base is not None else 0.0
        if base is None:
            # 兜底：旧版 AH 宠物索引 / 近期成交
            key = f"PET:{ptype}:{tier_u}:{level}"
            row = self.ah_index.get(key)
            if row is not None:
                base = float(row.get("lowest_bin") or 0) or None
                source = "ah_pet"
            if base is None:
                rec = self.recent_prices.get(key)
                if rec is not None:
                    base = float(rec.get("price") or 0) or None
                    source = "ah_recent_sold"

        if held:
            p = self.k(held)
            if p:
                adjustments.append(
                    {"name": f"宠物道具 {held}", "value": p * APPLICATION_WORTH["petItem"], "source": "skyhelper"}
                )
        if skin and ptype in SOULBOUND_PETS:
            p = self.k(f"PET_SKIN_{skin}")
            if p:
                adjustments.append(
                    {"name": f"宠物皮肤 {skin}", "value": p * APPLICATION_WORTH["soulboundPetSkins"], "source": "skyhelper", "kind": "cosmetic"}
                )
        extra_pet = pet.get("extra") if isinstance(pet.get("extra"), dict) else {}
        for mod, on in extra_pet.items():
            if str(mod).endswith("_mod") and on:
                p = self.k(str(mod)[:-4].upper())
                if p:
                    adjustments.append(
                        {"name": f"Drone Mod {str(mod)[:-4]}", "value": p * APPLICATION_WORTH["petItem"], "source": "skyhelper"}
                    )

        if base is None and adjustments:
            base, source = 0.0, "adjustments"
        if base is None:
            return {
                "ok": False,
                "item_id": "PET",
                "item_name": pet_name,
                "count": count,
                "soulbound": ptype in SOULBOUND_PETS or bool(pet.get("petSoulbound")),
                "reason": "宠物（类型/稀有度/等级）无 SkyHelper 宠物价格，也无 AH 索引/近期成交价",
            }

        if candy > 0 and ptype not in BLOCKED_CANDY_REDUCE_PETS:
            xp_less_candy = exp - candy * 1_000_000
            if xp_less_candy < xp_max_to_100:
                reduce = base * (1 - APPLICATION_WORTH["petCandy"])
                cap = 5_000_000 if level == 100 else 2_500_000
                reduce = min(reduce, cap)
                adjustments.append({"name": f"宠物糖果 x{candy}", "value": -reduce, "source": "skyhelper"})

        unit_price = max(0.0, base + sum(float(a["value"]) for a in adjustments))
        return {
            "ok": True,
            "item_id": "PET",
            "item_name": pet_name,
            "count": count,
            "base_price": float(base),
            "adjustments": adjustments,
            "unit_price": unit_price,
            "total": unit_price * count,
            "source": source,
            "soulbound": ptype in SOULBOUND_PETS or bool(pet.get("petSoulbound")),
            "modifier": None,
            "stars": None,
            "cosmetic": min(unit_price, skin_value + sum(a["value"] for a in adjustments if a.get("kind") == "cosmetic")),
            "rarity": eff_tier,
            "icon": f"PET_{ptype}",
            "pet": {"name": ptype.replace("_", " ").title(), "level": level, "held_item": held or None, "skin": bool(skin)},
        }


# ============================================================
# 容器解析
# ============================================================


def collect_items(member: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """收集成员个人容器物品，返回 [(容器类别 key, item dict)]（对齐 SkyHelper parseItems）。"""
    out: list[tuple[str, dict[str, Any]]] = []
    inv = member.get("inventory") or {}

    def append_container(cat: str, data: str | None) -> None:
        if not data:
            return
        for it in parse_container_items(data):
            if str(it.get("item_id") or "").upper() not in NON_TRADABLE_ITEMS:
                out.append((cat, it))

    append_container("armor", (inv.get("inv_armor") or {}).get("data"))
    append_container("equipment", (inv.get("equipment_contents") or {}).get("data"))
    append_container("inventory", (inv.get("inv_contents") or {}).get("data"))
    append_container("enderchest", (inv.get("ender_chest_contents") or {}).get("data"))
    append_container("personal_vault", (inv.get("personal_vault_contents") or {}).get("data"))

    bags = inv.get("bag_contents") or {}
    append_container("accessories", (bags.get("talisman_bag") or {}).get("data"))
    append_container("fishing_bag", (bags.get("fishing_bag") or {}).get("data"))
    append_container("potion_bag", (bags.get("potion_bag") or {}).get("data"))
    append_container("sacks_bag", (bags.get("sacks_bag") or {}).get("data"))
    append_container("quiver", (bags.get("quiver") or {}).get("data"))

    # 共享物品（糖果袋、嘉年华面具）由调用方加：/nw 算进个人，/coop 全队只算一次

    for bdata in (inv.get("backpack_contents") or {}).values():
        data = (bdata or {}).get("data") if isinstance(bdata, dict) else None
        append_container("storage", data)
    for bdata in (inv.get("backpack_icons") or {}).values():
        data = (bdata or {}).get("data") if isinstance(bdata, dict) else None
        append_container("storage", data)

    loadout = member.get("loadout") or {}
    for layout in (loadout.get("armor") or {}).values():
        if isinstance(layout, dict):
            for slot in layout.values():
                if isinstance(slot, dict):
                    append_container("wardrobe", slot.get("data"))
    for layout in (loadout.get("equipment") or {}).values():
        if isinstance(layout, dict):
            for slot in layout.values():
                if isinstance(slot, dict):
                    append_container("equipment", slot.get("data"))

    # 袋子内容
    sacks = inv.get("sacks_counts") or {}
    for item_id, count in sacks.items():
        cnt = to_int(count)
        if cnt > 0 and str(item_id).upper() not in NON_TRADABLE_ITEMS:
            out.append(("sacks", {"item_id": str(item_id).upper(), "count": cnt, "is_basic": True}))

    # 精华
    essence = (member.get("currencies") or {}).get("essence") or {}
    for etype, einfo in essence.items():
        amt = einfo.get("current") if isinstance(einfo, dict) else einfo
        cnt = to_int(amt)
        if cnt > 0:
            key = f"ESSENCE_{str(etype).upper()}"
            out.append(("essence", {"item_id": key, "price_key": key, "count": cnt, "is_basic": True}))

    for toolkit in ((member.get("garden_player_data") or {}).get("farming_toolkit"), (member.get("foraging") or {}).get("hunting_toolkit")):
        out.extend(("toolkit", it) for it in parse_toolkit(toolkit))

    # 宠物
    for pet in (member.get("pets_data") or {}).get("pets") or []:
        if isinstance(pet, dict):
            out.append(
                (
                    "pets",
                    {
                        "item_id": "PET",
                        "count": 1,
                        "pet_info": pet,
                        "soulbound": bool(pet.get("petSoulbound")),
                    },
                )
            )
    return out


# 影响单价、但结构较复杂的字段：任一不同就不能合并计价
_AGG_COMPLEX_FIELDS = (
    "runes",
    "gems",
    "gem_unlocked_slots",
    "ability_scroll",
    "power_ability_scroll",
    "booster_tiers",
    "boosters",
    "rod_parts",
    "rod_parts_bound",
    "drill_parts",
    "cake_years",
)


def _agg_key(item: dict[str, Any]) -> tuple:
    ench = tuple(sorted((str(k), to_int(v)) for k, v in (item.get("enchantments") or {}).items()))
    pet = item.get("pet_info") or {}
    pet_sig = (
        (
            pet.get("type"),
            pet.get("tier"),
            pet.get("exp"),
            pet.get("heldItem"),
            pet.get("skin"),
            pet.get("candyUsed"),
        )
        if pet
        else None
    )
    extra = item.get("extra") or {}
    return (
        str(item.get("item_id") or "").upper(),
        str(item.get("modifier") or ""),
        to_int(item.get("upgrade_level")),
        to_int(item.get("hot_potato_count")),
        to_int(item.get("rarity_upgrades")),
        str(item.get("skin") or ""),
        str(item.get("dye_item") or ""),
        str(item.get("enrichment") or ""),
        bool(item.get("is_basic")),
        ench,
        bool(item.get("soulbound")),
        bool(item.get("lore_soulbound")),
        pet_sig,
        tuple(sorted((k, str(v)) for k, v in extra.items())) if extra else (),
        tuple((f, str(item[f])) for f in _AGG_COMPLEX_FIELDS if item.get(f)),
    )


def _value_items(
    collected: list[tuple[str, dict[str, Any]]], pricer: PriceProvider
) -> dict[str, Any]:
    """对已收集物品估价并聚合（同一容器内相同特征物品合并）。"""
    groups: dict[tuple[str, tuple], dict[str, Any]] = {}
    for container, item in collected:
        key = (container, _agg_key(item))
        g = groups.get(key)
        if g is None:
            sample = dict(item)
            sample["count"] = int(item.get("count") or 1)
            groups[key] = {"container": container, "item": sample, "stacks": 1}
        else:
            g["stacks"] += 1
            if not item.get("is_basic"):
                g["item"]["count"] = int(g["item"].get("count") or 1) + int(item.get("count") or 1)

    tradable_total = 0.0
    soulbound_total = 0.0
    items: list[dict[str, Any]] = []
    unpriced: list[dict[str, Any]] = []
    by_container: dict[str, float] = defaultdict(float)
    by_source: dict[str, float] = defaultdict(float)
    cosmetic_total = cosmetic_soulbound = 0.0
    stacks: dict[str, int] = defaultdict(int)

    for (container, _), g in groups.items():
        item = g["item"]
        stacks[container] += g["stacks"]
        priced = pricer.price_item(item, int(item.get("count") or 1), g["stacks"])
        if priced.get("ok"):
            entry = {
                "container": CONTAINER_LABELS.get(container, container),
                "container_key": container,
                "item_id": priced["item_id"],
                "item_name": priced["item_name"],
                "count": priced["count"],
                "unit_price": priced["unit_price"],
                "total": priced["total"],
                "source": priced["source"],
                "soulbound": priced["soulbound"],
                "adjustments": priced.get("adjustments") or [],
                "modifier": priced.get("modifier"),
                "stars": priced.get("stars"),
                "base_price": priced.get("base_price"),
                "cosmetic": (priced.get("cosmetic") or 0.0) * priced["count"],
                "rarity": priced.get("rarity"),
                "icon": priced.get("icon"),
                "pet": priced.get("pet"),
            }
            cosmetic_total += entry["cosmetic"]
            cosmetic_soulbound += entry["cosmetic"] if priced["soulbound"] else 0.0
            items.append(entry)
            by_container[CONTAINER_LABELS.get(container, container)] += priced["total"]
            by_source[priced["source"]] += priced["total"]
            bound = priced["total"] if priced["soulbound"] else (priced.get("bound_part") or 0.0) * priced["count"]
            soulbound_total += bound
            tradable_total += priced["total"] - bound
        else:
            unpriced.append(
                {
                    "container": CONTAINER_LABELS.get(container, container),
                    "item_id": priced.get("item_id"),
                    "item_name": priced.get("item_name"),
                    "count": priced.get("count"),
                    "soulbound": bool(priced.get("soulbound")),
                    "reason": priced.get("reason"),
                }
            )

    items.sort(key=lambda x: -x["total"])
    unpriced.sort(key=lambda x: (not x["soulbound"], -(x.get("count") or 0)))
    return {
        "tradable_total": tradable_total,
        "soulbound_total": soulbound_total,
        "cosmetic_total": cosmetic_total,
        "cosmetic_soulbound": cosmetic_soulbound,
        "stacks": dict(stacks),
        "items": items,
        "unpriced": unpriced,
        "by_container": dict(by_container),
        "by_source": dict(by_source),
    }


def _value_member(
    member: dict[str, Any],
    pricer: PriceProvider,
    extra_items: list[tuple[str, dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """计算单个成员资产（个人容器 + purse + 宠物 [+ 博物馆]）。"""
    collected = collect_items(member)
    if extra_items:
        collected += extra_items
    res = _value_items(collected, pricer)

    purse = (member.get("currencies") or {}).get("coin_purse")
    purse_val = _num(purse)
    personal_bank = _num((member.get("profile") or {}).get("bank_account"))
    has_member_data = bool(member) and bool(
        member.get("inventory") or member.get("currencies") or member.get("pets_data")
    )
    return {
        "available": has_member_data,
        "closed": not member.get("inventory"),  # 没有开放物品栏 API，结果不完整
        "tradable_total": res["tradable_total"],
        "soulbound_total": res["soulbound_total"],
        "coin_purse": purse_val,
        "personal_bank": personal_bank,
        "cosmetic_total": res["cosmetic_total"],
        "cosmetic_soulbound": res["cosmetic_soulbound"],
        "stacks": res["stacks"],
        "total": res["tradable_total"] + res["soulbound_total"] + purse_val + personal_bank,
        "items": res["items"],
        "unpriced": res["unpriced"],
        "by_container": res["by_container"],
        "by_source": res["by_source"],
    }


def _shared_items(members: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    seen: set[str] = set()
    out: list[tuple[str, dict[str, Any]]] = []
    for member in members:
        shared = member.get("shared_inventory") if isinstance(member, dict) else None
        for cname, cdata in (shared or {}).items():
            for it in parse_container_items(cdata.get("data") if isinstance(cdata, dict) else None):
                iid, uid = str(it.get("item_id") or "").upper(), it.get("uuid")
                if not iid or iid in NON_TRADABLE_ITEMS or (uid and uid in seen):
                    continue
                if uid:
                    seen.add(uid)
                out.append((str(cname).replace("_contents", ""), it))
    return out


def _value_shared(members: list[dict[str, Any]], pricer: PriceProvider) -> dict[str, Any]:
    """汇总 Coop 共享资产（shared_inventory），按物品 uuid 去重，仅计一次。"""
    collected = _shared_items(members)
    res = _value_items(collected, pricer)
    return {
        "tradable_total": res["tradable_total"],
        "soulbound_total": res["soulbound_total"],
        "total": res["tradable_total"] + res["soulbound_total"],
        "items": res["items"],
        "unpriced": res["unpriced"],
    }


def _price_meta(pricer: PriceProvider, ah_stats: dict[str, Any] | None = None) -> dict[str, Any]:
    recent_latest = max(
        (r.get("sold_at") for r in pricer.recent_prices.values() if r.get("sold_at")),
        default=None,
    )
    return {
        "bazaar_last_updated": pricer.bazaar_last_updated,
        "ah_index_items": len(pricer.ah_index),
        "ah_index_updated": (ah_stats or {}).get("latest_update"),
        "recent_sold_count": len(pricer.recent_prices),
        "recent_sold_latest": recent_latest,
        "items_db_count": len(pricer.items),
        "market_price_count": len(pricer.market_prices),
    }


def _museum_mark(items: list[Any]) -> list[tuple[str, dict[str, Any]]]:
    """博物馆物品统一标记为灵魂绑定（兼容 get_museum_items_for_profile 的 (label, item) 结构）。"""
    out: list[tuple[str, dict[str, Any]]] = []
    for entry in items:
        if isinstance(entry, tuple) and len(entry) == 2 and isinstance(entry[1], dict):
            it = entry[1]
        elif isinstance(entry, dict):
            it = entry
        else:
            continue
        if not it.get("item_id"):
            continue
        copy = dict(it)
        copy["donated_museum"] = True
        copy["soulbound"] = True
        out.append(("museum", copy))
    return out


def compute_personal(
    profile: dict[str, Any],
    uuid: str,
    pricer: PriceProvider,
    ah_stats: dict[str, Any] | None = None,
    museum_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """纯计算：根据给定 profile 与价格源计算某成员的个人 Networth。"""
    member = _member_for(profile, uuid)
    if member is None:
        raise APINotFoundError("该成员不在此 Profile 中")
    extra = _shared_items([member]) + (_museum_mark(museum_items) if museum_items else [])
    res = _value_member(member, pricer, extra)
    bank = (profile.get("banking") or {}).get("balance")
    try:
        bank_val = float(bank) if bank is not None else None
    except (TypeError, ValueError):
        bank_val = None
    result = {
        "uuid": uuid.replace("-", ""),
        "profile_id": profile.get("profile_id"),
        "profile_name": profile.get("cute_name"),
        "selected": bool(profile.get("selected")),
        "game_mode": profile.get("game_mode") or "normal",
        **res,
        "sb_level": lv.skyblock_level((member.get("leveling") or {}).get("experience"))["level"],
        "symbol": (member.get("leveling") or {}).get("selected_symbol"),
        "bank_balance": bank_val,
        "price_meta": _price_meta(pricer, ah_stats),
        "updated_at": utcnow().isoformat(),
    }
    return result


def compute_coop(
    profile: dict[str, Any],
    pricer: PriceProvider,
    ah_stats: dict[str, Any] | None = None,
    museum_items_by_uuid: dict[str, list[dict[str, Any]]] | None = None,
    member_names: dict[str, str] | None = None,
    former: bool = False,
) -> dict[str, Any]:
    """纯计算：Coop 总资产 = 现有成员个人资产 + 共享资产(去重) + Coop Bank。

    former=True 时改成只算已经退出、或没有接受邀请的人。
    """
    members = {k: m for k, m in (profile.get("members") or {}).items() if in_coop(m) != former}
    per_member: list[dict[str, Any]] = []
    missing: list[str] = []
    member_objs: list[dict[str, Any]] = []
    museum_map = museum_items_by_uuid or {}
    names_map = member_names or {}

    for mkey, mdata in members.items():
        mkey_clean = str(mkey).replace("-", "").lower()
        member_name = str(names_map.get(mkey_clean) or names_map.get(str(mkey)) or "")
        data = mdata if isinstance(mdata, dict) else {}
        member_objs.append(data)
        mu = museum_map.get(mkey_clean) or museum_map.get(str(mkey))
        extra = _museum_mark(mu) if mu else None
        res = _value_member(data, pricer, extra)
        entry = {
            "uuid": mkey_clean,
            "uuid_short": mkey_clean[:8],
            "name": member_name,
            "player_name": member_name,
            "display_name": member_name or (mkey_clean[:8] + "…"),
            "left_at": left_at(data),
            "invited": invited(data),
            "available": res["available"],
            "closed": res["closed"],
            "total": res["total"],
            "tradable_total": res["tradable_total"],
            "soulbound_total": res["soulbound_total"],
            "coin_purse": res["coin_purse"],
            "personal_bank": res["personal_bank"],
            "cosmetic_total": res["cosmetic_total"],
            "cosmetic_soulbound": res["cosmetic_soulbound"],
            "sb_level": lv.skyblock_level((data.get("leveling") or {}).get("experience"))["level"],
            "symbol": (data.get("leveling") or {}).get("selected_symbol"),
            "asset_total": res["total"] - res["coin_purse"],
            "items": res["items"],
            "unpriced": res["unpriced"],
            "by_container": res["by_container"],
            "by_source": res["by_source"],
        }
        if not res["available"]:
            missing.append(mkey_clean)
        per_member.append(entry)

    shared = _value_shared(member_objs, pricer)
    bank_raw = (profile.get("banking") or {}).get("balance")
    try:
        bank = float(bank_raw) if bank_raw is not None else None  # None 是读不到，不是 0
    except (TypeError, ValueError):
        bank = None

    members_total = sum(m["total"] for m in per_member)
    shared_total = shared["total"]
    coop_total = members_total + shared_total + (bank or 0)

    for m in per_member:
        m["share_pct"] = round((m["total"] / coop_total * 100.0), 2) if coop_total > 0 else 0.0
    per_member.sort(key=lambda x: -x["total"])
    for m in per_member:
        m["top_items"] = m["items"][:15]
        m["unpriced_count"] = len(m["unpriced"])
        m.pop("items", None)
        m.pop("unpriced", None)

    return {
        "profile_id": profile.get("profile_id"),
        "profile_name": profile.get("cute_name"),
        "selected": bool(profile.get("selected")),
        "game_mode": profile.get("game_mode") or "normal",
        "members": per_member,
        "member_count": len(per_member),
        "available_members": len(per_member) - len(missing),
        "missing_members": missing,
        "members_total": members_total,
        "shared_total": shared_total,
        "shared": shared,
        "bank": bank,
        "coop_total": coop_total,
        "share_of_shared_pct": round(shared_total / coop_total * 100.0, 2) if coop_total > 0 else 0.0,
        "bank_share_pct": round((bank or 0) / coop_total * 100.0, 2) if coop_total > 0 else 0.0,
        "price_meta": _price_meta(pricer, ah_stats),
        "updated_at": utcnow().isoformat(),
    }


# ============================================================
# 异步入口：加载数据 / 保存历史
# ============================================================


async def build_pricer(with_items_sync: bool = True) -> PriceProvider:
    """组装价格源：SkyHelper 价格表 + Bazaar + 本地 AH 索引 + 物品库（失败降级不阻塞）。"""
    market_prices: dict[str, float] = {}
    try:
        market_prices = await market_price_svc.get_skyhelper_prices()
    except Exception as e:  # noqa: BLE001
        logger.warning("networth_market_prices_unavailable", error=repr(e))
    products: dict[str, Any] = {}
    last_updated = None
    try:
        bz = await bazaar_svc.get_bazaar_all()
        products = bz.get("products") or {}
        last_updated = bz.get("last_updated")
    except Exception as e:  # noqa: BLE001
        logger.warning("networth_bazaar_unavailable", error=repr(e))
    try:
        ah_index = await auction_svc.get_price_index()
    except Exception as e:  # noqa: BLE001
        logger.warning("networth_ah_index_unavailable", error=repr(e))
        ah_index = {}
    recent_prices: dict[str, dict[str, Any]] = {}
    try:
        recent_prices = await auction_svc.get_recent_prices()
    except Exception as e:  # noqa: BLE001
        logger.warning("networth_recent_prices_unavailable", error=repr(e))
    item_meta: dict[str, dict[str, Any]] = {}
    if with_items_sync:
        try:
            item_meta = await item_db.get_items_map(sync_if_empty=True)
        except Exception as e:  # noqa: BLE001
            logger.warning("networth_items_unavailable", error=repr(e))
    return PriceProvider(
        products,
        ah_index,
        item_meta,
        bazaar_last_updated=last_updated,
        recent_prices=recent_prices,
        market_prices=market_prices,
    )


async def _load_museum_safe(profile_id: str | None) -> dict[str, list[dict[str, Any]]]:
    if not profile_id or not getattr(settings, "networth_include_museum", True):
        return {}
    try:
        return await get_museum_items_for_profile(str(profile_id))
    except Exception as e:  # noqa: BLE001
        logger.warning("networth_museum_unavailable", error=repr(e))
        return {}


async def _save_personal_history(result: dict[str, Any]) -> None:
    """只存总数。物品明细没有功能会读取，不写进数据库。"""
    try:
        async with db.async_session_factory() as session:
            latest = (
                await session.execute(
                    select(NetworthHistory)
                    .where(
                        NetworthHistory.uuid == result["uuid"],
                        NetworthHistory.profile_id == str(result.get("profile_id") or ""),
                    )
                    .order_by(NetworthHistory.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            now = utcnow()
            if latest is not None and settings.snapshot_min_interval > 0:
                if 0 <= (now - latest.created_at).total_seconds() < settings.snapshot_min_interval:
                    return
            session.add(
                NetworthHistory(
                    uuid=result["uuid"],
                    profile_id=str(result.get("profile_id") or ""),
                    profile_name=str(result.get("profile_name") or ""),
                    total=float(result["total"]),
                    tradable_total=float(result["tradable_total"]),
                    soulbound_total=float(result["soulbound_total"]),
                    coin_purse=float(result["coin_purse"]),
                    unpriced_count=len(result["unpriced"]),
                    created_at=now,
                )
            )
            await session.commit()
    except Exception as e:  # noqa: BLE001
        logger.warning("networth_history_save_failed", error=repr(e))


async def _save_coop_history(result: dict[str, Any]) -> None:
    try:
        async with db.async_session_factory() as session:
            latest = (
                await session.execute(
                    select(CoopNetworthHistory)
                    .where(CoopNetworthHistory.profile_id == str(result.get("profile_id") or ""))
                    .order_by(CoopNetworthHistory.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            now = utcnow()
            if latest is not None and settings.snapshot_min_interval > 0:
                if 0 <= (now - latest.created_at).total_seconds() < settings.snapshot_min_interval:
                    return
            session.add(
                CoopNetworthHistory(
                    profile_id=str(result.get("profile_id") or ""),
                    profile_name=str(result.get("profile_name") or ""),
                    coop_total=float(result["coop_total"]),
                    members_total=float(result["members_total"]),
                    shared_total=float(result["shared_total"]),
                    bank=float(result["bank"] or 0),
                    member_count=int(result["member_count"]),
                    missing_members=",".join(result["missing_members"]),
                    created_at=now,
                )
            )
            await session.commit()
    except Exception as e:  # noqa: BLE001
        logger.warning("coop_history_save_failed", error=repr(e))


async def calculate_personal_networth(
    uuid: str,
    profile_name: str | None = None,
    *,
    profiles: list[dict[str, Any]] | None = None,
    pricer: PriceProvider | None = None,
    save_history: bool = True,
    refresh: bool = False,
    include_museum: bool | None = None,
) -> dict[str, Any]:
    """计算个人 Networth（默认使用缓存的 Profile 与本地价格数据；博物馆 24h 缓存）。"""
    if profiles is None:
        profiles = await get_profiles(uuid, force=refresh)
    profile, member = find_profile(profiles, uuid, profile_name)
    if member is None:
        raise APINotFoundError("该玩家不在此 Profile 中")
    if pricer is None:
        pricer = await build_pricer()
    ah_stats = await auction_svc.get_index_stats()
    museum_items = None
    want_museum = include_museum if include_museum is not None else getattr(
        settings, "networth_include_museum", True
    )
    if want_museum:
        mu_map = await _load_museum_safe(profile.get("profile_id"))
        clean_uuid = uuid.replace("-", "").lower()
        museum_items = mu_map.get(clean_uuid)
    result = await run_cpu(
        compute_personal, profile, uuid, pricer, ah_stats, museum_items=museum_items
    )
    if save_history:
        await _save_personal_history(result)
    return result


async def calculate_coop_networth(
    uuid: str,
    profile_name: str | None = None,
    *,
    profiles: list[dict[str, Any]] | None = None,
    pricer: PriceProvider | None = None,
    save_history: bool = True,
    refresh: bool = False,
    former: bool = False,
) -> dict[str, Any]:
    """计算 Coop 存档总 Networth（严格拆分成员个人 / 共享资产 / Coop Bank）。former=True 只看以前的成员，不存历史。"""
    if profiles is None:
        profiles = await get_profiles(uuid, force=refresh)
    profile, member = find_profile(profiles, uuid, profile_name)
    if member is None:
        raise APINotFoundError("该玩家不在此 Profile 中")
    if pricer is None:
        pricer = await build_pricer()
    ah_stats = await auction_svc.get_index_stats()
    museum_map: dict[str, list[dict[str, Any]]] = {}
    if getattr(settings, "networth_include_museum", True):
        museum_map = await _load_museum_safe(profile.get("profile_id"))
    # 解析成员真实游戏 ID（Mojang 当前名称，带缓存；失败时回退 UUID 前缀，不阻塞计算）
    member_names: dict[str, str] = {}
    try:
        member_names = await asyncio.wait_for(
            resolve_uuids_to_names([k for k, m in (profile.get("members") or {}).items() if in_coop(m) != former]), timeout=8.0
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("coop_member_name_resolve_failed", error=repr(e))
    result = await run_cpu(
        compute_coop,
        profile,
        pricer,
        ah_stats,
        museum_items_by_uuid=museum_map,
        member_names=member_names,
        former=former,
    )
    if save_history and not former:
        await _save_coop_history(result)
    return result

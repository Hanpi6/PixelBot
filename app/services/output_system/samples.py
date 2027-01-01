"""回复文案和卡片预览用的示例数据（不是真实玩家的数据）。等级由正式的计算方法得出，资料表更新后示例也会跟着变。"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

from app.gamedata import load
from app.services.skyblock import leveling as lv
from app.services.skyblock import accessories, boards, calendar, extras, sbxp, storage, trees, xpsteps

M, B = 1_000_000, 1_000_000_000


def _skills() -> list[dict[str, Any]]:
    xp = {
        "COMBAT": 387.8 * M, "MINING": 214.2 * M, "FARMING": 155.2 * M, "ENCHANTING": 131.4 * M, "TAMING": 119.6 * M, "FORAGING": 88.1 * M, "FISHING": 41.7 * M,
        "ALCHEMY": 62.3 * M, "CARPENTRY": 58.9 * M, "HUNTING": 6.4 * M, "RUNECRAFTING": 61_000, "SOCIAL": 71_000,
    }  # fmt: skip
    table = load("skills")["skills"]
    rows = [{**lv.skill_level(f"SKILL_{k}", v, {"SKILL_FORAGING_extra_level_cap": 3, "SKILL_FARMING_extra_level_cap": 10, "SKILL_TAMING_extra_level_cap": 10}), "icon": table[f"SKILL_{k}"]["icon"]} for k, v in xp.items()]
    return sorted(rows, key=lambda s: (s["level"], s["progress"]), reverse=True)


def _slayers() -> list[dict[str, Any]]:
    data = {
        "zombie": (1_000_755, [1, 1, 1, 226, 474]), "spider": (1_003_505, [1, 1, 1, 168, 490]), "wolf": (1_036_058, [1, 1, 1, 1350, 23]),
        "enderman": (1_000_894, [2, 1, 1, 1156]), "blaze": (402_007, [1, 1, 1, 657]), "vampire": (3_170, [9, 2, 4, 22, 1]),
    }  # fmt: skip
    out = []
    for boss, (xp, kills) in data.items():
        info = lv.SLAYERS[boss]
        out.append({**lv.slayer_level(boss, xp), "name": f"{info['name']} {info['en']}", "icon": info["icon"], "kills": sum(kills), "tiers": [{"tier": i, "kills": n} for i, n in enumerate(kills, 1)]})
    return out


SKILLS = _skills()
SLAYERS = _slayers()
BONUSES = [
    {"name": load("game")["stats"][k][0], "value": v, "color": load("game")["stats"][k][1]}
    for k, v in lv.slayer_rewards({"zombie": 9, "spider": 9, "wolf": 9, "enderman": 9, "blaze": 8, "vampire": 5}).items()
]

PETS = [
    {"name": n, "icon": f"PET_{n.upper().replace(' ', '_')}", "level": level, "max_level": m, "progress": 100 if level == m else 40, "tier": t, "tier_name": z, "held_item": i, "held_icon": i.upper().replace(" ", "_") or None, "active": k == 0, "xp": x, "xp_to_next": 0 if level == m else 1_284_300, "candy": c}
    for k, (n, level, m, t, z, i, x, c) in enumerate([
        ("Golden Dragon", 200, 200, "legendary", "传说", "Hephaestus Remedies", 231.4 * M, 0), ("Jade Dragon", 200, 200, "legendary", "传说", "Epic Foraging Growth Boost", 210.4 * M, 10), ("Ender Dragon", 100, 100, "legendary", "传说", "Gold Claws", 25.4 * M, 0),
        ("Black Cat", 100, 100, "mythic", "神话", "Minos Relic", 31.2 * M, 3), ("Scatha", 81, 100, "rare", "稀有", "", 4.1 * M, 0), ("Baby Yeti", 76, 100, "epic", "史诗", "Washed Up Souvenir", 6.2 * M, 10),
    ])
]  # fmt: skip


def _dungeon() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    full, at47 = sum(lv.DUNGEON_XP_INC), sum(lv.DUNGEON_XP_INC[:47])
    xp = {"healer": full + 127.68 * M, "mage": at47 + 1.16 * M, "berserk": at47 + 69.41 * M, "archer": full + 30.12 * M, "tank": at47 + 21.72 * M}
    classes = [{**lv.dungeon_level(xp[k]), "name": v["name"], "short": v["name"].split(" ")[0], "icon": v["icon"], "key": k, "selected": k == "archer"} for k, v in load("dungeons")["classes"].items()]
    return {**lv.dungeon_level(at47 + 60.2 * M), "name": "地牢 Catacombs", "icon": "PET_SKELETON"}, classes


CATACOMBS, CLASSES = _dungeon()
RTCA = {
    "target": 50, "closed": False,
    "plans": [{"floor": "M7", "total": 1208, "xp_per_run": 420_000, "per_class": [{"name": c["short"], "runs": n} for c, n in zip(CLASSES, (0, 497, 280, 0, 431))]}],
    "boosts": [
        {"name": "Hecatomb", "level": 10, "max": 10, "bonus": 0.04}, {"name": "Scarf's Grimoire", "level": None, "max": None, "bonus": 0.06},
        {"name": "Graduate 碎片", "level": 10, "max": 10, "bonus": 0.2}, {"name": "职业精粹", "level": None, "max": None, "bonus": 0.1, "bonus_min": 0.1, "bonus_max": 0.1},
    ],
    "cata": {
        "left": sum(lv.DUNGEON_XP_INC) - CATACOMBS["xp"], "runs": [{"floor": "F7", "total": 5254, "xp_per_run": 48_440}, {"floor": "M7", "total": 491, "xp_per_run": 519_000}],
        "boosts": [{"name": "专家戒指", "level": None, "max": None, "bonus": 0.1}, {"name": "Hecatomb", "level": 10, "max": 10, "bonus": 0.02}, {"name": "Explorer 碎片", "level": 5, "max": 10, "bonus": 0.05}],
    },
}  # fmt: skip


_ETC = [("入口", 55, 75, 5), ("F1", 110, 75, 1), ("F2", 220, 75, 1), ("F3", 560, 75, 2), ("F4", 1420, 75, 19), ("F5", 2400, 75, 46), ("F6", 4880, 50, 92), ("F7", 28000, 25, 291), ("M1", 15000, 25, 1), ("M2", 20000, 25, 1), ("M3", 35000, 25, 4), ("M4", 55000, 25, 40), ("M5", 70000, 25, 101), ("M6", 100000, 25, 151), ("M7", 300000, 25, 2266)]
_ETC_LEFT = sum(lv.DUNGEON_XP_INC) - CATACOMBS["xp"]
_RATE = lambda cap: 1.12 + cap * 0.0244  # noqa: E731
ETC = {
    "target": 50, "xp": CATACOMBS["xp"], "goal": sum(lv.DUNGEON_XP_INC), "left": _ETC_LEFT, "level": 47, "progress": CATACOMBS["overflow_progress"], "mayor_known": True, "closed": False,
    "boosts": [*RTCA["cata"]["boosts"], {"name": "手动填写", "level": None, "max": None, "bonus": 0.3}],
    "to_floors": [{"name": n, "completions": done, "xp_per_run": round(base * _RATE(cap) * 1.3), "total": int(_ETC_LEFT / (base * _RATE(cap) * 1.3)) + 1, "days": int(_ETC_LEFT / (base * (_RATE(cap) + 0.4) * 1.3) / 5) + 1} for n, base, cap, done in _ETC],
}  # fmt: skip


RECENT = {"source": "runs", "total": 20, "today": 3, "last": "2026-12-27 13:12:26", "reset": "08:00:00（UTC+8）", "floors": [{"name": "M7", "runs": 14}, {"name": "M6", "runs": 4}, {"name": "F7", "runs": 2}]}


def _floors(prefix: str, rows: list[tuple]) -> list[dict[str, Any]]:
    return [{"name": f"{prefix}{n}" if n else "入口", "completions": c, "best_score": s, "fastest": a, "fastest_s": b, "fastest_s_plus": d} for n, c, s, a, b, d in rows]


FLOORS = _floors("F", [(0, 5, None, "1:10", "", ""), (4, 19, 300, "4:40", "5:54", "4:40"), (5, 46, 304, "3:40", "4:52", "3:40"), (6, 92, 301, "3:09", "4:26", "3:09"), (7, 291, 317, "4:41", "4:56", "4:41")])
MASTER = _floors("M", [(4, 40, 303, "2:41", "3:51", "2:41"), (5, 101, 305, "1:49", "3:09", "1:49"), (6, 151, 305, "2:39", "2:58", "2:39"), (7, 2266, 317, "4:49", "5:18", "4:49")])


def item(name: str, icon: str, rarity: str, total: float, stars: int = 0, count: int = 1, soulbound: bool = False, pet: int | None = None, held: str = "") -> dict[str, Any]:
    return {
        "name": name, "icon": icon, "rarity": rarity, "count": count, "stars": stars, "soulbound": soulbound, "pet_level": pet, "held_item": held, "has_skin": False,
        "total": total, "source_label": "SkyHelper 价格表",
    }  # fmt: skip


def _group(name: str, total: float, count: int, items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"name": name, "total": total, "count": count, "top": items, "more": max(0, count - len(items))}


GROUPS = [
    _group("盔甲与装备", 10.8 * B, 112, [
        item("Ancient Crown of Avarice", "CROWN_OF_AVARICE", "mythic", 1.17 * B), item("Ancient Infernal Crimson Chestplate", "INFERNAL_CRIMSON_CHESTPLATE", "mythic", 594.68 * M),
        item("Ancient Infernal Crimson Leggings", "INFERNAL_CRIMSON_LEGGINGS", "mythic", 589.23 * M), item("Ancient Infernal Crimson Boots", "INFERNAL_CRIMSON_BOOTS", "mythic", 563.94 * M),
        item("Shiny Ancient Storm's Boots", "WISE_WITHER_BOOTS", "mythic", 461.63 * M, 10), item("Shiny Ancient Storm's Chestplate", "WISE_WITHER_CHESTPLATE", "mythic", 363.85 * M, 10),
    ]),
    _group("物品", 14.96 * B, 808, [
        item("Heroic Hyperion", "HYPERION", "mythic", 1.06 * B, 5), item("Withered Dark Claymore", "DARK_CLAYMORE", "mythic", 1.06 * B, 10), item("Wither Shield", "WITHER_SHIELD_SCROLL", "epic", 1.05 * B, 0, 6),
        item("Auspicious Titanium Drill DR-X655", "TITANIUM_DRILL_4", "mythic", 912.93 * M, 0, 1, True), item("Spiritual Terminator", "TERMINATOR", "mythic", 818.77 * M, 7),
        item("Fabled Daedalus Blade", "DAEDALUS_AXE", "mythic", 567.42 * M), item("Spring Boots", "SPRING_BOOTS", "rare", 420 * M),
    ]),
    _group("宠物", 5.35 * B, 82, [
        item("Golden Dragon", "PET_GOLDEN_DRAGON", "legendary", 882.5 * M, pet=200, held="Hephaestus Remedies"), item("Jade Dragon", "PET_JADE_DRAGON", "legendary", 684.14 * M, pet=200, held="Epic Foraging Growth Boost"),
        item("Rose Dragon", "PET_ROSE_DRAGON", "legendary", 593.74 * M, pet=200, held="Poignant Lucky Clover"), item("Ender Dragon", "PET_ENDER_DRAGON", "legendary", 421.1 * M, pet=100, held="Gold Claws"),
    ]),
    _group("护符", 9.62 * B, 157, [
        item("Bingo Relic", "BINGO_RELIC", "legendary", 1.59 * B), item("Hegemony Artifact", "HEGEMONY_ARTIFACT", "mythic", 778.95 * M), item("Master Skull - Tier 7", "MASTER_SKULL_TIER_7", "mythic", 560.95 * M), item("Pandora's Box", "PANDORAS_BOX", "mythic", 501.95 * M),
    ]),
    _group("博物馆", 428.38 * M, 408, [item("Gilded Midas Staff", "MIDAS_STAFF", "legendary", 38.09 * M, 0, 1, True), item("Tormentor", "TORMENTOR", "legendary", 25 * M, 0, 1, True), item("Hellstorm Wand", "HELLSTORM_STAFF", "epic", 20 * M, 0, 1, True)]),
    _group("袋子", 96.2 * M, 214, [item("Enchanted Diamond Block", "ENCHANTED_DIAMOND_BLOCK", "rare", 31.4 * M, 0, 196), item("Flawless Ruby Gemstone", "FLAWLESS_RUBY_GEM", "epic", 12.2 * M, 0, 9)]),
    _group("装饰品", 4.15 * B, 57, [item("Necron Dye", "DYE_NECRON", "epic", 1.21 * B), item("Golden Dragon", "PET_GOLDEN_DRAGON", "legendary", 640 * M, pet=200, held="Hephaestus Remedies"), item("Grand Searing Rune III", "UNIQUE_RUNE", "legendary", 380 * M)]),
]  # fmt: skip
ITEMS = [{**i, "index": n} for n, i in enumerate(sorted((i for g in GROUPS[:-1] for i in g["top"]), key=lambda i: -i["total"]), 1)]

GEAR = [{"name": n, "icon": i, "rarity": "mythic"} for n, i in (
    ("Ancient Crown of Avarice", "CROWN_OF_AVARICE"), ("Ancient Infernal Crimson Chestplate", "INFERNAL_CRIMSON_CHESTPLATE"), ("Ancient Infernal Crimson Leggings", "INFERNAL_CRIMSON_LEGGINGS"), ("Ancient Infernal Crimson Boots", "INFERNAL_CRIMSON_BOOTS"),
    ("Molten Necklace", "MOLTEN_NECKLACE"), ("Molten Cloak", "MOLTEN_CLOAK"), ("Molten Belt", "MOLTEN_BELT"), ("Gauntlet of Contagion", "GAUNTLET_OF_CONTAGION"),
)]  # fmt: skip
NEXT_UP = [
    {"name": "狂战士 Berserk", "icon": "DARK_CLAYMORE", "level": 47, "next": 48, "left": 5_590_000, "progress": 92.5},
    {"name": "钓鱼 Fishing", "icon": "FISHING_ROD", "level": 45, "next": 46, "left": 1_020_000, "progress": 64.8},
    {"name": "烈焰人 Inferno Demonlord", "icon": "DERELICT_ASHE", "level": 8, "next": 9, "left": 597_993, "progress": 40.2},
]  # fmt: skip


def rank(text: str, color: str, plus: str = "", plus_color: str = "") -> dict[str, Any]:
    return {"text": text, "color": color, **({"plus": plus, "plus_color": plus_color} if plus else {})}


MEMBERS = [
    {
        "index": i, "uuid": f"{i:032x}", "name": n, "rank": r, "rank_text": f"[{r['text']}{r.get('plus', '')}]" if r else "", "sb_level": level, "total": t, "cosmetic": t * 1.09, "unbound": t * 0.92,
        "share_pct": p, "coin_purse": c, "personal_bank": 0, "available": True, "closed": False, "top_items": [], "online": i == 1, "seen": ("在线", "最后上线 2026-12-26 23:58:26", "最后上线 2026-12-19 08:12:26", "上线时间未公开")[i - 1],
    }
    for i, (n, r, level, t, p, c) in enumerate([
        ("Steve", rank("MVP", "gold", "++", "black"), 564, 42.6 * B, 66.7, 382 * M), ("XiaoMai", rank("MVP", "aqua", "+", "dark_green"), 412, 11.2 * B, 17.5, 12 * M),
        ("Dream_Fox", rank("VIP", "green", "+", "gold"), 268, 5.1 * B, 8.0, 0.9 * M), ("lucky_melon", None, 97, 240 * M, 0.4, 0.2 * M),
    ], 1)
]  # fmt: skip


MEMBERS_LEFT = [
    {**{k: m[k] for k in ("uuid", "name", "rank", "rank_text", "sb_level", "coin_purse", "available")}, "index": i, "total": t, "left": left}
    for i, (m, t, left) in enumerate(((MEMBERS[2], 812 * M, "2026-08-14 21:06:33 退出"), (MEMBERS[3], 3.2 * M, "2025-11-02 09:47:51 退出")), 1)
]


def _flips() -> list[dict[str, Any]]:
    data = [
        ("Enchanted Diamond", "ENCHANTED_DIAMOND", 1240, 1310, 5.44 * M, 17.6 * M), ("Booster Cookie", "BOOSTER_COOKIE", 11.9 * M, 12.6 * M, 41_200, 38_900),
        ("Recombobulator 3000", "RECOMBOBULATOR_3000", 6.42 * M, 6.71 * M, 88_400, 91_000), ("Enchanted Lava Bucket", "ENCHANTED_LAVA_BUCKET", 184_000, 199_500, 61_000, 54_300),
        ("Fine Jasper Gemstone", "FINE_JASPER_GEM", 23_150, 25_900, 1.2 * M, 1.4 * M), ("Superior Dragon Fragment", "SUPERIOR_FRAGMENT", 38_200, 41_050, 214_000, 230_500),
        ("Essence Wither", "ESSENCE_WITHER", 3_905, 4_120, 12.1 * M, 14.8 * M), ("Summoning Eye", "SUMMONING_EYE", 812_000, 861_000, 51_200, 49_800),
    ]  # fmt: skip
    return [
        {
            "index": i, "item_name": n, "product_id": k, "sell_price": bid, "buy_price": ask, "order_book_profit_per_unit": ask * 0.9875 - bid, "flip_profit_margin_pct": (ask * 0.9875 - bid) / bid * 100,
            "weekly_volume": vb + vs, "capacity_per_hour": (vb + vs) / 168, "has_budget": False, "budget_qty": None, "budget_profit": None, "sell_1d": bid * 0.992, "buy_1d": ask * 1.004, "sell_7d": bid * 1.021, "buy_7d": ask * 1.018,
            "buy_volume_1d": vb / 6.6, "sell_volume_1d": vs / 7.3, "buy_volume_7d": vb, "sell_volume_7d": vs,
        }
        for i, (n, k, bid, ask, vb, vs) in enumerate(data, 1)
    ]  # fmt: skip


FLIPS = _flips()


def _exp() -> dict[str, Any]:
    share = {"attributes": 0.41, "bestiary": 0.62, "museum": 0.55, "powder": 0.71, "accessories": 0.86, "collections": 0.93, "minions": 0.88, "skills": 0.97, "crop_milestones": 0.34, "abiphone": 0.6, "essence_safari": 0.2}
    unknown = {"seasoning", "mob_types", "ship", "hootie", "starlyn", "beacon"}
    data = sbxp.progress({})
    for c in data["categories"]:
        for i, t in enumerate(c["tasks"]):
            t["earned"] = None if t["key"] in unknown else round(t["max"] * share.get(t["key"], (0.5, 0.8, 1.0)[i % 3]))
        c["earned"], c["unknown"] = sum(t["earned"] or 0 for t in c["tasks"]), sum(t["earned"] is None for t in c["tasks"])
    data["known"] = sum(c["earned"] for c in data["categories"])
    data["total"] = data["known"] + 612
    return {**sbxp.view(data, "slaying"), "cmd": {"exp": "exp", "expguide": "expguide"}}


def _guide() -> dict[str, Any]:
    member = {
        "leveling": {"experience": 56_466, "completed_tasks": ["BANK_UPGRADE_GOLD", "PERSONAL_BANK_ONE", "PERSONAL_BANK_TWO"]},
        "player_data": {"crafted_generators": [f"{g}_{n}" for g in load("xp_costs")["minions"] for n in range(1, 12)], "reaper_peppers_eaten": 5},
        "accessory_bag_storage": {"bag_upgrades_purchased": 99, "unlocked_powers": list(load("xp_costs")["manual"]["power_stones"])},
        "winter_player_data": {"refined_jyrre_uses": 1},
        "experimentation": {"serums_drank": 3},
    }  # fmt: skip
    prices = {
        "COD_SINKER": 3000, "UNCOMMON_HOOK": 22_500, "ANOMALY_DETECTOR": 45_000, "INK_WAND": 800_000, "RARE_HOOK": 467_000, "FLAMING_FIST": 5.8 * M, "WOLF_REPELLENT": 3.6 * M, "PIGLIN_SWORD": 6.8 * M, "YETI_SWORD": 8.6 * M,
        "REFINED_BOTTLE_OF_JYRRE": 925_500, "ENCHANTED_COOKED_FISH": 149_000, "GENERATOR_UPGRADE_STONE_REVENANT_12": 6.5 * M, "GENERATOR_UPGRADE_STONE_WOLF_12": 18.4 * M, "GENERATOR_UPGRADE_STONE_TARANTULA_12": 18.5 * M,
        "GENERATOR_UPGRADE_STONE_FISHING_12": 8.6 * M, "ENCHANTED_GOLD_BLOCK": 520_000, "ENCHANTED_EMERALD_BLOCK": 182_000, "WRIGGLING_LARVA": 281_900, "REFINED_DARK_CACAO_TRUFFLE": 292_900,
    }  # fmt: skip
    data = xpsteps.guide(member, 1, prices.get, {}, museum=["HYPERION"])
    return {**data, "next": "/expguide Steve p2", "ready": True, "failed": [], "cmd": {"exp": "exp", "expguide": "expguide"}}


def _missing(page: int, only: str | None = None) -> dict[str, Any]:
    owned = "WOLF_RING SCARF_THESIS CANDY_ARTIFACT RED_CLAW_TALISMAN ANITA_RING TITANIUM_RING BAIT_TALISMAN CAMPFIRE_TALISMAN_9 CAT_TALISMAN ZOMBIE_RING SPEED_RING FEATHER_RING SEAL_TALISMAN BLAZE_TALISMAN".split()
    book = load("accessories")["items"]
    bag = [{"item_id": i, "rarity": accessories.raised(book[i]["tier"]) if n % 4 == 0 else book[i]["tier"], **({"rarity_upgrades": 1} if n % 4 == 0 else {})} for n, i in enumerate(owned)]
    worth = {"COMMON": 0.3, "UNCOMMON": 0.9, "RARE": 4, "EPIC": 14, "LEGENDARY": 48}

    def price(i: str) -> tuple[float, bool]:
        if i in book:
            return worth[book[i]["tier"]] * M * (1 + len(i) % 7 / 5), len(i) % 9 > 0
        return (10.4 * M, True) if i == accessories.R3K else (9000.0 + 700 * len(i), True)

    member = {"accessory_bag_storage": {"bag_upgrades_purchased": 4}, "leveling": {"experience": 21_700}}
    data = accessories.report(member, bag, [{"item_id": "HASTE_RING", "rarity": "RARE"}], price, {}, page, only, size=20)
    return {**data, "next": f"/missing Steve {'全部 ' if only else ''}p{page + 1}"}


def _tree(kind: str) -> dict[str, Any]:
    nodes = {k: n["max"] if i % 3 else n["max"] // 3 for i, (k, n) in enumerate(load("trees")[kind].items()) if n["at"][1] > 1 or i % 2}
    skill, token = trees.KINDS[kind]["skill"], trees.KINDS[kind]["token"]
    member = {
        "skill_tree": {"nodes": {skill: nodes}, "experience": {skill: 1_178_957 if kind == "hotm" else 247_000}, "tokens_spent": {token: 21}, "selected_ability": {skill: "maniac_miner" if kind == "hotm" else "axe_toss"}},
        "mining_core": {"powder_mithril": 11_918_898, "powder_spent_mithril": 8_517_747, "powder_gemstone": 19_170_847, "powder_spent_gemstone": 18_124_969, "powder_glacite": 5_859_845, "powder_spent_glacite": 4_443_371},
        "foraging_core": {"whispers": {"forest": {"1": {"spent": 4_080_261}, "total": 4_234_457}, "desert": {"1": {"spent": 17_216_330}, "total": 21_585_186}}},
    }  # fmt: skip
    return {**(trees.tree_ctx(kind, member) or {}), "page": 1, "cmd": kind, **({"crystals": EXTRAS["crystals"]} if kind == "hotm" else {"gifts": EXTRAS["gifts"]})}


def _dates() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    now, names = datetime(2026, 12, 28, 9, 20, 26, tzinfo=timezone.utc), {"events": "events", "fc": "fc"}
    mayor = {"name": "Aatrox", "election_year": 533, "perks": [{"name": "Pathfinder"}], "minister": {"name": "Finnegan", "perk_name": "Grand Feast"}}
    crops, first = list(load("events")["crops"]), 1_798_449_300
    plan = {first + i * 3600: [crops[(i * 5 + k * 4 + i // 4) % 13] for k in range(3)] for i in range(17)}
    month = int(calendar.sb.skyblock_now(now)["abs_day"] // calendar.sb.SB_MONTH_DAYS)
    known = calendar.Plan(plan, {"month": month, "crops": ["Wheat", "Melon", "Sunflower", "Cocoa Beans"]})
    return (
        {**calendar.calendar_view(now, mayor, known), "cmd": names}, {**calendar.events_view(now, mayor), "cmd": names},
        {**calendar.contests_view(now, 1, known), "next": "/fc p2"},
    )  # fmt: skip


def _member() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """一个后期玩家存档里的其他内容，以及花园和合作存档的资料。"""
    book, now, day = load("extras"), int(datetime.now(timezone.utc).timestamp() * 1000), 86_400_000
    fish = {}
    for i, (key, *_) in enumerate(book["trophy_fish"]["list"]):
        counts = [820 - i * 41, 190 - i * 9, max(0, 24 - i), max(0, 4 - i // 3)] if i < 15 else [3, 0, 0, 0] if i < 17 else [0] * 4
        fish |= {key: sum(counts), **{f"{key}_{t}": n for t, n in zip(extras.TIERS, counts)}}
    frogs = [f"TROPHY_{key}_{t.upper()}" for i, (key, _) in enumerate(book["trophy_frogs"]["list"]) if i % 6 < 5 for t in extras.TIERS[: 4 - i % 6 % 4]]
    contacts = [v[0] for i, v in enumerate(load("contacts")["contacts"].values()) if v[0] and i % 7]
    crops = extras._crop_keys()
    rabbits = {n: 1 + i % 5 for names in book["factory"]["rabbits"].values() for i, n in enumerate(names) if i % 9}
    songs = {f"song_{k}_{w}": v for i, (k, _) in enumerate(book["harp"]["list"]) for w, v in (("best_completion", 1 if i < 10 else 0.86 - i / 50), ("completions", 14 - i if i < 10 else 0), ("perfect_completions", 5 - i // 2 if i < 10 else 0))}
    chips = {key: level for (key, *_), level in zip(book["chips"]["list"], (20, 15, 10, 12, 20, 7, 10, 3, 1, 0))}
    dragons = book["dragons"]
    member = {
        "leveling": {"selected_symbol": "FARMING_MASTER", "completed_tasks": frogs, "mining_fiesta_ores_mined": 1_307_875, "fishing_festival_sharks_killed": 1_921, "completions": {"NUCLEUS_RUNS": 139}},
        "profile": {"personal_bank_upgrade": 3, "cookie_buff_active": True}, "item_data": {"soulflow": 161_450}, "currencies": {"motes_purse": 402_056},
        "trophy_fish": {**fish, "total_caught": 10_783, "last_caught": "obfuscated_fish_1/silver", "rewards": [1, 2, 3]}, "shards": {"fused": 214},
        "player_data": {
            "death_count": 3_786, "visited_modes": [k for k in load("game")["areas"] if k not in ("instanced", "lotus_atoll")], "visited_zones": [""] * 214, "garden_chips": chips, "fishing_treasure_caught": 1_813,
        },
        "garden_player_data": {"copper": 12_350, "analyzed_greenhouse_crops": [""] * 21, "discovered_greenhouse_crops": [""] * 29, "larva_consumed": 5},
        "dungeons": {"dungeon_journal": {"unlocked_journals": [k for i, (k, _) in enumerate(book["journals"]["list"]) if i % 6]}},
        "nether_island_player_data": {"matriarch": {"pearls_collected": 2, "last_attempt": now - day}, "abiphone": {"active_contacts": contacts, "contact_data": {"dusk": {"incoming_calls_count": 41}}, "games": {"snake_best_score": 22}}},
        "experimentation": {
            "simon": {"best_score_2": 17, "claims_2": 170, "best_score_3": 21, "claims_3": 120, "best_score_5": 15, "claims_5": 828, "last_claimed": now - day}, "numbers": {"best_score_1": 10, "claims_1": 12, "best_score_2": 18, "claims_2": 46, "best_score_3": 10, "claims_3": 1_091, "last_claimed": now - day},
            "pairings": {"best_score_3": 140, "claims_3": 61, "best_score_4": 166, "claims_4": 210, "best_score_5": 181, "claims_5": 540, "last_claimed": now - day}, "serums_drank": 3,
        },
        "foraging": {"songs": {"harp": songs}, "tree_gifts": {"FIG": 447, "MANGROVE": 113, "HELIX": 1_620}, "starlyn": {"personal_bests": {"FIG_LOG": 81_170, "MANGROVE_LOG": 109_145, "HELIX_LOG": 65_461}}},
        "mining_core": {"crystals": {f"{k}_crystal": {"state": ("FOUND", "PLACED", "NOT_FOUND")[i % 3], "total_found": 139 if i < 5 else 1, "total_placed": 139 if i < 5 else 0} for i, k in enumerate((*book["crystals"]["nucleus"], *book["crystals"]["others"]))}},
        "skill_tree": {"nodes": {"mining": {"quick_forge": 20}}},
        "glacite_player_data": {"corpses_looted": {"lapis": 254, "tungsten": 41, "umber": 63, "vanguard": 4}, "fossils_donated": ["CLAW", "SPINE", "CLUBBED", "UGLY", "HELIX"], "fossil_dust": 1_687.6, "mineshafts_entered": 205},
        "pets_data": {
            "pets": [{"type": t, "tier": "LEGENDARY"} for t in ("AMMONITE", "GOLDEN_DRAGON", "BLACK_CAT")],
            "autopet": {"rules_limit": 4, "rules": [
                {"id": "FISH", "name": "§7[Lvl 100] §6Ammonite", "exceptions": [{"id": "HAS_EQUIPPED_PET", "data": {"pet": "HEDGEHOG"}}, {"id": "NOT_IN_ISLAND", "data": {"island": "garden"}}]},
                {"id": "BOSS_SPAWN", "name": "§7[Lvl 200] §6Golden Dragon", "data": {"boss": "any_slayer", "category": "any_slayer"}, "exceptions": []}, {"id": "START_SLAYER_QUEST", "name": "§7[Lvl 100] §6Black Cat", "disabled": True},
            ]},
        },
        "events": {"easter": {
            "chocolate": 3_717_844_761, "total_chocolate": 124_026_784_117, "chocolate_since_prestige": 17_283_315_481, "chocolate_level": 5, "employees": {k: 200 - i * 6 for i, (k, *_) in enumerate(book["factory"]["employees"])}, "rabbits": {**rabbits, "collected_locations": {"hub": ["a"] * 15}},
            "click_upgrades": 10, "chocolate_multiplier_upgrades": 20, "rabbit_rarity_upgrades": 18, "rabbit_barn_capacity_level": 212, "supreme_chocolate_bars": 1_240, "refined_dark_cacao_truffles": 5, "last_viewed_chocolate_factory": now - day // 3,
            "time_tower": {"charges": 2, "level": 14, "activation_time": now - day // 2, "last_charge_time": now - day // 6}, "shop": {"chocolate_spent": 632_958_500_000, "cocoa_fortune_upgrades": 25}, "rabbit_hitmen": {"rabbit_hitmen_slots": 14, "missed_uncollected_eggs": 3},
        }},
        "forge": {"forge_processes": {"forge_1": {
            "1": {"type": "REFINING", "id": "REFINED_TITANIUM", "startTime": now - day // 6}, "2": {"type": "REFINING", "id": "GEMSTONE_MIXTURE", "startTime": now - day}, "3": {"type": "PETS", "id": "MOLE", "startTime": now - day},
        }}},
        "jacobs_contest": {
            "medals_inv": {"bronze": 28, "silver": 20, "gold": 6}, "perks": {"double_drops": 12, "farming_level_cap": 10, "personal_bests": True}, "personal_bests": {c: 1_180_000 - i * 70_000 for i, c in enumerate(crops)},
            "unique_brackets": {"bronze": crops, "silver": crops[:12], "gold": crops[:10], "platinum": crops[:6], "diamond": crops[:3]},
            "contests": {f"{530 + i // 30}:{i % 12 + 1}_{i % 28 + 1}:{crops[i % 13]}": {"collected": 940_000 - i * 2_100, "claimed_medal": list(extras.MEDALS)[i % 5], "claimed_position": i * 7, "claimed_participants": 2_354} for i in range(120)},
        },
        "rift": {
            "enigma": {"found_souls": [""] * 47}, "dead_cats": {"found_cats": book["rift"]["cats"]}, "wither_cage": {"killed_eyes": book["rift"]["eyes"][:5]}, "gallery": {"secured_trophies": [{"type": k, "timestamp": now - day * 30} for k, _ in book["rift"]["timecharms"][:6]]},
        },
        "safari": {
            "tickets": {"basic": 12, "economy": 3, "premium": 1, "first_class": 0}, "biome_captures": {"icy": 575, "haunted": 101, "cavern": 851, "forest": 334}, "discovered_critters": [c[0] for i, c in enumerate(book["safari"]["critters"]) if i % 6], "discovered_sparkling_critters": [c[0] for i, c in enumerate(book["safari"]["critters"]) if i % 6 == 1], "total_captured_sparkling_critters": 9,
        },
        "winter_player_data": {"refined_jyrre_uses": 5},
        "player_stats": {
            "highest_damage": 81_240_000, "highest_critical_damage": 3_412_000_000, "items_fished": {"total": 29_526, "outstanding": 2, "large_treasure": 391}, "sea_creature_kills": 9_271,
            "kills": {"total": 394_566, "wither_miner": 23_429, "crypt_lurker": 15_988, "zombie_soldier": 12_311, "unburried_zombie": 11_675, "crypt_dreadlord": 11_500, "skeleton_soldier": 10_125, "voidling_fanatic": 5_568, "enderman": 2_586}, "deaths": {"total": 3_786, "void": 1_204, "fall": 311, "shadow_assassin": 208, "livid": 97, "fire": 61, "lost_adventurer": 44},
            "candy_collected": {"total": 21_480, "green_candy": 16_020, "purple_candy": 5_400, "dark_candy": 60, "spooky_festival_527": {"total": 864, "green_candy": 604, "purple_candy": 260}, "spooky_festival_528": {"total": 71, "green_candy": 52, "purple_candy": 19}}, "spooky": {"bats_spawned": {"total": 13}},
            "mythos": {"kills": 5_849, "burrows_dug_next": {"total": 7_622, "RARE": 9, "COMMON": 21, "LEGENDARY": 7_572}, "burrows_dug_combat": {"total": 4_654, "RARE": 6, "LEGENDARY": 4_625}, "burrows_dug_treasure": {"total": 2_934, "LEGENDARY": 2_916}, "burrows_chains_complete": {"total": 2_422}},
            "winter": {"most_snowballs_hit": 247, "most_damage_dealt": 839, "most_magma_damage_dealt": 149, "most_cannonballs_hit": 51}, "gifts": {"total_given": 31_389, "total_received": 31_757},
            "races": {"foraging_race_best_time": 10_227, "end_race_best_time": 12_803, "rift_race_best_time": 33_357, "dungeon_hub": {"giant_mushroom_no_pearls_no_return_best_time": 21_346, "crystal_core_no_abilities_no_return_best_time": 24_962, "precursor_ruins_anything_with_return_best_time": 73_360}},
            "end_island": {"summoning_eyes_collected": 509, "dragon_fight": {
                "ender_crystals_destroyed": 223, "amount_summoned": {"total": 151, **{d: 6 + i * 5 for i, d in enumerate(dragons)}}, "summoning_eyes_contributed": {"total": 612}, "most_damage": {d: 31.3e6 - i * 3.1e6 for i, d in enumerate(dragons)}, "highest_rank": {d: 1 + i // 4 for i, d in enumerate(dragons)}, "fastest_kill": {d: 1_000 + i * 150 for i, d in enumerate(dragons)},
            }},
            "auctions": {
                "bids": 2_791, "won": 2_743, "highest_bid": 888_888_888, "gold_spent": 17_598_153_551, "gold_earned": 29_972_401_340, "fees": 1_077_746_750, "created": 5_650, "completed": 4_455, "no_bids": 448,
                "total_sold": {"total": 4_455, "COMMON": 662, "UNCOMMON": 198, "RARE": 502, "EPIC": 1_173, "LEGENDARY": 1_879, "MYTHIC": 3, "SPECIAL": 38}, "total_bought": {"total": 2_743, "COMMON": 357, "UNCOMMON": 120, "RARE": 606, "EPIC": 465, "LEGENDARY": 870, "MYTHIC": 8, "SPECIAL": 317},
            },
            "rift": {"visits": 275, "lifetime_motes_earned": 1_334_780, "motes_orb_pickup": 38, "west_cake_part_eaten": 1_267, "dreadfarm_wilted_harvested": 1_703, "dreadfarm_caducous_harvested": 331, "woods_larva_killed": 93},
        },
    }  # fmt: skip
    garden = {
        "garden_experience": 52_300, "unlocked_plots_ids": [""] * 24, "unlocked_barn_skins": [""] * 8, "active_commissions": {"a": 1, "b": 1, "c": 1}, "commission_data": {"visits": {"a": 3_120}, "total_completed": 2_418, "unique_npcs_served": 121}, "resources_collected": {c: 61_000_000 - i * 5_050_000 for i, c in enumerate(crops)},
        "crop_upgrade_levels": {c: 9 - i // 4 for i, c in enumerate(crops)}, "garden_upgrades": {"BETTER_ADVERTISING": 6, "MAX_OCCUPANCY": 4, "GROWTH_SPEED": 7, "YIELD": 5, "PLOT_LIMIT": 2},
        "composter_data": {"organic_matter": 81_250, "fuel_units": 42_000, "compost_items": 118, "upgrades": {"speed": 22, "multi_drop": 19, "fuel_cap": 12, "organic_matter_cap": 14, "cost_reduction": 25}},
    }  # fmt: skip
    profile = {
        "banking": {"balance": 3.42 * B, "transactions": [{"timestamp": now - i * day // 3, "action": "WITHDRAW" if i % 3 == 1 and i % 7 < 6 else "DEPOSIT", "initiator_name": "Bank Interest" if i % 7 == 6 else ("§6Steve", "§aXiaoMai")[i % 2], "amount": 250 * M / (i + 1)} for i in range(50)]},
        "community_upgrades": {"currently_upgrading": {"upgrade": "minion_slots", "new_tier": 5, "start_ms": now - day}, "upgrade_states": [{"upgrade": k, "tier": n} for k, n in (("island_size", 6), ("minion_slots", 4), ("guests_count", 3), ("coins_allowance", 5))]},
    }  # fmt: skip
    return member, garden, profile


MEMBER, GARDEN, PROFILE = _member()
EXTRAS = {key: build(MEMBER) for key, build in {
    "sbextras": extras.extras_ctx, "autopet": extras.autopet_ctx, "cf": extras.factory_ctx, "gtc": extras.corpses_ctx, "eh": extras.events_ctx, "ahh": extras.auctions_ctx, "forge": extras.forge_ctx, "contest": extras.contest_ctx, "rift": extras.rift_ctx,
    "safari": extras.safari_ctx, "trophy": extras.trophy_ctx, "abiphone": extras.abiphone_ctx, "crystals": extras.crystals, "gifts": extras.tree_gifts,
}.items()}  # fmt: skip
EXTRAS |= {"coopbank": {**extras.bank_ctx(PROFILE), "next": "/coopbankhistory Steve p2"}, "garden": extras.garden_ctx(MEMBER, GARDEN), "community": extras.community(PROFILE)}
EMBLEM = {"symbol": "✿", "color": "gold", "name": "Farming Master"}
FIRESALE = {"zone": "UTC+8", "sales": [
    {"name": "Wolfhound Tactical Skin", "icon": "WOLFHOUND_TACTICAL", "amount": 7_500, "price": 1_800, "state": "ongoing", "wait_text": "剩余 2 天 4 小时", "start_text": "2026-12-26 01:00:00", "end_text": "2026-12-30 01:00:00"},
    {"name": "Tactical Canine Wolf Skin", "icon": "PET_SKIN_WOLF_TACTICAL_CANINE", "amount": 2_500, "price": 950, "state": "upcoming", "wait_text": "3 天 1 小时后开始", "start_text": "2026-12-31 01:00:00", "end_text": "2027-01-04 01:00:00"},
]}  # fmt: skip
_GOALS = [
    ("Goblin Slayer", "Kill §a2M Goblins§7.", [400_000, 800_000, 1_200_000, 1_600_000, 2_000_000], 1_203_359), ("Lucky Looter", "Loot §e250k §7drops with a chance of §e1% §7or lower", [50_000, 100_000, 150_000, 200_000, 250_000], 263_025),
    ("Hunter", "Collect §6100k Pelts§7.", [20_000, 40_000, 60_000, 80_000, 100_000], 48_556),
    *((n, a, None, None) for n, a in (
        ("Bone Collector", "Reach §a60,000 §7Bone Collection."), ("Podium Position", "Obtain a §cBronze§7 or higher §cMedal§7 in Jacob's Farming Contest."), ("Fashionable", "Wear §e18 §7unique Armor Sets."), ("Minion Machine", "Obtain §a25 §7unique Minions."),
        ("I Am Speed", "Reach §f250 Speed§7."), ("Commission Master", "Complete §e8 Commissions§7 in the Dwarven Mines, Crystal Hollows, or Glacite Tunnels."), ("Cheetah", "Obtain a §5Cheetah Talisman§7."), ("Miner", "Obtain level §e5§7 in the §6Mining §7Skill."),
    )),
]  # fmt: skip
BINGO = {
    **boards.bingo_view(
        {"id": 60, "name": "December 2026", "start": 1_796_101_200_000, "end": 1_796_706_000_000, "goals": [{"id": str(i), "name": n, "lore": a, **({"tiers": t, "progress": p} if t else {})} for i, (n, a, t, p) in enumerate(_GOALS)]},
        {"completed_goals": ["3", "4", "6", "9"], "points": 95}, datetime(2026, 12, 3, tzinfo=timezone.utc),
    ),
    "asked": True, "past": 11, "past_points": 1_240, "player": "Steve",
}  # fmt: skip
EXP, GUIDE, MISSING, MISSING_ALL = _exp(), _guide(), _missing(2), _missing(3, "all")
TREES = {k: _tree(k) for k in trees.KINDS}
CALENDAR, EVENTS, CONTESTS = _dates()

_DAY, _END = 86_400_000, 1_798_041_600_000  # 示例走势图的结束时间：2026-12-24 00:00


def _wave(base: float, swing: float, seed: int, count: int = 85) -> list[float]:
    """示例走势：几个快慢不同的起伏叠在一起。"""
    return [base + swing * (math.sin(i / 11 + seed) + 0.45 * math.sin(i / 3.1 + seed * 2) + 0.2 * math.sin(i * 1.7 + seed)) for i in range(count)]


_SELL, _BUY = [round(v) for v in _wave(1214, 28, 1)], [round(v) for v in _wave(1302, 34, 2)]
PRICES = {
    "times": [_END - 7 * _DAY + 7 * _DAY * i // 84 for i in range(85)], "buy": _BUY, "sell": _SELL, "avg": [(a + b) / 2 for a, b in zip(_wave(1302, 14, 2), _wave(1214, 12, 1))],
    "buy_week": [1_100_000 + 1_600 * i for i in range(85)], "sell_week": [2_450_000 - 1_200 * i for i in range(85)],
    "asks": [round(v) for v in _wave(1_640_000, 260_000, 4)], "bids": [round(v) for v in _wave(3_900_000, 420_000, 1)],
}  # fmt: skip
LORE = "§7Gear Score: §d618 §8(670)\n§7Damage: §c+310 §8(+341)\n§7Strength: §c+160 §8(+176)\n§7Crit Damage: §9+60% §8(+66%)\n§7Speed: §f+40 §8(+44)\n\n§6Ability: Shadow Fury §e§lRIGHT CLICK\n§7Rapidly teleports you to up to §b5 §7enemies within\n§e12 §7blocks, rooting each of them and allowing\n§7you to hit them.\n§8Cooldown: §a15s\n\n§8This item can be reforged!\n§4❣ §cRequires §cThe Catacombs Floor V Completion§c.\n§6§lLEGENDARY DUNGEON SWORD"
PRICE_DAYS = [{"day": f"12-{d}", "buy": b, "sell": s} for d, b, s in zip(range(18, 25), (1288, 1301, 1324, 1330, 1309, 1296, 1310), (1202, 1215, 1231, 1228, 1210, 1204, 1240))]
SALES = {
    "times": [_END - 7 * _DAY + 7 * _DAY * i // 56 for i in range(57)], "points": [round(v, -5) for v in _wave(509e6, 15e6, 3, 57)], "avg": [round(v, -5) for v in _wave(509e6, 9e6, 3, 57)],
    "volumes": [(_END - 7 * _DAY + 7 * _DAY * i // 56, round(v)) for i, v in enumerate(_wave(14, 5, 5, 57))],
    "days": [{"day": f"12-{d}", "min": m * 1e6, "avg": a * 1e6, "volume": v} for d, m, a, v in zip(range(18, 25), (495, 501, 508, 497, 488, 496, 506), (944, 955, 974, 947, 955, 889, 941), (84, 86, 105, 107, 111, 101, 116))],
}  # fmt: skip
PRODUCTS = [
    {"index": i, "item_name": n, "product_id": p, "rarity": r, "buy_price": b, "sell_price": s, "avg_7d": a, "weekly_volume": v}
    for i, (n, p, r, b, s, a, v) in enumerate([
        ("Wither Essence", "ESSENCE_WITHER", "", 4_120, 3_890, 4_010, 41_200_000), ("Enchanted Diamond", "ENCHANTED_DIAMOND", "uncommon", 1_310, 1_240, 1_258, 3_580_000),
        ("Wither Shard", "SHARD_WITHER", "epic", 1_240_000, 1_110_000, 1_180_000, 5_400),
    ], 1)
]  # fmt: skip

PETS_MISSING = [{"name": n, "tier": t, "tier_name": z} for n, t, z in (("Ankylosaurus", "legendary", "传说"), ("Blue Whale", "legendary", "传说"), ("Flying Fish", "mythic", "神话"), ("Mammoth", "legendary", "传说"))]
PET_UPGRADES = [
    {"name": "Scatha", "from": "rare", "from_name": "稀有", "to": "legendary", "to_name": "传说"}, {"name": "Baby Yeti", "from": "epic", "from_name": "史诗", "to": "legendary", "to_name": "传说"},
]  # fmt: skip

NAMES = [
    {"no": i, "name": n, "date": d}
    for i, n, d in ((7, "Steve", "2024-03-15 19:42:08"), (6, "Steve_", "2023-11-02 19:42:08"), (5, None, "2022-08-19 19:42:08"), (4, "MiTao", "2021-01-07 19:42:08"), (3, "MiTao233", "2019-06-30 19:42:08"), (2, "Peach", "2016-02-11 19:42:08"), (1, "XiaoTao", ""))
]
CAPES = [
    {"name": n, "url": "", "active": i == 0, "kind": k}
    for i, (n, k) in enumerate((("Migrator", "official"), ("Vanilla", "official"), ("Cherry Blossom", "official"), ("15th Anniversary", "official"), ("OptiFine", "optifine")))
]


def game_raw(game: dict[str, Any]) -> dict[str, Any]:
    """按 hypixel_games.json 里用到的字段，编一份这个游戏的 Hypixel 资料。"""
    raw: dict[str, Any] = {"stats": {game["root"]: {}}, "achievements": {}}

    def fill(path: Any, kind: str = "") -> None:
        for p in path if isinstance(path, list) else [path]:
            seed = sum(ord(c) * (i + 3) for i, c in enumerate(p))
            value = seed % (30 if kind == "streak" else 400 if kind == "sec" else 9_000) + 1
            value *= 100 if any(w in p for w in ("coins", "damage", "heal", "xp", "xperience")) else 1
            node, parts = (raw["achievements"], [p[1:]]) if p.startswith("@") else (raw["stats"][game["root"]], p.split("."))
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = value

    for _, _, a, b in game["versus"]:
        fill(a), fill(b)
    for _, path, *kind in [*game["stats"], *(x for _, items in game.get("groups") or [] for x in items)]:
        fill(path, *kind)
    for spec in (game.get("level"), game.get("title")):
        if spec:
            fill(spec[1])
    modes = game.get("modes") or {"rows": [], "columns": []}
    for _, keys in modes["rows"]:
        for k in keys if isinstance(keys, list) else [keys]:
            for _, *paths in modes["columns"]:
                fill([p.replace("{m}", k) for p in paths], "streak" if "winstreak" in paths[0] else "")
    return raw


def _bedwars() -> dict[str, Any]:
    """编一份起床战争资料，再用正式的程序算出显示的内容。"""
    from app.services.hypixel import stats

    modes = {f"{m}_{k}_bedwars": v // d for m, d in (("eight_one", 3), ("eight_two", 4), ("four_three", 9), ("four_four", 2), ("two_four", 30)) for k, v in (
        ("wins", 1_204), ("losses", 811), ("final_kills", 5_930), ("final_deaths", 702), ("beds_broken", 2_480), ("beds_lost", 930))}  # fmt: skip
    raw = {"stats": {
        "Bedwars": {
            "Experience": 1_273_975, "winstreak": 6, "games_played_bedwars": 2_015, "coins": 182_340, "slumber": {"tickets": 4_120}, "wins_bedwars": 1_204, "losses_bedwars": 811, "final_kills_bedwars": 5_930, "final_deaths_bedwars": 702,
            "kills_bedwars": 8_412, "deaths_bedwars": 7_350, "beds_broken_bedwars": 2_480, "beds_lost_bedwars": 930, "iron_resources_collected_bedwars": 412_880, "gold_resources_collected_bedwars": 61_204, "diamond_resources_collected_bedwars": 9_310, "emerald_resources_collected_bedwars": 5_127, **modes,
        },
    }}  # fmt: skip
    return stats.game_ctx(raw, "bedwars", "Steve")


STATS_GAME = _bedwars()
HYPIXEL = {
    "player": "Steve", "status": "online", "playing": "SkyBlock，Dungeon Hub", "recent": "起床战争 Bed Wars", "level": "214.63", "level_pct": 63.0, "next_level": 215, "next_exp": 199_800, "first_login": "2016-02-14 19:21:26",
    "last_login": "2026-12-23 20:15:26", "last_logout": "2026-12-23 18:02:26", "achievement_points": 11_240, "quests": 1_386, "challenges": 742, "karma": 6_812_400, "ranks_gifted": 5, "language": "简体中文", "reward_streak": 12, "reward_best": 87, "reward_total": 640,
    "guild": {"name": "Peach Garden", "tag": "PEACH", "rank": "Officer", "joined": "2023-05-20 19:42:08", "members": 96}, "discord": "", "cmd": {"bedwars": "bw", "skywars": "sw"},
}  # fmt: skip

_TITLES = {
    "Steve": ({"text": "MVP", "plus": "++", "color": "gold", "plus_color": "red"}, "[MVP++]"), "Notch": ({"text": "MVP", "plus": "+", "color": "aqua", "plus_color": "dark_green"}, "[MVP+]"),
    "Dinnerbone": ({"text": "VIP", "plus": "+", "color": "green", "plus_color": "gold"}, "[VIP+]"), "jeb_": ({"text": "MVP", "color": "aqua"}, "[MVP]"),
}  # fmt: skip
_GUILD_PEOPLE = [("Steve", "Guild Master", 412_600, 57), ("Notch", "Officer", 268_300, 41), ("Dinnerbone", "Officer", 97_450, 38), ("jeb_", "Veteran", 153_000, 22), ("Grumm", "Member", 61_200, 9), ("Searge", "Member", 0, 3)]
GUILD = {
    "name": "Peach Garden", "tag": "PEACH", "tag_color": "gold", "description": "SkyBlock 为主，欢迎新人", "level": 62, "level_pct": 43.2, "next_exp": 1_704_000, "exp": 161_296_000,
    "created": "2019-07-03 21:14:09", "count": 96, "joinable": False, "master": "Steve", "preferred": ["SkyBlock", "起床战争 Bed Wars"],
    "week": 992_550, "days": [{"date": f"2026-12-{28 - i}", "exp": e} for i, e in enumerate((84_200, 176_300, 201_450, 133_900, 98_700, 151_000, 147_000))],
    "games": [{"name": "SkyBlock", "exp": 98_400_000}, {"name": "起床战争 Bed Wars", "exp": 31_250_000}, {"name": "空岛战争 SkyWars", "exp": 8_120_000}],
    "ranks": [{"name": "Guild Master", "tag": "GM", "count": 1}, {"name": "Officer", "tag": "OFF", "count": 6}, {"name": "Veteran", "tag": "VET", "count": 24}, {"name": "Member", "tag": "", "count": 65}],
    "best_exp": 312_450, "best_online": 47, "best_wins": 168,
    "top": [{"no": i, "name": n, "title": _TITLES.get(n, (None, ""))[0], "title_text": _TITLES.get(n, (None, ""))[1], "rank": r, "week": w, "joined": "2023-05-20 19:42:08", "quests": q, "me": i == 1} for i, (n, r, w, q) in enumerate(sorted(_GUILD_PEOPLE, key=lambda x: -x[2])[:5], 1)],
    "members": [{"no": i, "name": n, "title": _TITLES.get(n, (None, ""))[0], "title_text": _TITLES.get(n, (None, ""))[1], "rank": r, "week": w, "joined": "2023-05-20 19:42:08", "quests": q, "me": i == 1} for i, (n, r, w, q) in enumerate(_GUILD_PEOPLE, 1)],
    "unread": 0, "list": "/guild Peach Garden list", "online": "/guild Peach Garden online",
}  # fmt: skip


def _counts() -> dict[str, Any]:
    from app.services.hypixel import stats

    return stats.counts_ctx({"playerCount": 41_286, "games": {
        "SKYBLOCK": {"players": 21_034}, "BEDWARS": {"players": 7_812}, "SKYWARS": {"players": 1_406}, "DUELS": {"players": 1_233}, "ARCADE": {"players": 842}, "MURDER_MYSTERY": {"players": 1_127}, "BUILD_BATTLE": {"players": 604},
        "HOUSING": {"players": 731}, "PIT": {"players": 318}, "PROTOTYPE": {"players": 143}, "TNTGAMES": {"players": 226}, "WOOL_GAMES": {"players": 187}, "UHC": {"players": 41}, "WALLS3": {"players": 164}, "MCGO": {"players": 72},
        "SURVIVAL_GAMES": {"players": 58}, "BATTLEGROUND": {"players": 39}, "SUPER_SMASH": {"players": 21}, "SMP": {"players": 95}, "REPLAY": {"players": 12},
        "LEGACY": {"players": 63, "modes": {"QUAKECRAFT": 9, "GINGERBREAD": 14, "PAINTBALL": 6, "VAMPIREZ": 11, "WALLS": 13, "ARENA": 4}},
        "MAIN_LOBBY": {"players": 684}, "TOURNAMENT_LOBBY": {"players": 3}, "LIMBO": {"players": 2_140}, "IDLE": {"players": 2_241},
    }})  # fmt: skip


COUNTS = _counts()
GUILD_ONLINE = {
    "name": "Peach Garden", "tag": "PEACH", "tag_color": "gold", "count": 96, "unchecked": 1, "unread": 0,
    "members": [{"name": n, "title": _TITLES.get(n, (None, ""))[0], "title_text": _TITLES.get(n, (None, ""))[1], "game": g, "me": n == "Steve"} for n, g in (("Steve", "SkyBlock"), ("Grumm", "SkyBlock"), ("Notch", "起床战争 Bed Wars"))],
}  # fmt: skip
_GUILD_NW = [("Steve", 42.7 * B, "Mango", 412, False), ("Dinnerbone", 18.3 * B, "Kiwi", 356, False), ("Notch", 9.62 * B, "Apple", 288, False), ("jeb_", 2.14 * B, "Peach", 201, False), ("Grumm", 86.4 * M, "Lemon", 74, True)]
GUILD_NETWORTH = {
    "name": "Peach Garden", "tag": "PEACH", "tag_color": "gold", "count": 7, "read": 5, "failed": 1, "empty": 1, "closed": 1, "data_time": "2026-12-28 09:12:40",
    "total": sum(n for _, n, *_ in _GUILD_NW), "average": sum(n for _, n, *_ in _GUILD_NW) / 5,
    "members": [{"no": i, "name": n, "title": _TITLES.get(n, (None, ""))[0], "title_text": _TITLES.get(n, (None, ""))[1], "networth": v, "profile": p, "sb_level": lvl, "closed": c, "me": i == 1} for i, (n, v, p, lvl, c) in enumerate(_GUILD_NW, 1)],
}  # fmt: skip


def _storage() -> dict[str, dict[str, Any]]:
    def it(name: str, icon: str, rarity: str, stars: int = 0, count: int = 1) -> dict[str, Any]:
        return {"name": name, "icon": icon, "rarity": rarity, "count": count, "stars": stars}

    armor = [it("Ancient Necron's Helmet", "POWER_WITHER_HELMET", "mythic", 5), it("Ancient Necron's Chestplate", "POWER_WITHER_CHESTPLATE", "mythic", 5), it("Ancient Necron's Leggings", "POWER_WITHER_LEGGINGS", "mythic", 5), it("Ancient Necron's Boots", "POWER_WITHER_BOOTS", "mythic", 5)]
    worn = [it("Blood-Soaked Molten Necklace", "MOLTEN_NECKLACE", "legendary"), it("Blood-Soaked Molten Cloak", "MOLTEN_CLOAK", "legendary"), it("Blood-Soaked Molten Belt", "MOLTEN_BELT", "legendary"), None]
    hotbar = [it("Heroic Hyperion", "HYPERION", "mythic", 10), it("Rapid Terminator", "TERMINATOR", "mythic", 10), it("Aspect of the Void", "ASPECT_OF_THE_VOID", "epic"), it("Juju Shortbow", "JUJU_SHORTBOW", "epic"), None, it("Ender Pearl", "ENDER_PEARL", "common", 0, 16), it("Superboom TNT", "SUPERBOOM_TNT", "rare", 0, 64), None, it("SkyBlock Menu", "SKYBLOCK_MENU", "common")]
    loot = [it("Enchanted Diamond Block", "ENCHANTED_DIAMOND_BLOCK", "rare", 0, 12), it("Recombobulator 3000", "RECOMBOBULATOR_3000", "legendary"), it("Ender Dragon", "PET_ENDER_DRAGON", "legendary"), it("Enchanted Book", "ENCHANTED_BOOK", "epic"), it("Booster Cookie", "BOOSTER_COOKIE", "legendary", 0, 3), it("Wither Catalyst", "WITHER_CATALYST", "rare", 0, 7), it("Enchanted Lapis Block", "ENCHANTED_LAPIS_LAZULI_BLOCK", "rare", 0, 64)]

    def page(size: int, step: int) -> list[dict[str, Any] | None]:
        return [None if n % step == 0 else loot[n * step % len(loot)] for n in range(size)]

    ender = [{"no": n, "name": "末影箱", "icon": "ENDER_CHEST", "items": page(45, n + 1)} for n in range(1, 10)]
    packs = [{"no": n, "name": "Greater Backpack" if n < 9 else "Jumbo Backpack", "icon": "GREATER_BACKPACK" if n < 9 else "JUMBO_BACKPACK", "items": page(36 if n < 9 else 45, n + 1)} for n in range(1, 13)]
    return {
        "inventory": {
            "readable": True, "power": {"name": "Bloody", "icon": "BEATING_HEART"}, "magical_power": 1742, "backpacks": {"unlocked": 16, "max": 18, "used": 12}, "ender": {"pages": 9, "max": 9, "slots": 405},
            "armor": [{"slot": s, "item": i} for s, i in zip(storage.ARMOR, armor)], "equipment": [{"slot": s, "item": i} for s, i in zip(storage.EQUIPMENT, worn)],
            "pet": {**PETS[3], "level": 87, "progress": 62.4, "xp_to_next": 342_180, "xp": 14_820_000, "xp_max": 25_353_230, "active": True}, "hotbar": hotbar, "items": page(27, 5), "cmd": {"enderchest": "ec", "backpack": "bp", "invview": "invview"},
        },
        "enderchest": {**storage._view(ender, 2, unlocked=9, max=9), "next": "/ec Steve p3", "view": "ecview"}, "backpack": {**storage._view(packs, 1, unlocked=16, max=18), "next": "/bp Steve p2", "view": "bpview"},
    }  # fmt: skip


STORAGE = _storage()
ITEM: dict[str, Any] = {
    "name": "Heroic Hyperion", "icon": "HYPERION", "rarity": "mythic", "count": 1, "stars": 10, "player": "Steve", "place": "快捷栏 a",
    "lore": [
        "§dHeroic Hyperion §6✪§6✪§6✪§6✪§6✪§c➎", "§8Gear Score: §d1,042 §8(3,461)", "§7Damage: §c+355.4 §e(+30) §8(+1,528.22)", "§7Strength: §c+286 §e(+30) §6[+5] §9(+50) §8(+1,229.8)", "§7Intelligence: §a+632.5 §9(+125) §d(+60) §8(+2,719.75)", " §6[§b✎§6] §6[§b⚔§6]", "",
        "§d§l§d§lUltimate Wise V§9, §9Champion X§9, §9Cleave VI", "§9Critical VII§9, §9Cubism VI§9, §9Ender Slayer VII", "§9Execute VI§9, §9Experience V§9, §9Fire Aspect III", "",
        "§aScroll Abilities:", "§6Ability: Wither Impact  §e§lRIGHT CLICK", "§7Teleport §a10 blocks §7ahead of you.", "§7Then implode dealing §c21,658.8 §7damage", "§7to nearby enemies. Also applies the", "§7wither shield scroll ability reducing", "§7damage taken and granting an", "§7absorption shield for §e5 §7seconds.", "§8Mana Cost: §3150", "",
        "§8§o\"Only the bravest wield it.\"", "§8§m--------------------", "§8§l* §8Co-op Soulbound §8§l*", "§d§l§ka§r §d§l§d§lMYTHIC DUNGEON SWORD §d§l§ka",
    ],
}  # fmt: skip

# /latest mod
LATEST_MODS = [
    {
        "source": "github", "name": "hannibal002/SkyHanni", "failed": False,
        "release": {"version": "9.0.0", "date": "2026-09-17 04:02:48", "url": "https://github.com/hannibal002/SkyHanni/releases/tag/9.0.0", "games": [], "loaders": []},
        "beta": {"version": "9.11.0", "date": "2026-12-28 07:10:40", "url": "https://github.com/hannibal002/SkyHanni/releases/tag/9.11.0", "games": [], "loaders": []},
    },
    {
        "source": "modrinth", "name": "Sodium", "failed": False, "beta": None,
        "release": {"version": "mc26.4-0.9.4-fabric", "date": "2026-12-09 01:00:48", "url": "https://modrinth.com/mod/sodium", "games": ["26.4", "26.4.1"], "loaders": ["Fabric"]},
    },
    {
        "source": "modrinth", "name": "Example Mod", "failed": True, "beta": None,
        "release": {"version": "1.4.2", "date": "2026-11-02 20:15:09", "url": "https://modrinth.com/mod/example", "games": ["1.21.8", "1.21.9", "1.21.10", "1.21.11"], "loaders": ["Fabric", "NeoForge"]},
    },
    {"source": "github", "name": "example/no-release", "release": None, "beta": None, "failed": False},
]  # fmt: skip

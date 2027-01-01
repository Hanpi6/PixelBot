"""SkyBlock 等级换算。数值来自 app/gamedata，这里只放计算方法。

注意两种经验表：技能、地牢、宠物是「每一级需要的经验」，Slayer 是「升到这一级的累计经验」。
超过上限按满级处理并返回 maxed=True。
"""

from __future__ import annotations

from typing import Any

from app.gamedata import load

# ============ 资料表 ============
# 数值都在 app/gamedata/*.json，游戏更新时改那里
_SKILLS = load("skills")
_DUNGEONS = load("dungeons")
SKILL_XP_INC: list[int] = _SKILLS["xp"]
SKILL_NAMES: dict[str, str] = {k: v["name"] for k, v in _SKILLS["skills"].items()}
SKILL_CAPS: dict[str, int] = {k: v["cap"] for k, v in _SKILLS["skills"].items()}
_SKILL_TABLES: dict[str, list[int]] = {k: _SKILLS[v.get("xp", "xp")] for k, v in _SKILLS["skills"].items()}
NOT_IN_AVERAGE: set[str] = {k for k, v in _SKILLS["skills"].items() if v.get("average") is False}  # 这些技能不计入平均等级

DUNGEON_XP_INC: list[int] = _DUNGEONS["xp"]
CATACOMBS_MAX_LEVEL = _DUNGEONS["max_level"]
DUNGEON_OVERFLOW_XP: int = _DUNGEONS["overflow"]  # 满级之后每一级溢出等级需要的经验

SLAYERS: dict[str, dict] = load("slayers")["bosses"]


def apply_official_skills(skills: dict[str, dict]) -> None:
    """用 Hypixel 官方技能资料更新上限和经验；官方新增的技能也会自动出现。

    skills：{"FARMING": {"name", "maxLevel", "levels": [{"level", "totalExpRequired"}]}}
    """
    for raw, info in skills.items():
        key = f"SKILL_{raw}"
        totals = [float(x["totalExpRequired"]) for x in sorted(info.get("levels") or [], key=lambda x: x["level"])]
        cap = int(info.get("maxLevel") or len(totals))
        if not totals or cap <= 0 or len(totals) < cap or any(b <= a for a, b in zip(totals, totals[1:])):
            continue  # 资料不完整时继续用本地的
        SKILL_NAMES.setdefault(key, str(info.get("name") or raw.title()))
        SKILL_CAPS[key] = cap
        _SKILL_TABLES[key] = [int(b - a) for a, b in zip([0.0, *totals], totals)]


# ============ 宠物 ============
# 宠物每级所需经验（基础表，按稀有度偏移）
PET_LEVELS: list[int] = [
    100, 110, 120, 130, 145, 160, 175, 190, 210, 230, 250, 275, 300, 330, 360, 400,
    440, 490, 540, 600, 660, 730, 800, 880, 960, 1050, 1150, 1260, 1380, 1510, 1650,
    1800, 1960, 2130, 2310, 2500, 2700, 2920, 3160, 3420, 3700, 4000, 4350, 4750, 5200,
    5700, 6300, 7000, 7800, 8700, 9700, 10800, 12000, 13300, 14700, 16200, 17800, 19500,
    21300, 23200, 25200, 27400, 29800, 32400, 35200, 38200, 41400, 44800, 48400, 52200,
    56200, 60400, 64800, 69400, 74200, 79200, 84700, 90700, 97200, 104200, 111700, 119700,
    128200, 137200, 146700, 156700, 167700, 179700, 192700, 206700, 221700, 237700, 254700,
    272700, 291700, 311700, 333700, 357700, 383700, 411700, 441700, 476700, 516700, 561700,
    611700, 666700, 726700, 791700, 861700, 936700, 1016700, 1101700, 1191700, 1286700,
    1386700, 1496700, 1616700, 1746700, 1886700,
] + [1886700] * 400

PET_RARITY_OFFSET: dict[str, int] = {
    "common": 0,
    "uncommon": 6,
    "rare": 11,
    "epic": 16,
    "legendary": 20,
    "mythic": 20,
    "divine": 20,
    "special": 20,
    "very_special": 20,
    "ultimate": 20,
}
PET_TIER_ORDER: list[str] = [
    "common",
    "uncommon",
    "rare",
    "epic",
    "legendary",
    "mythic",
    "divine",
    "special",
    "very_special",
    "ultimate",
]
PET_RARITY_NAMES: dict[str, str] = {
    "common": "普通 Common",
    "uncommon": "罕见 Uncommon",
    "rare": "稀有 Rare",
    "epic": "史诗 Epic",
    "legendary": "传说 Legendary",
    "mythic": "神话 Mythic",
    "special": "特殊 Special",
    "very_special": "特殊 Special",
}
PET_MAX_LEVEL_OVERRIDES: dict[str, int] = {
    "GOLDEN_DRAGON": 200,
    "JADE_DRAGON": 200,
    "ROSE_DRAGON": 200,
    "FRACTURED_MONTEZUMA_SOUL": 100,
}
PET_MAX_LEVEL_DEFAULT = 100


# ============ 通用换算 ============


def level_from_increments(
    xp: float | int | None,
    increments: list[int],
    max_level: int | None = None,
) -> tuple[int, float, int, bool]:
    """按「每级增量经验表」换算等级。

    返回 (level, progress_pct, xp_to_next, is_max_level)。
    """
    xp_val = max(0.0, float(xp or 0))
    limit = max_level if max_level is not None else len(increments)
    limit = min(limit, len(increments))
    total = 0.0
    for i in range(limit):
        need = increments[i]
        if xp_val < total + need:
            progress = ((xp_val - total) / need * 100.0) if need > 0 else 100.0
            return i, round(progress, 1), int(need - (xp_val - total)), False
        total += need
    return limit, 100.0, 0, True


def skill_caps(member: dict[str, Any] | None) -> dict[str, int]:
    """这个玩家各技能已经解锁的等级上限：伐木和经验写在一起，农业和驯服写在存档的其他地方（skills.json 的 unlock.path）。"""
    member = member or {}
    caps = dict((member.get("player_data") or {}).get("experience") or {})
    for key, skill in _SKILLS["skills"].items():
        if path := (skill.get("unlock") or {}).get("path"):
            value: Any = member
            for part in path.split("."):
                value = value.get(part) if isinstance(value, dict) else None
            caps[f"{key}_extra_level_cap"] = len(value) if isinstance(value, list) else int(value or 0)
    return caps


def pet_tier(kind: str, tier: str, held: str | None) -> str:
    """宠物实际的稀有度：手持 Tier Boost 时高一级。"""
    order = PET_TIER_ORDER
    if held != "PET_ITEM_TIER_BOOST" or kind == "PHOENIX" or tier not in order[:-1]:
        return tier
    return order[order.index(tier) + 1]


def _known_cap(skill_key: str, box: dict[str, int] | None) -> int | None:
    """资料里读得到的、玩家自己解锁的等级上限；上限固定的技能是 None。"""
    unlock = _SKILLS["skills"].get(skill_key, {}).get("unlock")
    return unlock and unlock["base"] + int((box or {}).get(f"{skill_key}_extra_level_cap") or 0)


def skill_level(skill_key: str, xp: float | int | None, extra_cap_map: dict[str, int] | None = None) -> dict:
    """计算技能等级详情。

    伐木 50 级以上要玩家自己解锁：资料里只有收集送的几级，买来的读不到，所以按经验算到「可能达到的最高等级」。
    用到了读不到的部分时 guessed=True。
    """
    table, known = _SKILL_TABLES.get(skill_key, SKILL_XP_INC), _known_cap(skill_key, extra_cap_map)
    cap = min(SKILL_CAPS.get(skill_key, 50), len(table))
    limit = cap if known is None else min(cap, known + _SKILLS["skills"][skill_key]["unlock"]["bought"])
    level, progress, to_next, maxed = level_from_increments(xp, table, limit)
    return {
        "key": skill_key,
        "name": SKILL_NAMES.get(skill_key, skill_key.removeprefix("SKILL_").replace("_", " ").title()),
        "level": level,
        "cap": cap,
        "progress": progress,
        "xp_to_next": to_next,
        "xp": xp,
        "maxed": maxed and level >= cap,
        "guessed": known is not None and level > known,
    }


def slayer_level(boss: str, xp: float | int | None) -> dict:
    """Slayer 等级。经验表是累计值，进度也按累计经验计算（和游戏里的显示一样）。"""
    totals = (SLAYERS.get(boss) or {}).get("xp")
    if not totals:
        return {"level": None, "max_level": None, "progress": None, "xp_to_next": None, "maxed": False, "xp": xp}
    value = max(0.0, float(xp or 0))
    level = sum(value >= need for need in totals)
    maxed = level >= len(totals)
    return {
        "level": level,
        "max_level": len(totals),
        "progress": 100.0 if maxed else round(value / totals[level] * 100, 1),
        "xp_to_next": 0 if maxed else int(totals[level] - value),
        "maxed": maxed,
        "xp": xp,
    }


def slayer_rewards(levels: dict[str, int | None]) -> dict[str, int]:
    """已经达到的 Slayer 等级一共提供多少永久加成：{"health": 79, ...}"""
    total: dict[str, int] = {}
    for boss, level in levels.items():
        for reward in ((SLAYERS.get(boss) or {}).get("rewards") or [])[: level or 0]:
            for stat, value in reward.items():
                total[stat] = total.get(stat, 0) + value
    return total


def dungeon_level(xp: float | int | None) -> dict:
    """地牢或职业等级。满级后 overflow_level 继续往上算，overflow_xp 是当前这一级溢出等级里的经验。"""
    level, progress, to_next, maxed = level_from_increments(xp, DUNGEON_XP_INC, CATACOMBS_MAX_LEVEL)
    value = max(0.0, float(xp or 0))
    over = value - sum(DUNGEON_XP_INC)
    need = DUNGEON_OVERFLOW_XP if maxed else DUNGEON_XP_INC[level]
    current = over % DUNGEON_OVERFLOW_XP if maxed else value - sum(DUNGEON_XP_INC[:level])
    return {
        "level": level,
        "progress": progress,
        "xp_to_next": to_next,
        "maxed": maxed,
        "xp": xp,
        "current_xp": current,
        "need_xp": need,
        "overflow_level": level + int(over // DUNGEON_OVERFLOW_XP) if maxed else level,
        "overflow_xp": over if maxed else 0.0,
        "overflow_progress": round(current / need * 100, 1),
        "exact": level + (0 if maxed else current / need),  # 带小数的等级，用来算平均
    }


catacombs_level = dungeon_level


def tier_level(xp: float | int | None, totals: list[int]) -> int:
    """HOTM / HOTF：累计经验达到第几级。"""
    value, level, total = max(0.0, float(xp or 0)), 0, 0
    for need in totals:
        total += need
        if value < total:
            break
        level += 1
    return level


def attribute_level(rarity: str, stacks: int) -> int:
    """属性碎片等级：每一级需要的碎片数量由稀有度决定。"""
    level = 0
    for need in load("game")["attribute_levels"].get(rarity, []):
        stacks -= need
        if stacks < 0:
            break
        level += 1
    return level


def skyblock_level(xp: float | int | None) -> dict:
    """SkyBlock Level：每 100 SkyBlock XP 提升 1 级。"""
    if xp is None:
        return {"level": None, "progress": None, "xp": None}
    xp_val = max(0.0, float(xp))
    each = load("game")["sb_level_xp"]
    level = int(xp_val // each)
    return {"level": level, "progress": round(xp_val % 100, 1), "xp": xp_val}


def pet_level(pet_type: str, rarity: str, exp: float | int | None) -> dict:
    """宠物等级：按稀有度偏移查 PET_LEVELS，1 级起步，最高 100（金龙 200）。"""
    ptype = (pet_type or "").upper()
    offset = 0 if ptype == "BINGO" else PET_RARITY_OFFSET.get((rarity or "common").lower(), 0)
    max_level = PET_MAX_LEVEL_OVERRIDES.get(ptype, PET_MAX_LEVEL_DEFAULT)
    needs = [PET_LEVELS[min(offset + i, len(PET_LEVELS) - 1)] for i in range(max_level - 1)]  # 1 级起步，升到满级要升 max_level - 1 次
    xp_val, total = max(0.0, float(exp or 0)), 0.0
    known = {"max_level": max_level, "xp": xp_val, "xp_max": sum(needs)}
    for level, need in enumerate(needs, 1):
        if xp_val < total + need:
            return {"level": level, "progress": round((xp_val - total) / need * 100.0, 1), "xp_to_next": int(need - (xp_val - total)), "maxed": False, **known}
        total += need
    return {"level": max_level, "progress": 100.0, "xp_to_next": 0, "maxed": True, **known}

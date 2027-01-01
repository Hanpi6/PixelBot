"""SkyBlock / Networth / Coop 输出格式化（数据组装 + 通用输出模板渲染）。"""

from __future__ import annotations

from typing import Any

from app.core.numbers import to_int
from app.core.timeutil import fmt_time, from_ms, zone_name
from app.gamedata import load
from app.services.hypixel.identity import last_seen, rank_text
from app.services.skyblock import sbxp
from app.services.skyblock.leveling import NOT_IN_AVERAGE, PET_RARITY_NAMES, SKILL_NAMES, slayer_rewards
from app.services.skyblock.nbt import parse_container_items

_SOURCE_LABELS = {
    "skyhelper": "SkyHelper 价格表",
    "skyhelper_pet": "SkyHelper 宠物价",
    "enchant_book": "附魔合计",
    "bazaar": "Bazaar",
    "bazaar_enchant": "附魔书(Bazaar)",
    "ah_lowest_bin": "AH 最低 BIN",
    "ah_pet": "AH 宠物",
    "ah_recent_sold": "AH 近期成交",
    "npc": "NPC 售价(不可交易)",
}


def fmt_num(v: float | int | None, digits: int = 2) -> str:
    if v is None:
        return "未知"
    try:
        n = float(v)
    except (TypeError, ValueError):
        return "未知"
    a = abs(n)
    if a >= 1_000_000_000:
        return f"{n / 1_000_000_000:.{digits}f}B"
    if a >= 1_000_000:
        return f"{n / 1_000_000:.{digits}f}M"
    if a >= 1_000:
        return f"{n / 1_000:.{digits}f}K"
    if a >= 100:
        return f"{n:,.0f}"
    return f"{n:.{max(digits, 0)}f}"


def _parse_iso(value: Any):
    from app.core.timeutil import parse_dt

    return parse_dt(value)


def _ms_to_dt(ms: Any):
    from app.core.timeutil import from_ms

    try:
        return from_ms(int(ms)) if ms is not None else None
    except (TypeError, ValueError):
        return None


GAME_MODES: dict[str, str] = load("game")["modes"]
_KUUDRA: dict[str, str] = load("game")["kuudra"]


def pretty_id(raw: Any) -> str:
    """ENCHANTED_DIAMOND → Enchanted Diamond"""
    return str(raw or "").replace("PET_ITEM_", "").replace("_", " ").title()


def emblem(symbol: Any) -> dict[str, str] | None:
    """玩家在 ID 后面的徽章；没有选择、资料里没有这个编号时是 None。"""
    found = load("emblems")["emblems"].get(str(symbol or ""))
    return {"symbol": found[0], "color": found[1], "name": found[2]} if found else None


def base_ctx(result: dict[str, Any], player: str) -> dict[str, Any]:
    """所有存档查询共用的标题信息。player 必须是玩家的真实 ID，不是用户输入的文字。"""
    s = result["selected"]
    mode = s.get("game_mode") or "normal"
    return {
        "player": player,
        "profile_name": s.get("cute_name") or "未命名",
        "mode": GAME_MODES.get(mode, mode),
        "sb_level": s.get("sb_level"),
        "sb_progress": s.get("sb_progress"),
        "emblem": emblem(((result.get("member") or {}).get("leveling") or {}).get("selected_symbol")),
        "data_time": fmt_time(_parse_iso(result.get("fetched_at"))),
    }


def _by_level(items: Any) -> list[dict[str, Any]]:
    return sorted((i for i in (items or {}).values()), key=lambda i: (i.get("level") or 0, i.get("progress") or 0), reverse=True)


def skill_average(summary: dict[str, Any]) -> float | None:
    levels = [s.get("level") or 0 for k, s in (summary.get("skills") or {}).items() if k not in NOT_IN_AVERAGE]
    total = max(len(levels), len(SKILL_NAMES.keys() - NOT_IN_AVERAGE))  # 还没碰过的技能不在存档里，算 0 级
    return round(sum(levels) / total, 2) if levels else None


def _skills(summary: dict[str, Any]) -> list[dict[str, Any]]:
    icons = {k: v.get("icon") for k, v in load("skills")["skills"].items()}
    return [
        {
            "name": i["name"], "level": i["level"], "cap": i.get("cap"), "progress": i.get("progress"), "maxed": bool(i.get("maxed")),
            "xp": i.get("xp"), "xp_to_next": i.get("xp_to_next"), "icon": icons.get(i.get("key")), "guessed": bool(i.get("guessed")),
        }
        for i in _by_level(summary.get("skills"))
    ]  # fmt: skip


def _slayers(summary: dict[str, Any]) -> list[dict[str, Any]]:
    """打过的 Slayer，按 gamedata 里的顺序排列，新 Boss 排在最后。"""
    order = list(load("slayers")["bosses"])
    data = summary.get("slayer") or {}
    return [
        {
            "name": i.get("name"), "icon": i.get("icon"), "level": i.get("level"), "max_level": i.get("max_level"), "progress": i.get("progress"),
            "xp_to_next": i.get("xp_to_next"), "maxed": bool(i.get("maxed")), "xp": i.get("xp"), "kills": i.get("kills_total"), "tiers": i.get("tiers") or [],
        }
        for _, i in sorted(data.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else len(order))
        if i.get("xp") or i.get("kills_total")
    ]  # fmt: skip


def pet_view(pet: dict[str, Any] | None) -> dict[str, Any] | None:
    if not pet:
        return None
    return {
        "name": pet.get("name"),
        "icon": f"PET_{pet['type']}" if pet.get("type") else None,
        "held_icon": pet.get("held_item"),
        "level": pet.get("level"),
        "max_level": pet.get("max_level"),
        "progress": pet.get("progress"),
        "tier": pet.get("tier") or "",
        "tier_name": PET_RARITY_NAMES.get(pet.get("tier"), pet.get("tier") or "").split(" ")[0],
        "held_item": pretty_id(pet.get("held_item")),
        "active": bool(pet.get("active")),
        "xp": pet.get("xp"),
        "xp_to_next": pet.get("xp_to_next"),
        "xp_max": pet.get("xp_max"),
        "candy": to_int(pet.get("candy")),
    }


def _worn(member: dict[str, Any]) -> list[dict[str, Any]]:
    """身上穿的盔甲（头盔在前）和装备。"""
    inv = member.get("inventory") or {}
    out_: list[dict[str, Any]] = []
    for key in ("inv_armor", "equipment_contents"):
        items = parse_container_items((inv.get(key) or {}).get("data"))
        for it in reversed(items) if key == "inv_armor" else items:
            out_.append({"name": it.get("display_name") or pretty_id(it.get("item_id")), "icon": it.get("item_id"), "rarity": it.get("rarity") or "common"})
    return out_


def _next_up(summary: dict[str, Any], limit: int = 3) -> list[dict[str, Any]]:
    """最接近升级的项目：进度最高的几个还没满级的技能、Slayer、地牢等级和职业。"""
    dungeon = summary.get("catacombs_detail") or {}
    pool = [i for i in _skills(summary) if i["level"]] + [i for i in _slayers(summary) if i["level"]]
    pool += [{"name": "地牢 Catacombs", "icon": "PET_SKELETON", **dungeon}] if dungeon.get("level") else []
    pool += [c for c in (summary.get("dungeon_classes") or {}).values() if c.get("level")]
    pool = sorted((i for i in pool if not i.get("maxed") and i.get("progress") is not None and i.get("xp_to_next")), key=lambda i: -i["progress"])
    return [{"name": i["name"], "icon": i.get("icon"), "level": i["level"], "next": i["level"] + 1, "left": i["xp_to_next"], "progress": i["progress"]} for i in pool[:limit]]


def networth_numbers(result: dict[str, Any]) -> dict[str, float]:
    """总资产的三种算法，都包含现金、个人银行和合作银行。"""
    everything = float(result.get("total") or 0) + float(result.get("bank_balance") or 0)
    plain = everything - float(result.get("cosmetic_total") or 0)
    bound = float(result.get("soulbound_total") or 0) - float(result.get("cosmetic_soulbound") or 0)
    return {"networth": plain, "networth_cosmetic": everything, "networth_unbound": plain - bound}


def _crimson(kuudra: dict[str, Any]) -> dict[str, Any] | None:
    """绯红岛的阵营、两边声望和道馆总分。没去过时返回 None。"""
    mages, barbarians = kuudra.get("mages_reputation"), kuudra.get("barbarians_reputation")
    if mages is None and barbarians is None and not kuudra.get("faction"):
        return None
    title = lambda v: "" if v is None or v < 0 else [name for need, name in load("game")["reputation"] if v >= need][-1]  # noqa: E731
    return {
        "faction": {"mages": "法师", "barbarians": "野蛮人"}.get(str(kuudra.get("faction") or ""), "还没选"),
        "mages": mages, "mages_title": title(mages), "barbarians": barbarians, "barbarians_title": title(barbarians), "dojo": kuudra.get("dojo"),
    }  # fmt: skip


def overview_ctx(result: dict[str, Any], player: str, networth: dict[str, Any] | None = None, museum: dict[str, int] | None = None) -> dict[str, Any]:
    """/sb 总览。networth 是 calculate_personal_networth 的结果，museum 是 sbxp.museum_level 的结果，算不出来时为 None。"""
    s = result["selected"]
    acc, minions, bestiary = s.get("accessory") or {}, s.get("minions") or {}, s.get("bestiary") or {}
    dungeon = dungeon_numbers(s)
    slayers = _slayers(s)
    kuudra = [(k, v) for k, v in ((s.get("kuudra") or {}).get("tiers") or {}).items() if v]
    pets = [pet_view(p) for p in s.get("pets") or []]
    return {
        **base_ctx(result, player),
        **(networth_numbers(networth) if networth else {"networth": None, "networth_cosmetic": None, "networth_unbound": None}),
        "closed": bool(networth and networth.get("closed")),
        "purse": s.get("coin_purse"),
        "bank": s.get("bank_balance"),
        "personal_bank": s.get("personal_bank"),
        "skill_average": skill_average(s),
        "skills": _skills(s),
        "catacombs": s.get("catacombs_level"),
        "class_average": dungeon["class_average"],
        "secrets": s.get("dungeon_secrets"),
        "secrets_per_run": dungeon["secrets_per_run"],
        "runs": dungeon["runs"],
        "top_floor": dungeon["top_floor"],
        "slayers": slayers,
        "slayer_xp": sum(float(i["xp"] or 0) for i in slayers),
        "magical_power": acc.get("magical_power"),
        "selected_power": pretty_id(acc.get("selected_power")),
        "fairy_souls": s.get("fairy_souls_collected"),
        "hotm": s.get("hotm"),
        "hotf": s.get("hotf"),
        "minions": minions.get("crafted_total"),
        "bestiary_milestone": bestiary.get("last_claimed_milestone"),
        "kuudra": {"name": _KUUDRA.get(kuudra[-1][0], pretty_id(kuudra[-1][0])), "count": kuudra[-1][1]} if kuudra else None,
        "museum": museum,
        "crimson": _crimson(s.get("kuudra") or {}),
        "soulflow": ((result.get("member") or {}).get("item_data") or {}).get("soulflow"),
        "cookie": ((result.get("member") or {}).get("profile") or {}).get("cookie_buff_active"),
        "next_up": _next_up(s),
        "gear": _worn(result.get("member") or {}),
        "pet": pet_view(s.get("active_pet")),
        "pet_count": len(pets),
        "pet_score": s.get("pet_score"),
        "other_profiles": [p.get("cute_name") or "未命名" for p in result.get("profiles") or [] if p.get("profile_id") != s.get("profile_id") and p.get("in_coop", True)],
    }


def skill_ctx(result: dict[str, Any], player: str) -> dict[str, Any]:
    s = result["selected"]
    skills = _skills(s)
    return {**base_ctx(result, player), "average": skill_average(s), "skills": skills, "maxed_count": sum(i["maxed"] for i in skills), "total_xp": sum(float(i["xp"] or 0) for i in skills)}


def _time(ms: Any) -> str:
    return f"{int(ms // 60000)}:{int(ms // 1000 % 60):02d}" if ms else ""


def _floors(floors: Any) -> list[dict[str, Any]]:
    return [
        {
            "name": "入口" if f.get("floor") == 0 else f.get("name"),
            "completions": f["completions"],
            "best_score": int(f["best_score"]) if f.get("best_score") is not None else None,
            "fastest": _time(f.get("fastest_ms")),
            "fastest_s": _time(f.get("fastest_s")),
            "fastest_s_plus": _time(f.get("fastest_s_plus")),
        }
        for f in floors or []
        if f.get("completions")
    ]


def dungeon_numbers(summary: dict[str, Any]) -> dict[str, Any]:
    """通关次数、平均秘密、职业平均等。"""
    floors = [f for f in [*(summary.get("dungeon_floors") or []), *(summary.get("master_floors") or [])] if f.get("completions")]
    runs = sum(f["completions"] for f in floors)
    secrets = summary.get("dungeon_secrets")
    classes = list((summary.get("dungeon_classes") or {}).values())
    exact = [c.get("exact", c.get("level") or 0) for c in classes]
    over = [max(float(c.get("overflow_level") or 0) + float(c.get("overflow_progress") or 0) / 100, e) if c.get("maxed") else e for c, e in zip(classes, exact)]
    return {
        "runs": runs,
        "secrets_per_run": round(float(secrets) / runs, 2) if secrets and runs else None,
        "class_average": round(sum(exact) / len(exact), 2) if classes else None,
        "class_average_overflow": round(sum(over) / len(over), 2) if any(c.get("maxed") for c in classes) else None,
        "top_floor": {"name": floors[-1]["name"], "count": floors[-1]["completions"]} if floors else None,
    }


def _dungeon_level(d: dict[str, Any]) -> dict[str, Any]:
    keys = ("name", "icon", "level", "progress", "maxed", "xp", "current_xp", "need_xp", "overflow_level", "overflow_xp", "overflow_progress")
    return {k: d.get(k) for k in keys}


def _recent(r: dict[str, Any]) -> dict[str, Any]:
    return {**r, "last": fmt_time(from_ms(r["last"])) if r["last"] else "", "reset": f"{fmt_time(from_ms(r['reset']), '%H:%M:%S')}（{zone_name()}）"}


def dungeon_ctx(result: dict[str, Any], player: str, rtca: dict[str, Any] | None = None, recent: dict[str, Any] | None = None) -> dict[str, Any]:
    s = result["selected"]
    current = s.get("selected_dungeon_class")
    classes = s.get("dungeon_classes") or {}
    return {
        **base_ctx(result, player),
        **dungeon_numbers(s),
        "catacombs": s.get("catacombs_level"),
        "catacombs_detail": _dungeon_level({"name": "地牢 Catacombs", "icon": "PET_SKELETON", **(s.get("catacombs_detail") or {"level": s.get("catacombs_level"), "progress": s.get("catacombs_progress")})}),
        "secrets": s.get("dungeon_secrets"),
        "classes": [{**_dungeon_level(c), "short": str(c.get("name")).split(" ")[0], "key": k, "selected": k == current} for k, c in classes.items()],
        "rtca": {
            **rtca,
            "plans": [{**p, "per_class": [{"name": str(classes.get(k, {}).get("name") or k).split(" ")[0], "runs": n} for k, n in p["per_class"].items()]} for p in rtca["plans"]],
        } if rtca else None,
        "recent": _recent(recent) if recent else None,
        "floors": _floors(s.get("dungeon_floors")),
        "master_floors": _floors(s.get("master_floors")),
    }


def exp_ctx(result: dict[str, Any], player: str, data: dict[str, Any], names: dict[str, str], category: str | None = None) -> dict[str, Any]:
    """/exp。data 见 sbxp.progress。"""
    return {**base_ctx(result, player), **sbxp.view(data, category), "cmd": names}


def slayer_ctx(result: dict[str, Any], player: str) -> dict[str, Any]:
    summary = result["selected"]
    slayers = _slayers(summary)
    names = load("game")["stats"]
    rewards = slayer_rewards({k: v.get("level") for k, v in (summary.get("slayer") or {}).items()})
    return {
        **base_ctx(result, player),
        "slayers": slayers,
        "total_xp": sum(float(i["xp"] or 0) for i in slayers),
        "total_kills": sum(i["kills"] or 0 for i in slayers),
        "bonuses": [{"name": names.get(k, [pretty_id(k), "white"])[0], "value": v, "color": names.get(k, ["", "white"])[1]} for k, v in rewards.items()],
    }


_TIERS = ["COMMON", "UNCOMMON", "RARE", "EPIC", "LEGENDARY", "MYTHIC", "SPECIAL", "VERY_SPECIAL"]
PETS_SHOWN = 40


def _tier_name(tier: str) -> str:
    return PET_RARITY_NAMES.get(tier.lower(), tier.title()).split(" ")[0]


def _pet_gaps(pets: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(缺少的宠物, 有但还能换更高稀有度的宠物)，按名字排。"""
    data, best = load("pets"), {}
    for p in pets:
        kind, tier = str(p.get("type") or ""), str(p.get("base_tier") or p.get("tier") or "").upper()
        if tier in _TIERS and (kind not in best or _TIERS.index(tier) > _TIERS.index(best[kind])):
            best[kind] = tier

    def owned(kind: str | None) -> bool:
        return kind is not None and (kind in best or owned(data["becomes"].get(kind)))

    missing, upgrades = [], []
    for kind, tiers in data["tiers"].items():
        name, top = pretty_id(kind), tiers[-1]
        if not owned(kind):
            missing.append({"name": name, "tier": top.lower(), "tier_name": _tier_name(top)})
        elif kind in best and _TIERS.index(best[kind]) < _TIERS.index(top):
            upgrades.append({"name": name, "from": best[kind].lower(), "from_name": _tier_name(best[kind]), "to": top.lower(), "to_name": _tier_name(top)})
    return missing, upgrades


def pet_ctx(result: dict[str, Any], player: str) -> dict[str, Any]:
    s = result["selected"]
    missing, upgrades = _pet_gaps(s.get("pets") or [])
    pets = [pet_view(p) for p in s.get("pets") or []]
    return {
        **base_ctx(result, player),
        "active": pet_view(s.get("active_pet")),
        "pets": pets[:PETS_SHOWN],
        "pet_count": len(pets),
        "more": max(0, len(pets) - PETS_SHOWN),
        "candy_total": sum(p["candy"] for p in pets),
        "candy_pets": sum(p["candy"] > 0 for p in pets),
        "missing": missing,
        "upgrades": upgrades,
        "pet_score": s.get("pet_score"),
    }


def collection_ctx(result: dict[str, Any], player: str) -> dict[str, Any]:
    s = result["selected"]
    coll, minions, bestiary = s.get("collections") or {}, s.get("minions") or {}, s.get("bestiary") or {}
    return {
        **base_ctx(result, player),
        "collections": [{"name": pretty_id(k), "icon": k, "count": v} for k, v in sorted(coll.items(), key=lambda kv: -kv[1])[:8]],
        "collection_count": len(coll),
        "minion_crafted": minions.get("crafted_total"),
        "minion_types": minions.get("unique_types"),
        "bestiary_kills": bestiary.get("kills_total"),
        "bestiary_milestone": bestiary.get("last_claimed_milestone"),
        "kuudra": [{"name": _KUUDRA.get(k, k), "count": v} for k, v in ((s.get("kuudra") or {}).get("tiers") or {}).items() if v],
        "rift": bool((s.get("rift") or {}).get("present")),
        "copper": (s.get("garden_player") or {}).get("copper"),
    }


def museum_ctx(result: dict[str, Any], museum: dict[str, Any], player: str) -> dict[str, Any]:
    return {
        **base_ctx(result, player),
        "available": bool(museum.get("available")),
        "reason": museum.get("reason") or "没有博物馆数据",
        "value": museum.get("value"),
        "donated_groups": museum.get("donated_groups", 0),
        "donated_items": museum.get("donated_items", 0),
        "appraisal": bool(museum.get("appraisal")),
    }


def _item_ctx(it: dict[str, Any]) -> dict[str, Any]:
    pet = it.get("pet") or {}
    return {
        "name": pet.get("name") or it.get("item_name") or it.get("item_id") or "?",
        "icon": it.get("icon") or it.get("item_id"),
        "rarity": it.get("rarity") or "common",
        "count": it.get("count") or 1,
        "stars": it.get("stars") or 0,
        "soulbound": bool(it.get("soulbound")),
        "pet_level": pet.get("level"),
        "held_item": pretty_id(pet.get("held_item")),
        "has_skin": bool(pet.get("skin")),
        "total": it.get("total"),
        "source_label": _SOURCE_LABELS.get(it.get("source"), str(it.get("source") or "")),
    }


def _price_meta_ctx(result: dict[str, Any]) -> dict[str, Any]:
    pm = result.get("price_meta") or {}
    return {
        "market_price_count": pm.get("market_price_count", 0),
        "bazaar_time": fmt_time(_ms_to_dt(pm.get("bazaar_last_updated"))),
        "ah_index_items": pm.get("ah_index_items", 0),
        "recent_sold_count": pm.get("recent_sold_count", 0),
    }


# /nw 的分类：(名称, 包含的容器, 卡片里最多列出几件)。没有列出的容器会算进「其他」
NETWORTH_GROUPS: list[tuple[str, tuple[str, ...], int]] = [
    ("盔甲与装备", ("armor", "equipment", "wardrobe"), 6),
    ("物品", ("inventory", "enderchest", "personal_vault", "storage", "fishing_bag", "potion_bag", "quiver", "sacks_bag", "candy_inventory", "carnival_mask_inventory", "toolkit"), 7),
    ("宠物", ("pets",), 5),
    ("护符", ("accessories",), 5),
    ("博物馆", ("museum",), 4),
    ("袋子", ("sacks",), 4),
    ("精粹", ("essence",), 3),
]


def networth_groups(result: dict[str, Any]) -> list[dict[str, Any]]:
    """把物品按分类整理，各类相加（除了「装饰品」）等于不含装饰品的总资产。每类：{name, total, count, top, more}，top 是最值钱的几件"""
    stacks = dict(result.get("stacks") or {})
    known = {c for _, containers, _ in NETWORTH_GROUPS for c in containers}
    rest = tuple(k for k in dict.fromkeys(str(i.get("container_key")) for i in result.get("items") or []) if k not in known)

    def group(name: str, items: list[dict[str, Any]], limit: int, count: int = 0) -> None:
        items = sorted((i for i in items if i["total"] > 0), key=lambda i: -i["total"])
        if items:
            shown = [_item_ctx(i) for i in items[:limit]]
            groups.append({"name": name, "total": sum(i["total"] for i in items), "count": count or len(items), "top": shown, "more": len(items) - len(shown)})

    groups: list[dict[str, Any]] = []
    everything = [{**i, "total": float(i.get("total") or 0)} for i in result.get("items") or []]
    for name, containers, limit in [*NETWORTH_GROUPS, *([("其他", rest, 3)] if rest else [])]:
        plain = [{**i, "total": i["total"] - float(i.get("cosmetic") or 0)} for i in everything if i.get("container_key") in containers]
        group(name, plain, limit, sum(stacks.get(c, 0) for c in containers))
    group("装饰品", [{**i, "total": float(i.get("cosmetic") or 0)} for i in everything], 4)
    return groups


def networth_ctx(result: dict[str, Any], player: str) -> dict[str, Any]:
    """总资产的全部数据：第 1 页和第 2 页、文字和卡片都从这里取。"""
    items, unpriced = result.get("items") or [], result.get("unpriced") or []
    mode = result.get("game_mode") or "normal"
    essence = sum(float(i.get("total") or 0) for i in items if i.get("container_key") == "essence")
    return {
        "player": player,
        "profile_name": result.get("profile_name") or "未命名",
        "mode": GAME_MODES.get(mode, mode),
        "sb_level": result.get("sb_level"),
        "emblem": emblem(result.get("symbol")),
        "data_time": fmt_time(_parse_iso(result.get("updated_at"))),
        **networth_numbers(result),
        "closed": bool(result.get("closed")),
        "coin_purse": result.get("coin_purse"),
        "bank_balance": result.get("bank_balance"),
        "personal_bank": result.get("personal_bank"),
        "essence": essence,
        "groups": networth_groups(result),
        "items": [{**_item_ctx(it), "index": i} for i, it in enumerate(items[:40], 1)],
        "item_count": len(items),
        "unpriced": [{"name": u.get("item_name") or u.get("item_id"), "count": u.get("count"), "reason": u.get("reason")} for u in unpriced[:10]],
        "unpriced_count": len(unpriced),
        "price_time": _price_meta_ctx(result)["bazaar_time"],
    }


def coop_ctx(result: dict[str, Any], player: str, people: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """合作存档。people：{uuid: 称号和在线状态}，见 hypixel.identity.people_of。"""
    mode = result.get("game_mode") or "normal"
    members = []
    for i, m in enumerate(result.get("members") or [], 1):
        name = str(m.get("name") or m.get("player_name") or "")
        uuid = str(m.get("uuid") or "")
        who = (people or {}).get(uuid)
        rank = (who or {}).get("rank")
        numbers = networth_numbers(m)
        members.append(
            {
                "index": i,
                "uuid": uuid,
                "name": name or f"{m.get('uuid_short') or uuid[:8]}…",
                "rank": rank,
                "rank_text": rank_text(rank),
                "seen": last_seen(who),
                "online": (who or {}).get("status") == "online",
                "sb_level": m.get("sb_level"),
                "emblem": emblem(m.get("symbol")),
                "total": numbers["networth"],
                "cosmetic": numbers["networth_cosmetic"],
                "unbound": numbers["networth_unbound"],
                "share_pct": m.get("share_pct", 0),
                "coin_purse": m.get("coin_purse"),
                "personal_bank": m.get("personal_bank"),
                "available": bool(m.get("available")),
                "closed": bool(m.get("closed")),
                "top_items": [_item_ctx(it) for it in (m.get("top_items") or [])[:4]],
            }
        )
    shared, bank = float(result.get("shared_total") or 0), result.get("bank")
    both = shared + float(bank or 0)
    total = sum(m["total"] for m in members) + both
    for m in members:
        m["share_pct"] = round(m["total"] / total * 100, 1) if total > 0 else 0.0
    members.sort(key=lambda m: -m["total"])
    for i, m in enumerate(members, 1):
        m["index"] = i
    return {
        "player": player,
        "profile_name": result.get("profile_name") or "未命名",
        "mode": GAME_MODES.get(mode, mode),
        "coop_total": total,
        "coop_cosmetic": sum(m["cosmetic"] for m in members) + both,
        "coop_unbound": sum(m["unbound"] for m in members) + both,
        "members_total": sum(m["total"] for m in members),
        "shared_total": shared,
        "bank": bank,
        "members": members,
        "price_time": _price_meta_ctx(result)["bazaar_time"],
    }


def coop_history_ctx(result: dict[str, Any], player: str, people: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """合作存档以前的成员，最近退出的在前面。"""
    ctx = coop_ctx(result, player, people)
    raw = {str(m.get("uuid")): m for m in result.get("members") or []}
    members = []
    for m in ctx["members"]:
        r = raw[m["uuid"]]
        left = r.get("left_at")
        state = "收到邀请，没有加入" if left is None else f"{fmt_time(from_ms(left))} 退出" if left else "已退出"
        members.append({**{k: m[k] for k in ("uuid", "name", "rank", "rank_text", "sb_level", "emblem", "total", "coin_purse", "available")}, "left": state, "at": left or 0})
    members.sort(key=lambda m: -m["at"])
    return {**{k: ctx[k] for k in ("player", "profile_name", "mode", "price_time")}, "members": [{"index": i, **m} for i, m in enumerate(members, 1)]}

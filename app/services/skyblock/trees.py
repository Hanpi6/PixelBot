"""山心（/hotm）和树心（/hotf）：天赋的位置、等级、效果和矿粉。天赋资料在 app/gamedata/trees.json。"""

from __future__ import annotations

from typing import Any

from app.core.numbers import to_int
from app.gamedata import load
from app.services.skyblock import leveling as lv

KINDS = {
    "hotm": {"name": "山心", "en": "Heart of the Mountain", "skill": "mining", "token": "mountain", "core": "core_of_the_mountain", "icon": "MITHRIL_ORE",
             "powders": {"MITHRIL": ("秘银矿粉", "MITHRIL_ORE"), "GEMSTONE": ("宝石矿粉", "ROUGH_JADE_GEM"), "GLACITE": ("冰川矿粉", "GLACITE")}},
    "hotf": {"name": "树心", "en": "Heart of the Forest", "skill": "foraging", "token": "forest", "core": "center_of_the_forest", "icon": "FIG_LOG",
             "powders": {"FOREST_WHISPERS": ("森林低语", "FIG_LOG"), "DESERT_WHISPERS": ("沙漠低语", "HELIX_LOG")}},
}  # fmt: skip


def _amount(rule: Any, level: int) -> str:
    """某一级的数值。rule 是 [第一级, 每级增加] 或 {"table": [...]}。"""
    if isinstance(rule, dict):
        value = rule["table"][min(level, len(rule["table"])) - 1]
    else:
        value = rule[0] + (rule[1] * (level - 1) if len(rule) > 1 else 0)
    return f"{round(value, 2):,g}" if value < 1000 else f"{round(value):,}"


def effect(node: dict[str, Any], level: int) -> str:
    """这一级的效果；中央天赋是每一级各加一项，全部列出。"""
    if "levels" in node:
        return "；".join(node["levels"][:level])
    return node["text"].format(*(_amount(r, level) for r in node.get("stats", ())))


def cost(node: dict[str, Any], level: int) -> int | None:
    """从 level 级升到下一级要多少矿粉；满级、没有资料时是 None。"""
    if not 0 < level < node["max"]:
        return None
    if "costs" in node:
        return node["costs"][level - 1]
    return int((level + node["cost"][0]) ** node["cost"][1]) if "cost" in node else None


def _core_powder(kind: str, level: int) -> str:
    """中央天赋升级时用哪一种，跟着等级变。"""
    names = list(KINDS[kind]["powders"])
    if kind == "hotm":
        return names[0 if level < 4 else 1 if level < 8 else 2]
    return names[0 if level < 3 else 1]


def _powders(kind: str, member: dict[str, Any], slot: int) -> list[dict[str, Any]]:
    """每种矿粉的累计、已花费和剩余。读不到累计时不列出。"""
    out, suffix = [], "" if slot == 1 else f"_{slot}"
    for key, (name, icon) in KINDS[kind]["powders"].items():
        if kind == "hotm":
            core, low = member.get("mining_core") or {}, key.lower()
            total = core.get(f"powder_{low}")  # 累计总量，不是剩余；和 powder_x_total + powder_spent_x 相等
            spent = to_int(core.get(f"powder_spent_{low}{suffix}")) + to_int(core.get(f"powder_spent_non_refundable_{low}{suffix}"))
        else:
            box = ((member.get("foraging_core") or {}).get("whispers") or {}).get(key.split("_")[0].lower()) or {}
            total, used = box.get("total"), box.get(str(slot)) or {}
            spent = to_int(used.get("spent")) + to_int(used.get("spent_non_refundable"))
        if total is not None:
            out.append({"name": name, "icon": icon, "total": to_int(total), "spent": spent, "left": max(0, to_int(total) - spent)})
    return out


def in_use(member: dict[str, Any], skill: str) -> tuple[int, str, dict[str, Any]]:
    """正在使用的那一套天赋：(第几套, 存档里的名字, {天赋: 等级})。第一套叫 mining，第二套叫 mining_2。"""
    data = member.get("skill_tree") or {}
    slot = max(1, to_int((data.get("selected_skill_tree_slot") or {}).get(skill)) or 1)
    where = skill if slot == 1 else f"{skill}_{slot}"
    return slot, where, (data.get("nodes") or {}).get(where) or {}


def tree_ctx(kind: str, member: dict[str, Any]) -> dict[str, Any] | None:
    """整棵树；玩家没有开放资料或还没解锁时返回 None。"""
    about, data = KINDS[kind], member.get("skill_tree") or {}
    skill = about["skill"]
    if not isinstance((data.get("nodes") or {}).get(skill), dict):
        return None
    slot, where, have = in_use(member, skill)
    table = load("game")[f"{kind}_xp"]
    xp = float((data.get("experience") or {}).get(skill) or 0)
    level = lv.tier_level(xp, table)
    start, need = sum(table[:level]), table[level] if level < len(table) else 0
    ability, nodes = str((data.get("selected_ability") or {}).get(where) or ""), []
    for key, n in load("trees")[kind].items():
        now = min(n["max"], to_int(have.get(key)))
        nxt = cost(n, now)
        powder = _core_powder(kind, now) if n["powder"] == "core" else n["powder"]
        rest = [cost(n, i) for i in range(max(1, now), n["max"])]
        nodes.append({
            "key": key, "name": n["name"], "x": n["at"][0], "y": n["at"][1], "level": now, "max": n["max"], "ability": bool(n.get("ability")), "selected": key == ability, "core": key == about["core"],
            "on": have.get(f"toggle_{key}") is not False, "effect": effect(n, max(1, now)), "next_cost": nxt, "powder": about["powders"][powder][0], "to_max": None if None in rest or n["powder"] == "core" else sum(r for r in rest if r),
        })  # fmt: skip
    return {
        "kind": kind, "name": about["name"], "en": about["en"], "icon": about["icon"], "tier": level, "tier_max": len(table), "xp": round(xp), "xp_left": round(start + need - xp) if need else 0,
        "pct": round((xp - start) / need * 100, 1) if need else 100.0, "slot": slot, "tokens": to_int((data.get("tokens_spent") or {}).get(about["token"] if slot == 1 else f"{about['token']}_{slot}")),
        "powders": _powders(kind, member, slot), "nodes": nodes, "unlocked": sum(n["level"] > 0 for n in nodes), "maxed": sum(n["level"] >= n["max"] for n in nodes),
        "ability": next((n["name"] for n in nodes if n["selected"]), ""),
    }  # fmt: skip

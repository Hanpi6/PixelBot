"""RTCA：职业平均到 50 级还要打几把 M7；地牢等级到 50 还要打几把 F7 或 M7。最近 24 小时打了几把。
/etc：到指定的地牢等级，每一层各要打几把。

经验加成从玩家自己的存档里读取：精粹商店、Hecatomb 附魔、Scarf 护符、Catacombs Graduate 属性（Scarf 碎片）。
计算参数在 app/gamedata/dungeons.json 的 rtca 里。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from app.gamedata import load
from app.services.skyblock import leveling as lv
from app.services.skyblock.nbt import parse_container_items

_MAX_RUNS = 200_000


def _containers(member: dict[str, Any]):
    """按最可能找到 Hecatomb 的顺序给出容器，找到满级就不用解析后面的。"""
    inv = member.get("inventory") or {}
    yield (inv.get("inv_armor") or {}).get("data")
    for layout in ((member.get("loadout") or {}).get("armor") or {}).values():
        for slot in (layout or {}).values() if isinstance(layout, dict) else ():
            if isinstance(slot, dict):
                yield slot.get("data")
    for name in ("wardrobe_contents", "inv_contents", "ender_chest_contents", "personal_vault_contents"):
        yield (inv.get(name) or {}).get("data")
    for bag in (inv.get("backpack_contents") or {}).values():
        if isinstance(bag, dict):
            yield bag.get("data")


def _shard_level(member: dict[str, Any], shard: dict[str, Any]) -> int:
    stacks = (member.get("attributes") or {}).get("stacks") or {}
    return lv.attribute_level(shard["rarity"], max((int(v or 0) for k, v in stacks.items() if str(k).lower().removesuffix("_new") in shard["keys"]), default=0))


def read_boosts(member: dict[str, Any]) -> dict[str, Any]:
    """读取玩家的职业经验加成。返回 {"shared": 所有职业共用的加成, "classes": {职业: 加成}, "parts": 给玩家看的明细, "closed": 没有开放物品栏 API，读不到身上的加成}"""
    cfg, classes = load("dungeons")["rtca"], load("dungeons")["classes"]
    parts: list[dict[str, Any]] = []

    hecatomb, top = 0, len(cfg["hecatomb"])
    for data in _containers(member):
        for item in parse_container_items(data) if data else ():
            hecatomb = max(hecatomb, int((item.get("enchantments") or {}).get("hecatomb") or 0))
        if hecatomb >= top:
            break
    hecatomb_bonus = cfg["hecatomb"][min(hecatomb, top) - 1] * cfg["hecatomb_s_plus"] if hecatomb else 0.0
    parts.append({"name": "Hecatomb", "level": hecatomb, "max": top, "bonus": hecatomb_bonus})

    bag = ((member.get("inventory") or {}).get("bag_contents") or {}).get("talisman_bag") or {}
    owned = {str(i.get("item_id") or "").upper() for i in parse_container_items(bag.get("data"))} if bag.get("data") else set()
    scarf = max((v for k, v in cfg["accessories"].items() if k in owned), key=lambda v: v["bonus"], default=None)
    parts.append({"name": scarf["name"] if scarf else "Scarf 护符", "level": None if scarf else 0, "max": None, "bonus": scarf["bonus"] if scarf else 0.0})

    grad = cfg["graduate"]
    level = _shard_level(member, grad)
    parts.append({"name": "Graduate 碎片", "level": level, "max": len(load("game")["attribute_levels"][grad["rarity"]]), "bonus": level * grad["per_level"]})

    perks = (member.get("player_data") or {}).get("perks") or member.get("perks") or {}
    per_class = {k: min(5, int(perks.get(c["perk"]) or 0)) * cfg["perk_per_level"] for k, c in classes.items()}
    low, high = min(per_class.values()), max(per_class.values())
    parts.append({"name": "职业精粹", "level": None, "max": None, "bonus": high, "bonus_min": low, "bonus_max": high})
    # 地牢经验的加成是另一套：专家戒指、Hecatomb、Explorer 碎片
    explorer = _shard_level(member, cfg["explorer"])
    ring = "CATACOMBS_EXPERT_RING" in owned
    cata = {"ring": ring, "hecatomb": cfg["hecatomb"][min(hecatomb, top) - 1] if hecatomb else 0.0, "explorer": explorer * cfg["explorer"]["per_level"]}
    cata_parts = [{"name": "专家戒指", "level": None, "max": None, "bonus": cfg["cata"]["ring"] if ring else 0.0}, {"name": "Hecatomb", "level": hecatomb, "max": top, "bonus": cata["hecatomb"]},
                  {"name": "Explorer 碎片", "level": explorer, "max": len(load("game")["attribute_levels"][cfg["explorer"]["rarity"]]), "bonus": cata["explorer"]}]  # fmt: skip
    return {"shared": sum(p["bonus"] for p in parts[:3]), "classes": per_class, "parts": parts, "cata": cata, "cata_parts": cata_parts, "closed": not member.get("inventory")}


def runs_to_average(class_xp: dict[str, float], base_xp: float, boosts: dict[str, Any]) -> dict[str, Any] | None:
    """每把都用离目标最远的职业，直到全部达到。返回 {"total", "per_class", "xp_per_run"}，把数太多时返回 None。"""
    cfg = load("dungeons")["rtca"]
    goal = float(sum(lv.DUNGEON_XP_INC[: cfg["target"]]))
    names = list(load("dungeons")["classes"])
    gain = {c: base_xp * (1 + boosts["shared"] + boosts["classes"].get(c, 0.0)) for c in names}
    left = {c: max(0.0, goal - float(class_xp.get(c) or 0)) for c in names}
    runs = dict.fromkeys(names, 0)
    total = 0
    while True:
        play = max(names, key=left.__getitem__)
        if left[play] <= 0:
            break
        if total >= _MAX_RUNS:
            return None
        total += 1
        runs[play] += 1
        for c in names:
            left[c] -= gain[c] if c == play else gain[c] * cfg["passive"]
    return {"total": total, "per_class": runs, "xp_per_run": max(gain.values())}


def cata_xp(base_xp: float, completions: int, boosts: dict[str, Any], cap: int = 0, *, daily: bool = False) -> float:
    """打一把（S+）得到的地牢经验。同一楼层打得越多，加成越高，最多算 cap 次。daily：是当天的前 5 场。

    boosts["cata"] 里可以有 mayor（市长的加成）和 extra（自己填写的加成，乘在最后）。
    """
    cfg, b = load("dungeons")["rtca"]["cata"], boosts["cata"]
    n = min(completions, cap or cfg["runs_cap"])
    per_run = (cfg["per_run_ring"] if b["ring"] else cfg["per_run"]) + b["hecatomb"] / 50
    mayor = b["mayor"] + n / 100 if b.get("mayor") else 0
    rate = cfg["base"] + (cfg["ring"] if b["ring"] else 0) + b["hecatomb"] + b["explorer"] + n * per_run + mayor + (cfg["daily"] if daily else 0)
    return math.ceil(round(base_xp * rate * (1 + b.get("extra", 0)), 3))


def runs_to_cata(left: float, base_xp: float, completions: int, boosts: dict[str, Any], cap: int = 0, *, daily: bool = False) -> dict[str, Any]:
    """还差 left 地牢经验时，这一层要打几把。返回 {"total", "xp_per_run"}"""
    cap, total = cap or load("dungeons")["rtca"]["cata"]["runs_cap"], 0
    while left > 0 and completions + total < cap:
        left -= cata_xp(base_xp, completions + total, boosts, cap, daily=daily)
        total += 1
    full = cata_xp(base_xp, cap, boosts, cap, daily=daily)
    return {"total": total + max(0, math.ceil(left / full)), "xp_per_run": full}


def rtca(summary: dict[str, Any], member: dict[str, Any]) -> dict[str, Any]:
    """给 /dungeon 用：职业平均 50 要打几把 M7；地牢还没到 50 级时，再算 F7 和 M7 各要几把。"""
    cfg, boosts = load("dungeons")["rtca"], read_boosts(member)
    floors = cfg["floors"]
    xp = {k: c.get("xp") or 0 for k, c in (summary.get("dungeon_classes") or {}).items()}
    plan = runs_to_average(xp, floors["M7"], boosts) or {"total": None, "per_class": {}, "xp_per_run": floors["M7"] * (1 + boosts["shared"] + max(boosts["classes"].values()))}
    done = {f["name"]: f.get("completions") or 0 for f in [*(summary.get("dungeon_floors") or []), *(summary.get("master_floors") or [])]}
    left = float(sum(lv.DUNGEON_XP_INC[: cfg["target"]])) - float((summary.get("catacombs_detail") or {}).get("xp") or 0)
    cata = {"left": left, "runs": [{"floor": f, **runs_to_cata(left, floors[f], done.get(f, 0), boosts)} for f in ("F7", "M7")], "boosts": boosts["cata_parts"]} if left > 0 else None
    return {"target": cfg["target"], "plans": [{"floor": "M7", **plan}], "boosts": boosts["parts"], "cata": cata, "closed": boosts["closed"]}


MAX_TARGET = 500  # /etc 最高可以填写的等级


def mayor_boost(mayor: dict[str, Any] | None) -> tuple[str, float]:
    """市长给的地牢经验加成：(名字, 比例)。例如 Derpy 的「+50% more skill experience」。"""
    perks = [(mayor["name"], p["description"]) for p in mayor["perks"]] if mayor else []
    if mayor and mayor["minister"]:
        perks.append((mayor["minister"]["name"], mayor["minister"]["perk_description"]))
    found = [(name, int(m[1]) / 100) for name, text in perks if (m := re.search(r"(\d+)% (?:more )?(?:skill exp|dungeon exp)", text, re.I))]
    return max(found, key=lambda x: x[1], default=("", 0.0))


def to_cata(summary: dict[str, Any], member: dict[str, Any], target: int, mayor: dict[str, Any] | None = None, extra: float = 0) -> dict[str, Any]:
    """/etc：到 target 级还差多少地牢经验，每一层各要打几把。50 级以后每级 2 亿。extra 是自己填写的加成，30 表示 +30%。"""
    boosts, cfg = read_boosts(member), load("dungeons")["rtca"]["cata"]
    name, bonus = mayor_boost(mayor)
    boosts["cata"] |= {"mayor": bonus, "extra": extra / 100}
    parts = [*boosts["cata_parts"], *([{"name": f"市长 {name}", "level": None, "max": None, "bonus": bonus}] if bonus else []), *([{"name": "手动填写", "level": None, "max": None, "bonus": extra / 100}] if extra else [])]
    goal = sum(lv.DUNGEON_XP_INC[:target]) + max(0, target - len(lv.DUNGEON_XP_INC)) * lv.DUNGEON_OVERFLOW_XP
    xp = float((summary.get("catacombs_detail") or {}).get("xp") or 0)
    done = {"入口" if f.get("floor") == 0 else f["name"]: f.get("completions") or 0 for f in [*(summary.get("dungeon_floors") or []), *(summary.get("master_floors") or [])]}
    left, floors = max(0.0, goal - xp), []
    for floor, (base, cap) in cfg["floors"].items() if left else ():
        had = done.get(floor, 0)
        first = runs_to_cata(left, base, had, boosts, cap, daily=True)
        floors.append({"name": floor, "completions": had, **runs_to_cata(left, base, had, boosts, cap), "days": math.ceil(first["total"] / 5)})
    now = lv.dungeon_level(xp)
    return {"target": target, "xp": xp, "goal": goal, "left": left, "level": now["overflow_level"], "progress": now["overflow_progress"], "boosts": parts, "to_floors": floors, "closed": boosts["closed"]}


_DAY = 86_400_000


def recent_runs(member: dict[str, Any], now: int) -> dict[str, Any] | None:
    """最近 24 小时通关几把。now 和返回的时间都是毫秒；完全没有资料时返回 None。

    主要看官方的通关记录 dungeons.treasures.runs（就是 Croesus 的宝箱记录，保留约 4 天，开过箱也还在），每一把都有完成时间。
    记录读不到，或者比官方的今日场次 dungeons.daily_runs 还少时，改用今日场次；它固定在 UTC 0 点重置，显示时换算到后台设置的时区。
    返回 {"source": "runs" 或 "daily", "total", "floors": [{name, runs}], "last": 最近一把的时间, "today": 今日场次或 None, "reset": 下次重置的时间}
    """
    info = member.get("dungeons") or {}
    runs, daily = (info.get("treasures") or {}).get("runs"), info.get("daily_runs") or {}
    if not isinstance(runs, list) and not daily:
        return None
    day = now // _DAY  # current_day_stamp 是从 1970 年算起的第几天
    today = None
    if daily:
        today = int(daily.get("completed_runs_count") or 0) if daily.get("current_day_stamp") == day else 0
    seen: dict[Any, tuple[int, str]] = {}
    for r in runs if isinstance(runs, list) else ():
        prefix = {"catacombs": "F", "master_catacombs": "M"}.get(str(r.get("dungeon_type")))
        done, tier = int(r.get("completion_ts") or 0), int(r.get("dungeon_tier") or 0)
        if prefix and now - _DAY < done <= now + 300_000:  # 服务器时间可能差几分钟
            seen[r.get("run_id") or done] = (done, f"{prefix}{tier}" if tier else "入口")
    out = {"today": today, "reset": (day + 1) * _DAY}
    if not isinstance(runs, list) or (today or 0) > sum(t >= day * _DAY for t, _ in seen.values()):
        return {**out, "source": "daily", "total": today, "floors": [], "last": None}
    floors = Counter(name for _, name in seen.values())
    order = sorted(floors.items(), key=lambda kv: (-kv[1], kv[0]))
    return {**out, "source": "runs", "total": len(seen), "floors": [{"name": k, "runs": n} for k, n in order], "last": max((t for t, _ in seen.values()), default=None)}

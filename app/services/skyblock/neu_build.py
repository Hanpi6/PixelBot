"""把 NEU 资料库的内容整理成 app/gamedata 用的三个文件，不联网、不读写文件。下载和替换见 app/services/neu.py。

    accessories.json  /missing 的护符：稀有度、同一系列、合成材料、使用条件（条件、能不能交易来自 Hypixel 官方物品资料）
    xp_costs.json     /expguide 计算「要花多少金币」：Minion 每一级的材料、博物馆套装、精粹商店、堆肥机、地块、属性碎片
    trees.json        /hotm 和 /hotf 的天赋位置、上限、升级费用和数值

手写的部分（各文件的 manual、how、slots 等，以及天赋的中文说明）从旧资料照抄。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

Source = Callable[[str], Any]  # 文件路径（constants/misc.json、items/编号.json）→ 内容，没有时是 None
CONSTANTS = ("attribute_shards", "essenceshops", "garden", "hotflayout", "hotmlayout", "misc", "museum")
NAMES = ("accessories", "xp_costs", "trees")
_ITEM_KEYS = ("displayname", "recipe", "recipes")
_OFFICIAL_KEYS = ("name", "tier", "soulbound", "can_auction", "can_trade", "can_recombobulate", "requirements", "obtainment", "rift_obtainment")


def slim(path: str, data: dict[str, Any]) -> dict[str, Any]:
    """只留会用到的内容。"""
    return {k: data[k] for k in _ITEM_KEYS if k in data} if path.startswith("items/") else data


def official_accessories(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Hypixel 官方物品表里的护符。"""
    return {i["id"]: {k: i[k] for k in _OFFICIAL_KEYS if k in i} for i in items if i.get("category") == "ACCESSORY" and i.get("id")}


def wanted(path: str, official: dict[str, Any]) -> bool:
    """这个文件会不会用到。"""
    folder, _, name = path.removesuffix(".json").partition("/")
    return name in CONSTANTS if folder == "constants" else name in official or bool(re.fullmatch(r"\w+_GENERATOR_\d+", name))


# ============ 天赋的算式 ============
# NEU 用 lisp 写费用和数值，例如 (pow (+ level 2) 3)。这里算出来再存，机器人不需要认得这种写法


def _parse(text: str) -> Any:
    stack: list[list[Any]] = [[]]
    for tok in re.findall(r'\(|\)|"[^"]*"|[^\s()]+', text):
        if tok == "(":
            stack.append([])
        elif tok == ")":
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(tok)
    return stack[0][0] if stack[0] else 0


def _run(node: Any, env: dict[str, float]) -> Any:
    if isinstance(node, str):
        if node.startswith('"'):
            return float(node.strip('"'))
        return env[node] if node in env else node if node.isupper() else float(node)
    if not isinstance(node, list):
        return node
    op = node[0]
    if op == "if":
        return _run(node[2] if _run(node[1], env) else node[3], env)
    args = [_run(n, env) for n in node[1:]]
    if op == "list.new":
        return args
    if op == "list.at":
        return args[0][min(int(args[1]), len(args[0]) - 1)]
    return {
        "+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b, "/": lambda a, b: a / b, "pow": lambda a, b: a**b, "=": lambda a, b: a == b, "lt": lambda a, b: a < b,
        "gt": lambda a, b: a > b, "id": lambda a: a, "floor": lambda a: a // 1, "round": lambda a: round(a), "round-decimals": lambda a, n: round(a, int(n)), "min": min, "max": max,
    }[op](*args)  # fmt: skip


def _values(expr: str, top: int, **env: float) -> list[float]:
    """1 级到满级的数值。"""
    tree = _parse(expr)
    return [round(float(_run(tree, {"level": n, "potm": 0, "hotm": 1, **env})), 2) for n in range(1, top + 1)]


def _short(values: list[float]) -> Any:
    """等差的只存 [第一级, 每级增加]，其他的存整张表。"""
    if len(values) == 1:
        return values
    step = (values[-1] - values[0]) / (len(values) - 1)
    return [values[0], round(step, 4)] if all(abs(values[0] + step * i - v) < 0.06 for i, v in enumerate(values)) else {"table": values}


def _tree(neu: Source, kind: str, old: dict[str, Any]) -> dict[str, Any]:
    source = neu(f"constants/{kind}layout.json")[kind]["perks"]
    out = {}
    for key, p in source.items():
        top, lore = p["maxLevel"], json.dumps(p["lore"], ensure_ascii=False)
        cost = re.fullmatch(r"\(pow \(\+ level (\d+)\) ([\d.]+)\)", p.get("cost") or "")
        stats = [_short(_values(v, top)) for k, v in p.items() if k.startswith("stat") and isinstance(v, str)]
        node: dict[str, Any] = {"name": p["name"], "at": [p["x"], p["y"]], "max": top}
        node["powder"] = p["powder"] if p["powder"].isupper() else "core"
        if "Pickaxe Ability:" in lore or p.get("isAbility"):
            node["ability"] = True
        if cost:
            node["cost"] = [int(cost[1]), float(cost[2])]
        elif "list.at" in (p.get("cost") or ""):
            node["costs"] = [int(v) for v in _values(p["cost"], top - 1)]
        if stats:
            node["stats"] = stats
        node |= {"text": "", **{k: v for k, v in old.get(key, {}).items() if k in ("text", "levels")}}
        out[key] = node
    return out


# ============ 费用 ============


def _recipe(item: dict[str, Any], forge: bool = False) -> dict[str, int]:
    """合成材料：{物品: 数量}。NEU 有 recipe（九宫格）和 recipes（其他方式）两种写法。"""
    grids = [item["recipe"]] if item.get("recipe") else [r for r in item.get("recipes", []) if r.get("type") in (None, "crafting")]
    need: dict[str, int] = {}
    if grids:
        cells = [v for k, v in grids[0].items() if re.fullmatch(r"[ABC][123]", k) and v]
    else:
        trade = next((r for r in item.get("recipes", []) if r.get("type") in ("npc_shop", "forge") and (forge or r["type"] != "forge")), {})
        cells = trade.get("cost") or trade.get("inputs") or []
    for cell in cells:
        name, _, n = str(cell).partition(":")
        need[name.replace("-", ":")] = need.get(name.replace("-", ":"), 0) + int(float(n or 1))
    return need


_CHEAP = {"WOOD_AXE", "WOOD_SWORD", "WOOD_HOE", "WOOD_SPADE", "WOOD_PICKAXE", "FISHING_ROD"}  # 几个金币的工具，市场没有价格


def _minions(neu: Source) -> dict[str, Any]:
    names = neu("constants/misc.json")["minions"]
    out = {}
    for gen, top in sorted(names.items()):
        while neu(f"items/{gen}_{top + 1}.json"):  # misc.json 的上限可能写少了，例如 Copper 写 11，实际有 12 级
            top += 1
        tiers = []
        for n in range(1, top + 1):
            item = neu(f"items/{gen}_{n}.json") or {}
            need = {k: v for k, v in _recipe(item).items() if not k.startswith(f"{gen}_") and k not in _CHEAP}
            tiers.append(need or None)
        name = re.sub(r"§.", "", (neu(f"items/{gen}_1.json") or {"displayname": gen})["displayname"]).removesuffix(" I")
        out[gen.removesuffix("_GENERATOR")] = {"name": name, "tiers": tiers}
    return out


def _costs(neu: Source, manual: dict[str, Any]) -> dict[str, Any]:
    table = lambda name: neu(f"constants/{name}.json")  # noqa: E731
    museum, garden = table("museum"), table("garden")
    composter = {
        name: [[{k.upper(): v for k, v in lv["items"].items()}, lv["copper"]] for _, lv in sorted(tiers.items(), key=lambda t: int(t[0]))]
        for name, tiers in garden["composter_upgrades"].items()
    }  # fmt: skip
    return {
        **manual,
        "minions": {k: v for k, v in (_minions(neu) | manual["manual"]["minions"]).items() if k not in manual["manual"]["minions_removed"]},
        "museum_sets": {k: v for k, v in sorted(museum["sets_to_items"].items()) if k in museum["itemToXp"]},
        "essence": {shop: {k: [p["name"], p["costs"]] for k, p in perks.items()} for shop, perks in table("essenceshops").items()},
        "composter": composter,
        "crop_copper": garden["crop_upgrades"],
        "plots": [[c["item"], c["amount"]] for group in garden["plot_costs"].values() for c in group],
        "attribute_shards": {a["internalName"].replace("ATTRIBUTE_SHARD_", "").split(";")[0].lower(): a["bazaarName"] for a in table("attribute_shards")["attributes"]},
    }


_NEEDS = {"SLAYER": "slayer_boss_type", "HEART_OF_THE_MOUNTAIN": ""}


def _accessories(neu: Source, manual: dict[str, Any], official: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """每个护符一行：名称、稀有度、系列、合成材料、使用条件、是否绑定。官方资料没有写稀有度的都是 COMMON（和 NEU 的说明核对过）。"""
    misc = neu("constants/misc.json")
    recipes: dict[str, dict[str, int]] = {}
    forged = set()
    for i in sorted(official):  # 顺序固定，系列的归类才不会每次不同
        if item := neu(f"items/{i}.json"):
            recipes[i] = _recipe(item, forge=True)
            if any(r.get("type") == "forge" for r in item.get("recipes", [])):
                forged.add(i)
    links = [(low, high) for low, highs in misc["talisman_upgrades"].items() for high in highs]
    links += [(low, high) for high, need in recipes.items() for low in need if low in official]  # NEU 漏掉的（Fish Affinity、Wolf Artifact），看配方就知道
    family: dict[str, str] = {}

    def root(i: str) -> str:
        while family.get(i, i) != i:
            i = family[i]
        return i

    for low, high in links:
        if low in official and high in official:
            family[root(high)] = root(low)
    rows = {}
    for i, item in sorted(official.items()):
        known = recipes.get(i) or item.get("obtainment") or item.get("rift_obtainment")
        if i in misc["ignored_talisman"] or not known:
            continue  # 不计魔法力量、还没推出或已经拿不到的
        need = next(iter(item.get("requirements") or []), {})
        kind = need.get("type")
        rows[i] = {
            "name": item["name"], "tier": item.get("tier") or "COMMON", "family": root(i),
            **({"craft": recipes[i]} if recipes.get(i) else {}), **({"forge": 1} if i in forged else {}),
            **({"bound": 1} if item.get("soulbound") or item.get("can_auction") is False or item.get("can_trade") is False else {}),
            **({"no_recomb": 1} if item.get("can_recombobulate") is False else {}),
            **({"need": [need.get(_NEEDS[kind]) or "hotm", need.get("level") or need.get("tier")]} if kind in _NEEDS else {}),
        }  # fmt: skip
    return {**manual, "ignored": sorted(set(official) - set(rows)), "items": rows}


def build(neu: Source, official: dict[str, dict[str, Any]], old: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """{文件名: 新内容}。old 是现在的三个文件。"""
    trees = old["trees"]
    return {
        "accessories": _accessories(neu, {k: v for k, v in old["accessories"].items() if k not in ("ignored", "items")}, official),
        "xp_costs": _costs(neu, {k: old["xp_costs"][k] for k in ("_说明", "manual") if k in old["xp_costs"]}),
        "trees": {**{k: v for k, v in trees.items() if k not in ("hotm", "hotf")}, **{k: _tree(neu, k, trees.get(k, {})) for k in ("hotm", "hotf")}},
    }


def problems(new: dict[str, dict[str, Any]], old: dict[str, dict[str, Any]]) -> list[str]:
    """不能用来替换的原因。内容突然变少，多半是下载不完整或 NEU 改了格式。"""
    bad = []
    for name in NAMES:
        for key, was in old[name].items():
            now = new[name].get(key)
            if type(now) is not type(was):
                bad.append(f"{name}.{key} 的格式变了")
            elif isinstance(was, (dict, list)) and key != "ignored" and len(now) < len(was) * 0.95:
                bad.append(f"{name}.{key} 从 {len(was)} 项变成 {len(now)} 项")
    items = new["accessories"].get("items") or {}
    bad += [f"护符 {i} 的资料不完整" for i, x in items.items() if x["family"] not in items or not all(n > 0 for n in x.get("craft", {}).values())]
    for gen, was in old["xp_costs"]["minions"].items():
        now = (new["xp_costs"].get("minions") or {}).get(gen)  # 整个移除的是游戏更新
        if now and (len(now["tiers"]) < len(was["tiers"]) or sum(map(bool, now["tiers"])) < sum(map(bool, was["tiers"]))):
            bad.append(f"{was['name']} 少了几级")
    bad += [f"天赋 {k} 的资料不完整" for kind in ("hotm", "hotf") for k, n in (new["trees"].get(kind) or {}).items() if not n.get("name") or n.get("max", 0) < 1]
    return bad

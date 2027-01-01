"""SkyBlock 经验的通用算法。

每一项怎么算写在 app/gamedata/sbxp.json 的 from 里，这里只提供算法，不出现任何具体项目的名字。
游戏更新时先看能不能用现有的算法描述；真的不行才在这里加一种，并同时补上 docs/游戏更新指南.md 的说明。

规则 = {"calc": 算法, "path": 从存档哪里读, 其他参数}。一项可以有多条规则，结果相加。

path 的写法：
    "leveling.highest_pet_score"            存档里的位置，用点分开；数组和名单也可以
    "player_data.garden_chips.*"            * 是每一个键，逐个计算再相加
    "garden:unlocked_plots_ids"             前面加 garden: 是花园资料，museum: 是博物馆
    {"first": [a, b]}                       依次找，用第一个有的
    {"sum": [a, b]}、{"max": [a, b]}        相加、取最大
    {"path": a, "times": 2}                 乘以倍数
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from typing import Any

from app.core.numbers import to_int
from app.gamedata import load
from app.services.skyblock import leveling as lv

_WORDS = {"ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5, "SIX": 6, "SEVEN": 7, "EIGHT": 8, "NINE": 9, "TEN": 10}
_SOFT = 600_000  # powder：到这里为止是固定比例


def table(ref: Any) -> Any:
    """参数可以直接写数值，也可以写表的名字：先找 sbxp_tables.json，再找 game.json。"""
    if not isinstance(ref, str):
        return ref
    for name in ("sbxp_tables", "game"):
        if ref in load(name):
            return load(name)[ref]
    raise KeyError(f"没有叫 {ref} 的表")


# ============ 读存档 ============


def _walk(data: Any, parts: list[str], key: str = "", box: Any = None) -> Iterator[tuple[str, Any, Any]]:
    """依次给出 (第一个 * 对应的键, 值, * 所在的整个对象)。"""
    for i, part in enumerate(parts):
        if part == "*":
            for k, v in data.items() if isinstance(data, dict) else ():
                yield from _walk(v, parts[i + 1 :], key or str(k), box if key else data)
            return
        data = data.get(part) if isinstance(data, dict) else None
    if data is not None:
        yield key, data, box


def find(src: dict[str, Any], path: str) -> list[tuple[str, Any, Any]]:
    """src：{"member": 存档, "garden": 花园, "museum": 已捐赠的物品}"""
    root, _, rest = path.rpartition(":")
    data = src.get(root or "member")
    return [] if data is None else [("", data, None)] if not rest else list(_walk(data, rest.split(".")))


def values(src: dict[str, Any], expr: Any) -> list[tuple[str, Any, Any]]:
    if isinstance(expr, str):
        return find(src, expr)
    if "path" in expr:
        return [(k, float(v or 0) * expr.get("times", 1), box) for k, v, box in values(src, expr["path"])]
    parts = [values(src, e) for e in expr.get("first") or expr.get("sum") or expr.get("max")]
    if "first" in expr:
        return next((p for p in parts if p), [])
    numbers = [float(p[0][1] or 0) for p in parts if p]
    return [("", (sum if "sum" in expr else max)(numbers), None)] if numbers else []


def _wanted(rule: dict[str, Any], key: str) -> bool:
    """only：只算这些键；skip：不算这些键；keys：键要以它开头。"""
    return (key in table(rule["only"]) if "only" in rule else True) and key not in rule.get("skip", ()) and key.startswith(rule.get("keys", ""))


def readable(src: dict[str, Any], expr: Any) -> bool:
    """有这份资料时，里面没写的就是还没开始做，算 0。空的 {} 当作没有资料（玩家关闭了 API 时就是这样）。"""
    if isinstance(expr, str) and expr.endswith(":"):
        return src.get(expr[:-1]) is not None
    return any(v != {} for _, v, _ in values(src, expr))


# ============ 算法 ============
# 参数是 (规则, 资料来源)，返回经验；完全没有资料时返回 None

Calc = Callable[[dict[str, Any], dict[str, Any]], "float | None"]


def _each(rule: dict[str, Any], src: dict[str, Any], score: Callable[[str, Any, Any], float | None]) -> float | None:
    got = [score(k, v, box) for k, v, box in values(src, rule["path"]) if _wanted(rule, k)]
    got = [x for x in got if x is not None]
    return sum(got) if got else None


def per_level(level: int, steps: list[Any]) -> int:
    """steps：每一级的经验 [35, 45, …]，或者分段 [[10, 5], [25, 10]]（1–10 级每级 5，11–25 级每级 10）。"""
    if steps and isinstance(steps[0], list):
        total, before = 0, 0
        for upto, xp in steps:
            total += max(0, min(level, upto) - before) * xp
            before = upto
        return total
    return sum(steps[: max(0, level)])


def count(rule: dict[str, Any], src: dict[str, Any]) -> float | None:
    """每 per 个给 xp。as：number 数值（默认）、len 名单的长度、yes 大于 0 就算 1 个；is：等于这个值才算 1 个。add 先加减，cap 最多算到几个。"""

    def score(_k: str, v: Any, _b: Any) -> float:
        kind = rule.get("as", "number")
        n = int(v == rule["is"]) if "is" in rule else len(v or ()) if kind == "len" else int(to_int(v) > 0) if kind == "yes" else to_int(v)
        n = max(0, n + rule.get("add", 0))
        return min(n, rule.get("cap", n)) // rule.get("per", 1) * rule["xp"]

    return _each(rule, src, score)


def steps(rule: dict[str, Any], src: dict[str, Any]) -> float | None:
    """读到的就是等级，每一级的经验看 steps。"""
    return _each(rule, src, lambda _k, v, _b: per_level(to_int(v), table(rule["steps"])))


def curve_level(name: Any, key: str, value: Any, src: dict[str, Any], alias: dict[str, str]) -> int | None:
    if name == "skill":  # 上限可能要玩家自己解锁
        return lv.skill_level(key, to_int(value), lv.skill_caps(src.get("member")))["level"] if key in lv.SKILL_NAMES else None
    if name == "slayer":
        return lv.slayer_level(key, value)["level"] if key in lv.SLAYERS else None
    if name == "dungeon":
        return lv.dungeon_level(value)["level"]
    curve = table(name)
    if isinstance(curve, dict):
        curve = curve.get(alias.get(key, key))
    return lv.tier_level(to_int(value), curve) if curve else None


def level(rule: dict[str, Any], src: dict[str, Any]) -> float | None:
    """读到的是经验，先用 curve 换成等级，再按 steps 给。

    curve：skill、slayer、dungeon，或者一张「每一级需要多少」的表；表也可以按键分开，alias 是键的别名。
    """
    alias = table(rule.get("alias", {}))

    def score(k: str, v: Any, _b: Any) -> float | None:
        got = curve_level(rule["curve"], k, v, src, alias)
        return None if got is None else per_level(got, table(rule["steps"]))

    return _each(rule, src, score)


def _xp_list(rule: dict[str, Any], n: int) -> list[int]:
    return rule["xp"] if isinstance(rule["xp"], list) else [rule["xp"]] * n


def milestones(rule: dict[str, Any], src: dict[str, Any]) -> float | None:
    """数值每达到 need 里的一个，就给对应的 xp（一个数字，或和 need 一样长的数组）。"""
    need = table(rule["need"])
    return _each(rule, src, lambda _k, v, _b: sum(xp for n, xp in zip(need, _xp_list(rule, len(need))) if to_int(v) >= n))


def together(rule: dict[str, Any], src: dict[str, Any]) -> float | None:
    """里程碑要同时满足几个条件：need 是 [{键: 数量}]。"""
    need = table(rule["need"])
    return _each(rule, src, lambda _k, v, _b: sum(xp for n, xp in zip(need, _xp_list(rule, len(need))) if all(to_int((v or {}).get(k)) >= c for k, c in n.items())))


def _number(name: str) -> int:
    last = str(name).rsplit("_", 1)[-1]
    return _WORDS.get(last, to_int(last))


def ids(rule: dict[str, Any], src: dict[str, Any]) -> float | None:
    """名单里每个不同的编号给 xp；或者看编号结尾的数字，按 steps 给那一级的经验。prefix：编号要以它开头。team：合并全队的名单。"""
    members = src["team"] if rule.get("team") else [src["member"]]
    names = {str(n) for m in members for _, v, _ in find({"member": m}, rule["path"]) for n in v or ()}
    if not names:
        return None
    names = {n for n in names if n.startswith(rule.get("prefix", ""))}
    if "steps" not in rule:
        return sum(rule["xp"] for n in names if _number(n) > 0 or not rule.get("numbered"))
    each = table(rule["steps"])
    return sum(each[n - 1] for n in map(_number, names) if 0 < n <= len(each))


def powder(rule: dict[str, Any], src: dict[str, Any]) -> float | None:
    """累计获得量：前 60 万每 rate 给 1；之后越来越慢，到 cap 为止再给 more。"""

    def score(_k: str, v: Any, _b: Any) -> float:
        total, cap = float(v or 0), rule["cap"]
        curve = lambda x: math.sqrt(1 + 8 * math.sqrt(x + 9)) - 5  # noqa: E731
        over = max(0.0, min(total, cap) - _SOFT) * 1_758_267 / (cap - _SOFT)
        return min(total, _SOFT) // rule["rate"] + rule["more"] * curve(over) / curve(1_758_267)

    return _each(rule, src, score)


def spent(rule: dict[str, Any], src: dict[str, Any]) -> float | None:
    """由等级反推一共花了多少（costs 是升到 2 级、3 级……的费用），全部加起来每 per 给 xp。"""
    costs = table(rule["costs"])
    total = _each(rule, src, lambda _k, v, _b: sum(costs[: max(0, to_int(v) - 1)]))
    return None if total is None else total // rule["per"] * rule["xp"]


def museum(rule: dict[str, Any], src: dict[str, Any]) -> float | None:
    """每件捐赠的物品给多少看 museum 表；捐了高级的，低级的（museum_children）也算捐过。"""
    if src.get("museum") is None:
        return None
    worth, lower, seen = table("museum"), table("museum_children"), set()
    for item in src["museum"]:
        while item and item not in seen:
            seen.add(item)
            item = lower.get(item, "")
    return sum(worth.get(i, 0) for i in seen)


def attributes(rule: dict[str, Any], src: dict[str, Any]) -> float | None:
    """属性等级：每种属性的稀有度看 attributes 表，每级需要的碎片看 game.json 的 attribute_levels。"""
    rarity = {k: r for r, keys in table("attributes").items() for k in keys}
    stacks = {k.lower(): to_int(v) for k, v, _ in values(src, rule["path"])}
    if not stacks:
        return None
    # 游戏改过的属性会多一个「_new」结尾的编号，旧编号停在当时的数量，以新的为准
    current = {k.removesuffix("_new"): n for k, n in sorted(stacks.items(), key=lambda kv: kv[0].endswith("_new"))}
    return sum(lv.attribute_level(rarity[k], n) for k, n in current.items() if k in rarity)


CALCS: dict[str, Calc] = {f.__name__: f for f in (count, steps, level, milestones, together, ids, powder, spent, museum, attributes)}


# ============ 任务名单 ============
# calc 是 task 的规则看 leveling.completed_tasks：一次性的任务做完后，编号会出现在这份名单里


def rules_of(task: dict[str, Any]) -> list[dict[str, Any]]:
    got = task.get("from") or []
    return got if isinstance(got, list) else [got]


def _task_value(rule: dict[str, Any], name: str) -> int | None:
    if not name.startswith(rule["prefix"]) or ("has" in rule and not any(h in name for h in rule["has"])):
        return None
    rest = name[len(rule["prefix"]) :]
    if "names" in rule:
        return rule["names"].get(rest)
    if "ends" in rule:
        return rule["ends"].get(rest.rsplit("_", 1)[-1])
    if "steps" in rule:
        each, i = table(rule["steps"]), _number(rest) - rule.get("start", 1)
        last = rest.rsplit("_", 1)[-1]
        return each[i] if 0 <= i < len(each) and (last.isdigit() or last in _WORDS) else None
    return rule["xp"]


def task_xp(name: str, tasks: list[dict[str, Any]]) -> tuple[str, int] | None:
    """一个编号 → (哪一项, 经验)。前缀长的先看；一样长时，先看写明了名字的。没有规则认得时返回 None。"""
    found = [(r, t["key"]) for t in tasks for r in rules_of(t) if r["calc"] == "task" and name.startswith(r["prefix"])]
    for r, key in sorted(found, key=lambda x: (-len(x[0]["prefix"]), "has" not in x[0], "names" not in x[0])):
        xp = _task_value(r, name)
        if xp is not None:
            return key, xp
    return None


# ============ 检查资料 ============


def limit(task: dict[str, Any]) -> int | None:
    """由规则推算这一项最多有多少。有的规则本身没有上限（例如每个联系人 10），算不出来时返回 None。"""

    def one(r: dict[str, Any]) -> float | None:
        wild = "*" in str(r.get("path", ""))
        calc, each = r["calc"], table(r.get("steps")) if "steps" in r else None
        if calc == "task":
            return sum(r["names"].values()) if "names" in r else None
        if calc == "count":
            if "only" in r and "as" in r:
                return len(table(r["only"])) * r["xp"]
            return r["cap"] // r.get("per", 1) * r["xp"] if "cap" in r and not wild else None
        if wild or calc in ("museum", "attributes", "spent"):
            return None
        if calc in ("steps", "level") or (calc == "ids" and each and "prefix" in r):
            return per_level(10_000, each) if each else None
        if calc in ("milestones", "together"):
            need = table(r["need"])
            return sum(_xp_list(r, len(need))[: len(need)])
        return _SOFT // r["rate"] + r["more"] if calc == "powder" else None

    parts = [one(r) for r in rules_of(task)]
    return round(sum(parts)) if parts and None not in parts else None


_NEEDS = {
    "task": {"prefix"}, "count": {"path", "xp"}, "steps": {"path", "steps"}, "level": {"path", "curve", "steps"}, "milestones": {"path", "need", "xp"}, "together": {"path", "need", "xp"},
    "ids": {"path"}, "powder": {"path", "rate", "cap", "more"}, "spent": {"path", "costs", "per", "xp"}, "museum": set(), "attributes": {"path"},
}  # fmt: skip


def _check_rules(who: str, task: dict[str, Any]) -> list[str]:
    out = []
    for r in rules_of(task):
        if r.get("calc") not in _NEEDS:
            out.append(f"{who} 没有 {r.get('calc')} 这种算法")
        elif miss := _NEEDS[r["calc"]] - set(r):
            out.append(f"{who} 的 {r['calc']} 缺少 {'、'.join(sorted(miss))}")
        for k in ("steps", "need", "costs", "only", "alias"):
            try:
                table(r.get(k))
            except KeyError as e:
                out.append(f"{who}：{e.args[0]}")
    return out


def check() -> list[str]:
    """检查 sbxp.json 有没有写错，返回问题列表。tests 和 scripts/check_gamedata.py 都用它。"""
    data, out = load("sbxp"), []
    tasks = [t for c in data["categories"] for t in c["tasks"]]
    keys = [t["key"] for t in tasks]
    out += [f"项目重复：{k}" for k in sorted({k for k in keys if keys.count(k) > 1})]
    names = [n.lower() for c in data["categories"] for n in {c["name"].lower(), *c["aliases"]}]
    out += [f"类别的叫法重复：{n}" for n in sorted({n for n in names if names.count(n) > 1})]
    for t in tasks:
        who = f"{t['key']}（{t['name']}）"
        if not t.get("how"):
            out.append(f"{who} 没有写 how")
        if not rules_of(t) and not t.get("unread"):
            out.append(f"{who} 没有 from；读不到的要用 unread 写明原因")
        out += _check_rules(who, t)
        if any(who in o for o in out):
            continue
        calculated = limit(t)
        if "max" not in t and calculated is None:
            out.append(f"{who} 算不出上限，要写 max")
        elif calculated is not None and not t.get("least") and t.get("max", calculated) != calculated:
            out.append(f"{who} 的 max 是 {t['max']}，但规则加起来是 {calculated}")
    return out


def max_of(task: dict[str, Any]) -> int:
    return task["max"] if "max" in task else limit(task) or 0

"""SkyBlock 经验进度（/exp）。

存档只给总经验，没有给每一类多少，所以逐项推算。有哪些类别和项目、每一项怎么算、上限，全部在
app/gamedata/sbxp.json（长表在 sbxp_tables.json）；通用算法在 sbxp_rules.py。
/expguide 的具体来源在 xpsteps.py。
游戏更新时通常只改 JSON，步骤见 docs/游戏更新指南.md。

机器人遇到资料里没有的任务编号，或者玩家拿到的超过上限，会记下来，在后台概览提醒（gaps、remember_gaps）。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import structlog

import app.core.persistent_cache as pc
from app.core import wording
from app.gamedata import load
from app.services.skyblock import sbxp_rules as rules

logger = structlog.get_logger("skyblock.sbxp")
_GAPS_KEY, _GAPS_TTL, _GAPS_MAX = "internal:sbxp_gaps", 30 * 86400, 60


def tasks() -> list[dict[str, Any]]:
    return [t for c in load("sbxp")["categories"] for t in c["tasks"]]


def done_tasks(member: dict[str, Any]) -> list[str] | None:
    done = (member.get("leveling") or {}).get("completed_tasks")
    return sorted({str(n) for n in done}) if isinstance(done, list) else None


def earned(member: dict[str, Any], team: list[dict[str, Any]] | None = None, garden: dict[str, Any] | None = None, museum: Iterable[str] | None = None) -> dict[str, float]:
    """每一项已经拿到多少。读不到的不会出现在结果里，不当成 0。

    team：整个合作存档的成员（收集物和 Minion 是全队共用的）；garden、museum 是另外读取的花园资料和已捐赠的物品 ID。
    """
    known, src = tasks(), {"member": member, "team": team or [member], "garden": garden, "museum": None if museum is None else list(museum)}
    done = done_tasks(member)
    listed: dict[str, int] = {}
    for hit in (rules.task_xp(n, known) for n in done or ()):
        if hit:
            listed[hit[0]] = listed.get(hit[0], 0) + hit[1]
    out: dict[str, float] = {}
    for t in known:
        own = rules.rules_of(t)
        parts = [rules.CALCS[r["calc"]](r, src) for r in own if r["calc"] != "task"]
        if done is not None and any(r["calc"] == "task" for r in own):
            parts.append(listed.get(t["key"], 0))
        got = [p for p in parts if p is not None]
        if got:
            out[t["key"]] = round(sum(got))
        elif t.get("zero_if") and rules.readable(src, t["zero_if"]):
            out[t["key"]] = 0
    return out


def progress(member: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """{"total": 总经验, "max": 全部上限, "known": 算得出来的合计, "categories": [{…, earned, max, unknown(读不到的项目数), tasks}]}

    每一项：{"key", "name", "max", "how", "earned": 数字或 None, "about": 是不是约数, "least": 是不是只读得到一部分}
    """
    got = earned(member, **extra)
    categories = []
    for c in load("sbxp")["categories"]:
        items = []
        for t in c["tasks"]:
            top, have = rules.max_of(t), got.get(t["key"])
            if t.get("retired"):  # 游戏已经移除：没拿到过的不显示，拿到过的算满
                if not have:
                    continue
                top = int(have)
            if have is not None and have > top and not t.get("capped") and not t.get("about"):
                top = int(have)  # 玩家已经拿到更多，说明游戏提高了上限，资料还没更新
            items.append({
                "key": t["key"], "name": t["name"], "how": t["how"], "max": top, "earned": None if have is None else min(top, int(have)),
                "about": bool(t.get("about")), "least": bool(t.get("least")),
            })  # fmt: skip
        categories.append({
            **{k: c[k] for k in ("key", "name", "en", "icon")}, "tasks": items, "max": sum(t["max"] for t in items),
            "earned": sum(t["earned"] or 0 for t in items), "unknown": sum(t["earned"] is None for t in items),
        })  # fmt: skip
    return {
        "total": rules.to_int((member.get("leveling") or {}).get("experience")), "max": sum(c["max"] for c in categories),
        "known": sum(c["earned"] for c in categories), "categories": categories,
    }  # fmt: skip


def view(data: dict[str, Any], category: str | None = None) -> dict[str, Any]:
    """把 progress 的结果整理成 /exp 用的变量；写了 category 时再加上这一类的明细。"""

    def with_pct(c: dict[str, Any]) -> dict[str, Any]:
        return {**c, "pct": round(c["earned"] / c["max"] * 100, 1) if c["max"] else 0.0}

    left = [{**t, "category": c["name"], "left": t["max"] - t["earned"]} for c in data["categories"] for t in c["tasks"] if t["earned"] is not None and t["earned"] < t["max"]]
    each = load("game")["sb_level_xp"]
    return {
        "level": data["total"] // each, "to_next": each - data["total"] % each, "total": data["total"], "max": data["max"], "rest": max(0, data["total"] - data["known"]),
        "categories": [{k: v for k, v in with_pct(c).items() if k != "tasks"} for c in data["categories"]],
        "most_left": sorted(left, key=lambda t: -t["left"])[:6],
        "category": next((with_pct(c) for c in data["categories"] if c["key"] == category), None),
    }  # fmt: skip


def museum_level(donated: list[str] | None) -> dict[str, int] | None:
    """博物馆等级：每 100 点博物馆给的 SkyBlock 经验升一级。读不到时返回 None。"""
    xp = rules.museum({}, {"museum": donated})
    return None if xp is None else {"level": int(xp) // load("game")["museum_level_xp"], "donated": len(donated or ()), "xp": int(xp)}


def version() -> str:
    return load("sbxp")["version"]


# 用到本机游戏资料（经验、等级、上限、里程碑、护符等）的查询，结果末尾写明资料对应的游戏版本
VERSIONED = frozenset(
    f"{k}.result"
    for k in ("sb", "skill", "dungeon", "etc", "exp", "expguide", "missing", "hotm", "hotf", "slayer", "pet", "inventory", "museum", "garden", "trophy", "abiphone", "sbextras", "cf", "gtc", "forge", "rift", "safari")
) | {"exp.category"}


def version_note(key: str) -> str:
    return f"游戏资料基于 SkyBlock {version()}" if key in VERSIONED else ""


def category_names() -> list[str]:
    return [c["name"] for c in load("sbxp")["categories"]]


def find_category(word: str) -> str | None:
    low = wording.original(word.strip()).lower()  # 后台改过名称时，也能用新名称查
    return next((c["key"] for c in load("sbxp")["categories"] if low in c["aliases"] or low == c["name"].lower()), None)


# ============ 发现游戏更新 ============


def gaps(member: dict[str, Any], **extra: Any) -> list[dict[str, Any]]:
    """资料可能过时的地方：[{"kind": "id", "name": 不认识的任务编号}, {"kind": "max", "name": 项目, "have": 拿到多少, "max": 资料里的上限}]"""
    known, got = tasks(), earned(member, **extra)
    out: list[dict[str, Any]] = [{"kind": "id", "name": n} for n in done_tasks(member) or () if rules.task_xp(n, known) is None and not n.startswith(tuple(load("sbxp")["not_xp"]))]
    for t in known:
        have, top = got.get(t["key"]), rules.max_of(t)
        if have is not None and have > top and not (t.get("capped") or t.get("about") or t.get("retired")):
            out.append({"kind": "max", "name": t["key"], "have": int(have), "max": top})
    return out


async def remember_gaps(found: list[dict[str, Any]]) -> None:
    """记下发现的问题，后台概览会提醒。不保存是哪个玩家。"""
    if not found:
        return
    saved = await pc.get_json(_GAPS_KEY) or {}
    fresh = [g for g in found if f"{g['kind']}:{g['name']}" not in saved or g.get("have", 0) > saved[f"{g['kind']}:{g['name']}"].get("have", 0)]
    if fresh and len(saved) < _GAPS_MAX:
        saved |= {f"{g['kind']}:{g['name']}": g for g in fresh}
        await pc.set_json(_GAPS_KEY, saved, _GAPS_TTL)
        logger.warning("sbxp_data_outdated", found=[g["name"] for g in fresh][:20])


async def known_gaps() -> list[dict[str, Any]]:
    """还没处理的问题。资料补上以后自动消失。"""
    known = {t["key"]: t for t in tasks()}
    skip = tuple(load("sbxp")["not_xp"])
    out = []
    for g in (await pc.get_json(_GAPS_KEY) or {}).values():
        if g["kind"] == "id":
            if rules.task_xp(g["name"], list(known.values())) is None and not g["name"].startswith(skip):
                out.append(g)
        elif g["name"] in known and g["have"] > rules.max_of(known[g["name"]]):
            out.append({**g, "title": known[g["name"]]["name"], "max": rules.max_of(known[g["name"]])})
    return out

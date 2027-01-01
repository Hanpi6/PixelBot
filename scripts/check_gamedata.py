"""检查游戏资料有没有过时、有没有写错。SkyBlock 更新后先跑这个，步骤见 docs/游戏更新指南.md。

    python scripts/check_gamedata.py
        检查 app/gamedata 有没有写错（部署前的测试也会做）

    python scripts/check_gamedata.py --neu
        和 NEU 的公开资料库逐项比对，列出不一样的地方和要改哪个文件。会下载约 1 MB 的资料到 data/neu/，没有变动的不重复下载

    python scripts/check_gamedata.py --profile profiles.json [--garden garden.json] [--find 关键字]
        用一份真实存档检查：不认识的任务编号、超过上限的项目、读不到的项目。
        profiles.json 是 Hypixel /v2/skyblock/profiles 的完整回应，garden.json 是 /v2/skyblock/garden 的回应。
        --find 列出存档里名字含有关键字的位置，用来找新内容存在哪里

发现问题时结束代码是 1。除了 --neu 都不联网，不修改 app 里的任何东西。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.gamedata import load  # noqa: E402
from app.services.skyblock import leveling as lv  # noqa: E402
from app.services.skyblock import sbxp  # noqa: E402
from app.services.skyblock import sbxp_rules as rules  # noqa: E402


# 已经查证过、确定不用跟着改的差异：名称 → (差异的文字, 原因)。NEU 以后再改动时，文字不同就会重新列出来
KNOWN = {
    "Slayer 经验": ("改变 spider：[5, 25, 200, 1000, 5000, 20000, 100000, 400000, 1000000] → [5, 15, 200, 1000, 5000, 20000, 100000, 400000, 1000000]", "蜘蛛 2 级是 25，SkyCrypt 也是 25"),
    "合成 Minion 的上限": ("3443 → 3411", "NEU 还有已移除的 Fishing，没有 Squid 和 Sponge，Copper 少写一级"),
    "博物馆的上限": ("3698 → 3699", "wiki 的上限是 3,698，还不确定哪个对"),
}


def differ(ours: Any, theirs: Any) -> str:
    """一句话说明哪里不同，相同时返回空字符串。"""
    if ours == theirs:
        return ""
    if isinstance(ours, dict) and isinstance(theirs, dict):
        more, less = [k for k in theirs if k not in ours], [k for k in ours if k not in theirs]
        changed = [f"{k}：{ours[k]} → {theirs[k]}" for k in ours if k in theirs and ours[k] != theirs[k]]
        show = lambda items: "、".join(map(str, items[:12])) + (f" 等 {len(items)} 个" if len(items) > 12 else "")  # noqa: E731
        return "；".join(t for t in (more and f"新增 {show(more)}", less and f"少了 {show(less)}", changed and f"改变 {show(changed)}") if t)
    if isinstance(ours, list) and isinstance(theirs, list):
        at = next((i for i, (a, b) in enumerate(zip(ours, theirs)) if a != b), min(len(ours), len(theirs)))
        return f"长度 {len(ours)} → {len(theirs)}，从第 {at + 1} 个开始不同"
    return f"{ours} → {theirs}"


_USED = ("attribute_shards", "essenceshops", "fairy_souls", "garden", "hoppity", "leveling", "misc", "museum", "pets", "rift_guide", "trophyfish")  # compare_neu 用到的


async def fetch(folder: Path) -> None:
    """下载比对用的文件，内容没有变动的跳过。网络中断时再执行一次，会接着下载。"""
    from app.core.http_client import http_manager
    from app.services import neu

    (folder / "constants").mkdir(parents=True, exist_ok=True)
    await http_manager.start()
    try:
        listed = {t["path"]: t["sha"] for t in await neu.tree((await neu.latest())["constants"])}
        for name in (f"{n}.json" for n in _USED):
            file = folder / "constants" / name
            raw = file.read_bytes() if file.exists() else b""
            if neu.checksum(raw) != listed[name]:
                file.write_bytes(await neu.raw_file(f"constants/{name}", listed[name]))
    finally:
        await http_manager.close()


def compare_neu(folder: Path) -> Iterator[tuple[str, str, Any, Any]]:
    """依次给出 (要改的文件, 名称, 我们的, NEU 的)。NEU 新增了可以比对的资料时，在这里加一行。"""
    neu = lambda name: json.loads((folder / "constants" / f"{name}.json").read_text(encoding="utf-8"))  # noqa: E731
    levels, garden, museum, shards, hoppity = neu("leveling"), neu("garden"), neu("museum"), neu("attribute_shards"), neu("hoppity")["hoppity"]["rarities"]
    skills, game, tables = load("skills"), load("game"), load("sbxp_tables")
    tasks = {t["key"]: t for c in load("sbxp")["categories"] for t in c["tasks"]}
    top = lambda key: rules.max_of(tasks[key]) if key in tasks else None  # noqa: E731

    yield "skills.json", "技能经验", skills["xp"], levels["leveling_xp"]
    yield "skills.json", "符文经验", skills["xp_runecrafting"], levels["runecrafting_xp"]
    yield "skills.json", "社交经验", skills["xp_social"], levels["social"]
    bosses = load("slayers")["bosses"]
    yield "slayers.json", "Slayer 经验", {k: b["xp"] for k, b in bosses.items()}, levels["slayer_xp"]
    yield "slayers.json", "Slayer 难度数量", {k: b["tiers"] for k, b in bosses.items()}, levels["slayer_to_highest_tier"]
    yield "dungeons.json", "地牢经验", load("dungeons")["xp"], levels["catacombs"][: load("dungeons")["max_level"]]
    yield "game.json", "山心经验", game["hotm_xp"], levels["HOTM"]
    yield "game.json", "树心经验", game["hotf_xp"], levels["HOTF"]
    yield "game.json", "属性每级需要的碎片", game["attribute_levels"], shards["attribute_levelling"]
    yield "game.json", "地区名称", dict.fromkeys([k for k in game["areas"] if k in neu("misc")["area_names"]]), dict.fromkeys(neu("misc")["area_names"])
    yield "leveling.py 的 PET_LEVELS", "宠物经验", lv.PET_LEVELS[:119], neu("pets")["pet_levels"]
    yield "leveling.py 的 PET_MAX_LEVEL_OVERRIDES", "上限不是 100 级的宠物", {k: v for k, v in lv.PET_MAX_LEVEL_OVERRIDES.items() if v != 100}, {k: v["max_level"] for k, v in neu("pets")["custom_pet_leveling"].items() if v.get("max_level", 100) != 100}

    yield "sbxp_tables.json", "博物馆每件物品的经验", tables["museum"], museum["itemToXp"]
    yield "sbxp_tables.json", "博物馆高低级关系", tables["museum_children"], museum["children"]
    yield "sbxp_tables.json", "属性的稀有度", {k: r for r, keys in tables["attributes"].items() for k in keys}, {a["internalName"].removeprefix("ATTRIBUTE_SHARD_").split(";")[0].lower(): a["rarity"] for a in shards["attributes"]}
    yield "sbxp_tables.json", "作物里程碑", tables["crop_milestones"], garden["crop_milestones"]
    yield "sbxp.json", "花园等级经验", next(r["curve"] for r in rules.rules_of(tasks["garden_level"])), garden["garden_exp"]
    each = tables["perk_tiers"]
    for shop, perks in neu("essenceshops").items():
        kind = shop.removeprefix("ESSENCE_").lower()
        yield "sbxp.json", f"精粹商店 {kind} 的上限", top(f"essence_{kind}"), sum(sum(each[: len(p["costs"])]) if len(p["costs"]) <= len(each) else len(p["costs"]) for p in perks.values())
    count_ids = lambda o: ("id" in o) + sum(map(count_ids, o.values())) if isinstance(o, dict) else sum(map(count_ids, o)) if isinstance(o, list) else 0  # noqa: E731
    yield "sbxp.json", "Rift 指南的上限", top("rift_guide"), count_ids(neu("rift_guide")) * 3
    souls = neu("fairy_souls")
    yield "sbxp.json", "仙女之魂的上限", top("fairy_souls"), souls["Max Souls"] // 5 * 10
    steps = next(r["steps"] for r in rules.rules_of(tasks["minions"]))
    yield "sbxp.json", "合成 Minion 的上限", top("minions"), sum(sum(steps[:n]) for n in neu("misc")["minions"].values())
    yield "sbxp.json", "奖杯鱼的上限", top("trophy_fish"), len(neu("trophyfish")) * 60
    yield "sbxp.json", "属性等级的上限", top("attributes"), len({a["internalName"].split(";")[0].removesuffix("_NEW") for a in shards["attributes"]}) * 10
    yield "sbxp.json", "博物馆的上限", top("museum"), sum(museum["itemToXp"].values())
    rabbits = next(r["only"] for r in rules.rules_of(tasks["hoppity"]) if "only" in r)
    yield "sbxp.json", "神话和神圣兔子", dict.fromkeys(rabbits), dict.fromkeys(r for k in ("mythic", "divine") for r in hoppity[k]["rabbits"])


def paths(data: Any, word: str, at: str = "") -> Iterator[str]:
    if isinstance(data, dict):
        for k, v in data.items():
            here = f"{at}.{k}" if at else str(k)
            if word in str(k).lower():
                yield f"{here} = {json.dumps(v, ensure_ascii=False)[:160]}"
            yield from paths(v, word, here)
    elif isinstance(data, list):
        yield from (f"{at}[] 含有 {v}" for v in data if isinstance(v, str) and word in v.lower())


def dig(data: Any, key: str) -> Any:
    """回应外面可能还包着一层，找到 key 为止。"""
    if isinstance(data, dict):
        if data.get(key):
            return data[key]
        return next((r for r in (dig(v, key) for v in data.values() if isinstance(v, dict)) if r), None)
    return None


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--neu", type=Path, metavar="文件夹", nargs="?", const=ROOT / "data" / "neu", help="不写文件夹时自动下载")
    parser.add_argument("--profile", type=Path, metavar="文件")
    parser.add_argument("--garden", type=Path, metavar="文件")
    parser.add_argument("--find", metavar="关键字")
    args = parser.parse_args()

    bad = rules.check()
    print(f"== 资料写法（经验资料对应 {load('sbxp')['version']} 版）")
    print(*(f"  ✗ {p}" for p in bad) if bad else ["  没有问题"], sep="\n")
    failed = bool(bad)

    if args.neu:
        print("== 和 NEU 资料库比对（NEU 也可能写错或还没更新，改之前先查 wiki）")
        if args.neu == ROOT / "data" / "neu":
            asyncio.run(fetch(args.neu))
        same = 0
        for file, name, ours, theirs in compare_neu(args.neu):
            text = differ(ours, theirs)
            same += not text
            if text and KNOWN.get(name, ("",))[0] == text:
                print(f"  · {name}：{text}（已知，{KNOWN[name][1]}）")
            elif text:
                failed = True
                print(f"  ✗ {name}（{file}）：{text}")
        print(f"  {same} 项一致")

    if args.profile:
        raw = json.loads(args.profile.read_text(encoding="utf-8"))
        garden = dig(json.loads(args.garden.read_text(encoding="utf-8")), "garden") if args.garden else None
        for p in dig(raw, "profiles") or []:
            team = list((p.get("members") or {}).values())
            mine = garden if garden and str(garden.get("uuid", "")).replace("-", "") == str(p.get("profile_id", "")).replace("-", "") else None
            for uuid, member in (p.get("members") or {}).items():
                if args.find:
                    found = list(paths(member, args.find.lower()))
                    if found:
                        print(f"== {p.get('cute_name')} {uuid[:8]}", *(f"  {x}" for x in found[:60]), sep="\n")
                    continue
                r = sbxp.progress(member, team=team, garden=mine)
                if not r["total"]:
                    continue
                print(f"== {p.get('cute_name')} {uuid[:8]}：游戏给的总经验 {r['total']:,}，算得出来的 {r['known']:,}，差 {r['total'] - r['known']:,}")
                if r["known"] > r["total"]:
                    print("  ! 算出来的比总经验多。离开或刚加入的队友会这样，因为共用的进度还没有算给他；一直在玩的人也这样，就是有项目多算了")
                for g in sbxp.gaps(member, team=team, garden=mine):
                    failed = True
                    print(f"  ✗ 不认识的任务编号 {g['name']}" if g["kind"] == "id" else f"  ✗ {g['name']} 拿到 {g['have']}，超过资料里的上限 {g['max']}")
                print("  读不到：" + "、".join(t["name"] for c in r["categories"] for t in c["tasks"] if t["earned"] is None))
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())

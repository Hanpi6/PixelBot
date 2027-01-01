"""查询结果的图片卡片。

一张卡片 = 一个函数，用 @card("输出模板的 key") 登记，参数就是渲染文字时的同一份变量。
给新查询加卡片：在 output_system 登记文字模板后，在这里写一个同 key 的函数，机器人会自动改用卡片回复。
后台「卡片外观」和「回复文案」会用示例变量显示预览，所以函数里不要访问网络或数据库；
需要物品图标或头像时只写 icon（物品 ID）、uuid，发送前由 assets.py 统一读取。
"""

from __future__ import annotations

import asyncio
import math
import re
from collections.abc import Callable
from itertools import groupby
from typing import Any

from app.core import safety, wording
from app.core.config.settings import settings
from app.gamedata import color as mc_color
from app.gamedata import load
from app.renderer import engine as e
from app.renderer import theme
from app.renderer.engine import (
    AQUA, GOLD, MUTED, PINK, RED, TEXT, XP, Assets, Bag, Bars, Candidates, Capes, Card, Chart, Chips, Contests, Facts, Grid, Hero, Icons, Level, Lore, Members, Meter, Month, Note, Pairs, Person, Picture, Rows, Section, Slots, Stats, Table, Terms, Tiles, Timeline, Tree, Trophies, Worn, Year,
)  # fmt: skip
from app.services.skyblock import sbxp
from app.services.skyblock.format import fmt_num as num

CARDS: dict[str, Callable[[dict[str, Any]], Card]] = {}
_gate = asyncio.Semaphore(1)  # 服务器只有 2 核，一次只画一张


def card(key: str) -> Callable:
    def register(fn: Callable[[dict[str, Any]], Card]) -> Callable:
        CARDS[key] = fn
        return fn

    return register


def build(key: str, ctx: dict[str, Any], uuid: str | None = None) -> Card:
    """uuid：标题里的玩家。"""
    c = CARDS[key](ctx)
    c.uuid = uuid
    c.footer = _lines(c.footer, sbxp.version_note(key))
    return safety.clean_all(wording.swap_all(c))


def draw(c: Card, assets: Assets | None = None, font: str | None = None, compress: bool | None = None) -> bytes:
    theme.use(font or settings.card_font)
    return e.render(c, assets, settings.card_compress if compress is None else compress)


def render(key: str, ctx: dict[str, Any], assets: Assets | None = None, font: str | None = None) -> bytes:
    return draw(build(key, ctx), assets, font)


async def draw_async(c: Card, assets: Assets | None = None, font: str | None = None, compress: bool | None = None) -> bytes:
    async with _gate:
        return await asyncio.to_thread(draw, c, assets, font, compress)


def _count(v: Any) -> str:
    return "—" if v is None else f"{int(v):,}"


def _read(v: Any) -> str:
    return "未知" if v is None else _count(v)


def _level(v: Any) -> str:
    return "—" if v is None else str(v)


def _money(v: Any) -> str:
    return "—" if v is None else num(v)


def _cell(v: Any) -> str:
    """表格里的数字：太长时少写一位小数，184.00K 改成 184.0K。"""
    return "—" if not v else num(v, 1) if len(num(v)) > 6 else num(v)


def _amount(v: Any) -> str:
    """数量：一千以下是整数。"""
    return "—" if v is None else f"{v:.0f}" if v < 1000 else _cell(v)


def _trim(v: Any) -> str:
    """整数的倍数不写小数：1.30M 改成 1.3M，25.00M 改成 25M。"""
    text = num(v)
    return re.sub(r"\.?0+(?=[KMB]$)", "", text) if "." in text else text


def _short(name: Any) -> str:
    """「农业 Farming」只取中文。"""
    return str(name or "").split(" ")[0]


def _emblem(c: dict[str, Any]) -> tuple[str, Any] | None:
    """ID 后面的徽章，保留原本的颜色。"""
    mark = c.get("emblem")
    return (mark["symbol"], e.legible(mc_color(mark["color"]))) if mark else None


def _player(ctx: dict[str, Any], title: str, sections: list[Section], footer: str = "") -> Card:
    """玩家类卡片共用的标题：头像、等级、称号、真实 ID、在线状态、存档。"""
    mode = "" if ctx.get("mode") in (None, "普通") else f"，{ctx['mode']}"
    when = f"数据时间 {ctx['data_time']}" if ctx.get("data_time") else ""
    return Card(
        title=title, player=ctx["player"], level=ctx.get("sb_level"), emblem=_emblem(ctx), corner=f"{ctx['profile_name']} 存档{mode}",
        sections=sections, footer="\n".join(x for x in (footer, when) if x),
    )  # fmt: skip


def _empty(ctx: dict[str, Any], title: str, text: str) -> Card:
    return _player(ctx, title, [Section("", [Note(text, size=e.M)])])


def _skill_bar(s: dict[str, Any]) -> dict[str, Any]:
    return {"name": s["name"], "value": _level(s["level"]), "pct": 100 if s["maxed"] else s.get("progress"), "color": GOLD if s["maxed"] else XP}


# ---------- 帮助 ----------
@card("help.result")
def _help(c: dict[str, Any]) -> Card:
    sections = [Section(g["title"], [Pairs([(i["name"], i["summary"]) for i in g["commands"]])]) for g in c["groups"]]
    return Card("指令列表", f"查看用法请发送 {c['help']} 指令名，例如 {c['help']} {c['example']}", sections=sections, footer="发送 /bind 游戏ID 绑定账号后，查询自己时无需输入玩家名")


# ---------- SkyBlock 存档 ----------
@card("sb.result")
def _overview(c: dict[str, Any]) -> Card:
    floor, kuudra, pet = c["top_floor"], c["kuudra"], c["pet"]
    slayer_levels = "/".join(str(s["level"] if s["level"] is not None else "?") for s in c["slayers"])
    sections = [Section("", [Stats([
        ("总资产", _money(c["networth"]), GOLD, f"含装饰品 {num(c['networth_cosmetic'])}" if c["networth"] is not None and not c["closed"] else "未开放物品栏 API" if c["closed"] else "无法计算"),
        ("技能平均", _level(c["skill_average"]), None, f"{sum(s['maxed'] for s in c['skills'])} 个满级" if c["skills"] else ""),
        ("地牢", "未解锁" if c["catacombs"] is None else str(c["catacombs"]), None, f"职业平均 {c['class_average']}" if c["class_average"] is not None else ""),
        ("Slayer", slayer_levels or "—", None, f"总经验 {num(c['slayer_xp'])}" if c["slayers"] else ""),
        ("现金", _money(c["purse"]), GOLD), ("银行", num(c["bank"]), GOLD, f"个人 {num(c['personal_bank'])}" if c["personal_bank"] else ""),
        ("魔法力量", _count(c["magical_power"]), None, c["selected_power"]), ("仙女之魂", _count(c["fairy_souls"])),
    ], size=54)])]  # fmt: skip
    if c["next_up"]:
        rows = [{"title": f"{_short(i['name'])} {i['level']} → {i['next']}", "sub": f"还需 {num(i['left'])} 经验", "value": f"{i['progress']:.0f}%", "pct": i["progress"], "icon": i["icon"], "bar_color": XP} for i in c["next_up"]]
        sections.append(Section("即将升级", [Rows(rows)], half=True))
    if c["gear"] or pet:
        blocks: list[Any] = [Icons(c["gear"], size=94)] if c["gear"] else []
        if pet:
            blocks.append(Rows([_pet_row(pet)]))
        sections.append(Section("当前使用", blocks, half=True))
    progress = [("山心", c["hotm"]), ("树心", c["hotf"]), ("Minion 合成", c["minions"]), ("图鉴里程碑", c["bestiary_milestone"])]
    more = [(n, _count(v)) for n, v in progress if v is not None]
    if kuudra:
        more.append((f"Kuudra {kuudra['name']}", f"{kuudra['count']:,} 次"))
    if floor:
        more.insert(0, (f"通关 {floor['name']}", f"{floor['count']:,} 次"))
    if c["secrets"] is not None:
        more.insert(1, ("秘密", _count(c["secrets"])))
    more += [("Soulflow", _count(c["soulflow"]))] if c["soulflow"] is not None else []
    more += [("Booster Cookie", "生效中" if c["cookie"] else "未生效", XP if c["cookie"] else MUTED)] if c["cookie"] is not None else []
    more.append(("博物馆等级", "查询失败" if c["museum"] is None else str(c["museum"]["level"])))
    sections.append(Section("其他进度", [Stats(more, cols=4)]))
    if side := c["crimson"]:
        sections.append(Section("绯红岛", [Stats([
            ("阵营", side["faction"], GOLD), ("法师声望", _count(side["mages"]), None, side["mages_title"]), ("野蛮人声望", _count(side["barbarians"]), None, side["barbarians_title"]),
            ("道馆总分", _count(side["dojo"])),
        ], cols=4)]))  # fmt: skip
    if c["skills"]:
        sections.append(Section("技能", [Bars([_skill_bar(s) | {"name": s["name"]} for s in c["skills"]], cols=3)]))
    cmd = c["cmd"]
    return _player(c, "存档总览", sections, f"详细查询：/{cmd['skill']}、/{cmd['dungeon']}、/{cmd['slayer']}、/{cmd['pet']}、/{cmd['networth']}")


@card("skill.result")
def _skills(c: dict[str, Any]) -> Card:
    if not c["skills"]:
        return _empty(c, "技能", "暂无技能数据，可能未在游戏内开放 API。")
    bars = [
        {**_skill_bar(s), "value": f"{s['level']}/{s['cap']}", "icon": s.get("icon"), "note": f"满级，累计 {num(s['xp'], 1)}" if s["maxed"] else "已达可解锁的上限" if not s["xp_to_next"] else f"{s.get('progress') or 0:.1f}%，还需 {num(s['xp_to_next'], 1)}"}
        for s in c["skills"]
    ]
    top = Stats([("平均等级", _level(c["average"]), GOLD), ("满级", f"{c['maxed_count']} 个"), ("总经验", num(c["total_xp"]))], cols=3, size=60)
    return _player(c, "技能", [Section("", [top]), Section("", [Bars(bars)])], _lines("平均等级不含符文和社交", *(f"{s['name']} 按经验计算：购买的等级上限无法读取" for s in c["skills"] if s.get("guessed"))))


def _dungeon_bar(d: dict[str, Any]) -> dict[str, Any]:
    if d["maxed"]:
        note = f"溢出 Lv{d['overflow_level']}，{num(d['current_xp'])} / {num(d['need_xp'], 0)}"
    else:
        note = f"{num(d['current_xp'])} / {num(d['need_xp'])}" if d.get("need_xp") else ""
    return {**_skill_bar(d), "icon": d.get("icon"), "note": note, "mark": "当前使用" if d.get("selected") else ""}


def _percent(v: float) -> str:
    return f"+{v * 100:.1f}".removesuffix(".0") + "%"


def _boosts(boosts: list[dict[str, Any]]) -> Chips:
    chips = []
    for b in boosts:
        name = b["name"] + (f" {b['level']}/{b['max']}" if b["level"] is not None and b["max"] else "")
        low, high = b.get("bonus_min"), b.get("bonus_max")
        value = f"{_percent(low)} 到 {_percent(high)}" if low is not None and low != high else _percent(b["bonus"]) if b["bonus"] else "没有"
        chips.append((name, value, XP if b["bonus"] else MUTED))
    return Chips(chips)


def _runs(total: int | None) -> str:
    return f"{_count(total)} 场" if total is not None else "场次过多"


_NO_ITEMS = "未开放物品栏 API，Hecatomb、护符和戒指的加成未计入"


def _rtca(r: dict[str, Any]) -> list[Section]:
    out = []
    cata = r.get("cata")
    if cata:
        stats = [("还需经验", num(cata["left"]), None, _count(cata["left"])), *((f"仅打 {p['floor']}", _runs(p["total"]), GOLD, f"每场约 {num(p['xp_per_run'], 1)}") for p in cata["runs"])]
        out.append(Section(f"地牢到 {r['target']} 级", [Stats(stats, cols=3, size=60), _boosts(cata["boosts"])]))
    plan = r["plans"][0]
    if plan["total"] == 0:
        blocks: list[Any] = [Note(f"职业平均已达到 {r['target']} 级。", size=e.M)]
    else:
        blocks = [Stats([(f"还需 {plan['floor']}", _runs(plan["total"]), GOLD), ("每场职业经验", num(plan["xp_per_run"], 0))], cols=2, size=64)]
        if plan["total"]:
            blocks += [Note("各职业所需场次", size=e.S), Stats([(i["name"], _count(i["runs"])) for i in plan["per_class"]], cols=5, size=42)]
    out.append(Section(f"RTCA：职业平均到 {r['target']} 级", [*blocks, _boosts(r["boosts"]), Note(_NO_ITEMS) if r["closed"] else None]))
    return out


def _recent_runs(r: dict[str, Any]) -> Section:
    if r["source"] == "daily":
        return Section("今天的场次", [Stats([("今天通关", _runs(r["total"]), GOLD, f"每天 {r['reset']} 重置")], cols=1, size=60)])
    stats = [("通关", _runs(r["total"]), GOLD, f"最近一场 {r['last']}" if r["last"] else "")]
    if r["today"] is not None:
        stats.append(("其中今天", _runs(r["today"]), None, f"每天 {r['reset']} 重置"))
    chips = [Chips([(f["name"], f"{f['runs']} 场", None) for f in r["floors"]])] if r["floors"] else []
    return Section("最近 24 小时", [Stats(stats, cols=2, size=60), *chips])


@card("etc.result")
def _etc(c: dict[str, Any]) -> Card:
    title, now = f"地牢到 {c['target']} 级", (f"{c['level']}", f"{c['progress']}%")
    if not c["left"]:
        return _player(c, title, [Section("", [Stats([("当前等级", now[0], GOLD, now[1]), ("目标等级", str(c["target"]))], cols=2, size=60), Note("已达到目标等级。", size=e.M)])])
    sections = [Section("", [Stats([("当前等级", now[0], None, now[1]), ("目标等级", str(c["target"]), GOLD), ("还需经验", num(c["left"]), None, _count(round(c["left"])))], cols=3, size=60), _boosts(c["boosts"])])]
    columns = [("楼层", 0.8, "l"), ("已通关", 1.0, "r"), ("每场经验", 1.2, "r"), ("所需场次", 1.4, "r"), ("每日 5 场", 1.4, "r")]
    for name, master in (("普通楼层", False), ("大师楼层", True)):
        rows = [[(f["name"], RED if master else None), _count(f["completions"]), num(f["xp_per_run"], 1), (_count(f["total"]), GOLD), f"{_count(f['days'])} 天"] for f in c["to_floors"] if f["name"].startswith("M") == master]
        sections.append(Section(name, [Table(columns, rows)]))
    note = "仅打一层所需的场次，按每场 S+ 计算\n「每日 5 场」：每天只打前 5 场，已计入 40% 加成；所需场次未计入该加成" + ("" if c["mayor_known"] else "\n市长资料读取失败，未计入市长加成") + (f"\n{_NO_ITEMS}" if c["closed"] else "")
    return _player(c, title, sections, note)


@card("dungeon.result")
def _dungeon(c: dict[str, Any]) -> Card:
    if c["catacombs"] is None:
        return _empty(c, "地牢", "尚未解锁地牢。")
    over, cata = c["class_average_overflow"], _dungeon_bar(c["catacombs_detail"])
    sections = [
        Section("", [Level(cata["name"], cata["value"], cata["pct"], cata["note"], f"累计 {num(c['catacombs_detail'].get('xp'))}" if c["catacombs_detail"].get("xp") else "", cata["icon"], cata["color"])]),
        Section("", [Stats([
            ("职业平均", _level(c["class_average"]), GOLD, f"含溢出 {over}" if over and over != c["class_average"] else ""), ("通关次数", _count(c["runs"])),
            ("秘密", _count(c["secrets"])), ("平均每次秘密", _level(c["secrets_per_run"])),
        ], size=54)]),
        Section("职业", [Bars([_dungeon_bar(d) for d in c["classes"]])]),
    ]  # fmt: skip
    if c.get("recent"):
        sections.insert(2, _recent_runs(c["recent"]))
    if c["rtca"]:
        sections += _rtca(c["rtca"])
    columns = [("楼层", 0.8, "l"), ("通关", 1.0, "r"), ("最高分", 1.0, "r"), ("最快", 1.1, "r"), ("最快 S", 1.1, "r"), ("最快 S+", 1.1, "r")]
    for title, floors, color in (("普通楼层", c["floors"], None), ("大师楼层", c["master_floors"], RED)):
        if floors:
            rows = [[(f["name"], color), _count(f["completions"]), (str(f["best_score"] or "—"), GOLD if (f["best_score"] or 0) >= 300 else None), f["fastest"], f["fastest_s"], f["fastest_s_plus"]] for f in floors]
            sections.append(Section(title, [Table(columns, rows)]))
    note = "按每场 S+ 计算；未选择的职业获得 25% 经验。加成取自玩家存档，未计入每日前 5 场的加成" if c["rtca"] else ""
    return _player(c, "地牢", sections, note)


def _exp_value(earned: int | None, limit: int, about: bool = False, least: bool = False) -> str:
    return "无数据" if earned is None else f"{'至少 ' if least else '约 ' if about else ''}{earned:,}/{limit:,}"


@card("exp.result")
def _exp(c: dict[str, Any]) -> Card:
    bars = [
        {"name": f"{g['name']} {g['en']}", "icon": g["icon"], "value": _exp_value(g["earned"], g["max"]), "pct": g["pct"], "color": GOLD if g["pct"] >= 99.5 else XP, "note": f"{g['pct']}%" + (f"，另有 {g['unknown']} 项无数据" if g["unknown"] else "")}
        for g in c["categories"]
    ]
    left = [{"title": t["name"], "sub": t["how"], "value": f"+{t['left']:,}", "value_color": XP} for t in c["most_left"]]
    sections = [
        Section("", [e.Level("SkyBlock 等级", str(c["level"]), c["total"] % 100, f"总经验 {c['total']:,}，下一级还需 {c['to_next']}", f"目前全部约 {c['max']:,}", "NETHER_STAR", GOLD)]),
        Section("各类别", [Bars(bars, cols=1)]),
        Section("剩余经验最多的项目", [Rows(left)]),
    ]
    rest = f"\n另有 {c['rest']:,} 经验无法归类" if c["rest"] > 100 else ""
    return _player(c, "SkyBlock 经验", sections, f"查看单个类别：/{c['cmd']['exp']} {c['categories'][0]['name']}\n获取方法：/{c['cmd']['expguide']}{rest}")


@card("exp.category")
def _exp_category(c: dict[str, Any]) -> Card:
    g = c["category"]
    bars = [
        {"name": t["name"], "value": _exp_value(t["earned"], t["max"], t["about"], t["least"]), "value_color": MUTED if t["earned"] is None else GOLD if t["earned"] >= t["max"] else TEXT, "pct": (t["earned"] or 0) / t["max"] * 100,
         "color": GOLD if (t["earned"] or 0) >= t["max"] else XP, "note": t["how"] if t["earned"] is not None else f"最多 {t['max']:,}。{t['how']}"}
        for t in g["tasks"]
    ]  # fmt: skip
    many = len(bars) > 12
    sections = [
        Section("", [e.Level(f"{g['name']} {g['en']}", f"{g['pct']:.0f}%", g["pct"], f"{g['earned']:,}/{g['max']:,}", f"共 {len(bars)} 项", g["icon"], GOLD if g["pct"] >= 99.5 else XP)]),
        Section("每一项", [Bars(bars, cols=2 if many else 1, note_lines=2 if many else 1)]),
    ]
    others = "、".join(x["name"] for x in c["categories"] if x["key"] != g["key"])
    return _player(c, f"SkyBlock 经验：{g['name']}", sections, f"其他类别：{others}\n「无数据」表示 Hypixel 未提供该项资料")


def _source_row(r: dict[str, Any]) -> dict[str, Any]:
    """一条经验来源：名称、属于哪一项、给多少经验、多少金币。"""
    if r["cost"] is None:
        return {"title": r["name"], "sub": r["how"], "value": f"+{r['xp']:,} XP", "value_color": XP, "icon": r["icon"]}
    return {"title": r["name"], "sub": "，".join(x for x in (f"{r['task_name']} +{r['xp']} XP", r["how"]) if x), "value": num(r["cost"], 1) if r["cost"] >= 1000 else f"{r['cost']:,.0f}", "value_color": GOLD, "icon": r["icon"], "rarity": r["rarity"]}


@card("expguide.result")
def _expguide(c: dict[str, Any]) -> Card:
    stats = [("SkyBlock 等级", str(c["level"]), GOLD), ("下一级还需", f"{c['to_next']} XP")]
    stats += [("全部购买", _money(c["cost"]), GOLD), ("可获得", f"{c['buy_xp']:,} XP", XP)] if c["buy_xp"] else []
    stats += [("自行完成", f"{c['play_xp']:,} XP", XP)] if c["only"] else []
    sections = [Section("", [Stats(stats, cols=len(stats))])]
    for g in c["groups"]:
        sections.append(Section(g["title"], [Rows([_source_row(r) for r in g["rows"]], cols=2)], aside=f"累计 {_money(g['spent'])} 金币" if g["spent"] is not None else ""))
    if not c["groups"]:
        sections.append(Section("", [Note("没有可列出的来源。" if c["ready"] else "价格查询失败，请稍后再试。", size=e.M)]))
    cmd = f"/{c['cmd']['expguide']} {c['player']}"
    foot = _lines(
        f"第 {c['page']}/{c['pages']} 页，共 {c['count']:,} 条{'。下一页：' + c['next'] if c['next'] else ''}",
        "" if c["only"] else f"需自行完成的来源：{cmd} 任务　单个类别：{cmd} 战斗",
        "按每 1 XP 所需金币由低到高排列；Minion 只计算升级材料" if c["buy_xp"] and not c["only"] else "", f"查询失败、未列入：{'、'.join(c['failed'])}" if c["failed"] else "",
    )
    title = {"": "最便宜的经验来源", "play": "自行完成的经验来源"}.get(c["only"], f"经验来源：{c['category']}")
    return _player(c, title, sections, foot)


@card("missing.result")
def _missing(c: dict[str, Any]) -> Card:
    if not c["readable"]:
        return _empty(c, "缺少的护符", "无法读取护符袋：玩家未开放背包 API。")
    if not c["ready"]:
        return _empty(c, "缺少的护符", "价格查询失败，请稍后再试。")
    if not c["only"]:
        return _missing_route(c)
    boost, cmd = c["r3k"], f"/{c['cmd']} {c['player']}"
    stats = [("缺少", f"{c['missing']}/{c['total']} 种"), ("可升级", f"{c['upgradable']} 种"), ("购买和升级", num(c["cost"]), GOLD), ("魔法力量", f"+{c['gain']}", XP)]
    if boost["price"]:
        stats += [("R3K 单价", num(boost["price"])), ("可使用 R3K", f"{boost['count']} 个"), ("R3K 合计", num(boost["cost"]), GOLD), ("魔法力量", f"+{boost['gain']}", XP)]
    sections = [Section("", [Stats(stats, cols=4)])]
    for g in c["groups"]:
        rows = [{"title": r["name"], "sub": f"+{r['gain']} 魔法力量，{r['text']}", "value": "" if r["cost"] is None else num(r["cost"], 1) if r["cost"] else "0", "value_color": GOLD, "icon": r["id"], "rarity": r["rarity"]} for r in g["rows"]]
        sections.append(Section(g["title"], [Rows(rows, cols=2)], aside=f"{g['count']} 项" + (f"，共 {num(g['cost'])}" if g["cost"] else "")))
    if not c["groups"]:
        sections.append(Section("", [Note("没有可列出的护符。", size=e.M)]))
    foot = _lines(
        f"第 {c['page']}/{c['pages']} 页，共 {c['count']} 项{'。下一页：' + c['next'] if c['next'] else ''}",
        f"推荐路线：{cmd}；只看一组：{cmd} 难、中、易 或 r3k",
        "价格为近两天成交价的中位数，来源 SkyCofl；材料按集市买入价" if c["sold"] else "成交价尚未更新完成，目前为市场参考价",
        "合成升级已扣除原有护符，可能需先解锁配方",
    )
    return _player(c, "缺少的护符", sections, foot)


def _missing_route(c: dict[str, Any]) -> Card:
    slots, cmd = c["slots"], f"/{c['cmd']} {c['player']}"
    stats = [
        ("魔法力量", f"+{c['gain']}", XP, f"{_count(c['power'])} → {_count(c['power'] + c['gain'])}"), ("预计花费", num(c["cost"]), GOLD, f"平均每点 {num(c['per'])}"),
        ("护符袋", f"{slots['used']}/{slots['size']}", None, f"剩余 {slots['size'] - slots['used']} 格"), ("Jacobus 扩容", f"{slots['bought']}/{slots['max']}", None, f"缺少 {c['missing']}/{c['total']} 种护符"),
    ]
    rows = [
        {
            "title": s["name"], "sub": (f"扩容 {s['slots']} 格，" if s["slots"] else "") + s["text"] + f"\n+{s['gain']} 魔法力量，累计 +{s['sum']}" + (f"，每点 {num(s['per'])}" if s["cost"] else ""),
            "value": num(s["cost"], 1) if s["cost"] else "", "value_color": GOLD, "icon": s["id"], "rarity": s["rarity"],
        }
        for s in c["steps"]
    ]  # fmt: skip
    body = Rows(rows, numbered=True, start=c["steps"][0]["index"]) if rows else Note("没有可提升的护符。", size=e.M)
    left = "，".join(x for x in (f"{c['locked']} 种未达到使用条件" if c["locked"] else "", f"{c['unpriced']} 种暂无价格" if c["unpriced"] else "") if x)
    foot = _lines(
        f"第 {c['page']}/{c['pages']} 页，共 {c['count']} 步{'。下一页：' + c['next'] if c['next'] else ''}",
        f"未列入路线：{left}" if left else "",
        f"查看全部护符：{cmd} 全部；只看一组：{cmd} 难、中、易 或 r3k",
        "价格为近两天成交价的中位数，来源 SkyCofl；材料按集市买入价" if c["sold"] else "成交价尚未更新完成，目前为市场参考价",
        "合成升级已扣除原有护符，可能需先解锁配方；扩容按 Jacobus 的价格计算",
    )
    return _player(c, "护符提升路线", [Section("", [Stats(stats, cols=4)]), Section("推荐顺序", [body], aside="按每点花费由低到高")], foot)


def _tree_card(c: dict[str, Any]) -> Card:
    if not c["nodes"]:
        return _empty(c, c["name"], f"暂无{c['name']}资料：尚未解锁，或玩家未开放 API。")
    left = f"再 {_count(c['xp_left'])} 经验升到 {c['tier'] + 1} 级" if c["xp_left"] else "已满级"
    powders = [
        {"title": p["name"], "sub": f"累计 {_count(p['total'])}，已花费 {_count(p['spent'])}", "value": num(p["left"]), "value_color": XP, "icon": p["icon"]} for p in c["powders"]
    ]
    order = sorted(c["nodes"], key=lambda n: (-n["y"], n["x"]))
    rows = [
        {
            "title": n["name"], "sub": "。".join(x for x in (n["effect"], "已停用" if not n["on"] else "", f"升级需 {_count(n['next_cost'])} {n['powder']}" if n["next_cost"] else "", f"升到满级共需 {num(n['to_max'])}" if n["to_max"] else "") if x),
            "value": "已解锁" if n["max"] == 1 else f"{n['level']}/{n['max']}", "value_color": GOLD if n["level"] >= n["max"] else XP, "color": AQUA if n["selected"] else None,
        }
        for n in order if n["level"] and not n["core"] and (c["page"] == 2 or n["level"] < n["max"])
    ]  # fmt: skip
    title, cmd = f"{c['name']}（第 {c['slot']} 套）" if c["slot"] > 1 else c["name"], f"/{c['cmd']} {c['player']}"
    core = next(n for n in order if n["core"])
    if c["page"] == 2:
        locked = [{"title": n["name"], "sub": n["effect"], "color": MUTED} for n in order if not n["level"] and not n["core"]]
        sections = [
            *([Section(f"{core['name']} {core['level']}/{core['max']}", [Note(core["effect"], size=e.S)])] if core["level"] else []),
            *([Section("天赋效果", [Rows(rows, cols=2, compact=True)])] if rows else []),
            *([Section("未解锁", [Rows(locked, cols=2, compact=True)], note="效果为 1 级时")] if locked else []),
        ]
        return _player(c, f"{title}：天赋效果", sections, f"天赋树：{cmd}")
    if core["next_cost"]:
        rows.insert(0, {"title": core["name"], "sub": f"升级需 {_count(core['next_cost'])} {core['powder']}", "value": f"{core['level']}/{core['max']}", "value_color": XP})
    sections = [
        Section("", [Level(f"{c['name']} {c['en']}", str(c["tier"]), c["pct"], left, f"经验 {_count(c['xp'])}", c["icon"], GOLD if not c["xp_left"] else XP)]),
        Section("", [Stats([("已解锁天赋", f"{c['unlocked']}/{len(c['nodes'])}"), ("满级天赋", str(c["maxed"]), GOLD), ("已用代币", str(c["tokens"])), ("使用中的能力", c["ability"] or "无", AQUA)])]),
        *([Section("剩余矿粉" if c["kind"] == "hotm" else "剩余低语", [Rows(powders, cols=2)])] if powders else []),
        Section("天赋树", [Tree(c["nodes"])], note="金色满级，绿色已解锁，蓝色为使用中的能力"),
        *([Section("尚未满级", [Rows(rows, cols=2, compact=True)])] if rows else []),
        *([Section("水晶", [Rows([{"title": x["name"], "sub": f"累计找到 {x['found']:,}" + (f"，放置 {x['placed']:,}" if x["nucleus"] else ""), "value": x["state"], "value_color": XP if x["state"] != "未持有" else MUTED, "icon": x["icon"]} for x in c["crystals"]], cols=2, compact=True)])] if c.get("crystals") else []),
        *([Section("Tree Gift", [Bars([{"name": g["name"], "value": _count(g["count"]), "icon": g["icon"], "pct": g["count"] / g["next"] * 100 if g["next"] else 100, "color": XP if g["next"] else GOLD, "note": f"里程碑 {g['tier']}/{g['tiers']}" + (f"，下一级 {g['next']:,}" if g["next"] else "") + (f"，Starlyn 比赛最佳 {g['best']:,}" if g["best"] else "")} for g in c["gifts"]], cols=1)])] if c.get("gifts") else []),
    ]
    return _player(c, title, sections, f"全部天赋的效果：{cmd} p2")


card("hotm.result")(_tree_card)
card("hotf.result")(_tree_card)


@card("slayer.result")
def _slayer(c: dict[str, Any]) -> Card:
    if not c["slayers"]:
        return _empty(c, "Slayer", "暂无 Slayer 记录。")
    sections = [Section("", [Stats([("总经验", _count(c["total_xp"]), GOLD), ("击杀 Boss", _count(c["total_kills"])), ("满级", f"{sum(s['maxed'] for s in c['slayers'])} 个")], cols=3, size=60)])]
    for s in c["slayers"]:
        name, _, boss = str(s["name"]).partition(" ")
        blocks: list[Any] = [Meter(
            _count(s["xp"]), "经验", s["progress"], f"{s['level']}/{s['max_level']} 级" if s["level"] is not None else "暂无等级资料",
            "已满级" if s["maxed"] else f"还需 {_count(s['xp_to_next'])}" if s["xp_to_next"] else "", GOLD if s["maxed"] else XP,
        )]  # fmt: skip
        if s["tiers"]:
            blocks.append(Stats([(f"T{t['tier']}", _count(t["kills"])) for t in s["tiers"]] + [("合计", _count(s["kills"]))], cols=len(s["tiers"]) + 1, size=34))
        sections.append(Section(name if boss else s["name"], blocks, note=boss, value=f"Lv{s['level']}" if s["level"] is not None else "", value_color=GOLD if s["maxed"] else XP, icon=s.get("icon") or "", half=True))
    if c["bonuses"]:
        sections.append(Section("目前等级提供的永久加成", [Chips([(b["name"], f"+{b['value']}", e.legible(mc_color(b["color"]))) for b in c["bonuses"]])]))
    return _player(c, "Slayer", sections)


def _pet_row(p: dict[str, Any]) -> dict[str, Any]:
    sub = f"携带 {p['held_item']}" if p["held_item"] else ""  # 稀有度看名字的颜色就知道，不再写出来
    maxed = (p["level"] or 0) >= (p["max_level"] or 100)
    return {"title": p["name"], "sub": sub, "value": f"Lv{p['level']}", "icon": p.get("icon"), "rarity": p["tier"], "value_color": GOLD if maxed else None, "badge": f"{p['candy']}/10" if p.get("candy") else ""}


@card("pet.result")
def _pets(c: dict[str, Any]) -> Card:
    if not c["pets"]:
        return _empty(c, "宠物", "暂无宠物。")
    sections = [Section("", [Stats([("宠物数量", str(c["pet_count"])), ("宠物分数", _count(c["pet_score"]), GOLD), ("使用过的宠物糖果", _count(c["candy_total"]), None, f"{c['candy_pets']} 只宠物使用过" if c["candy_pets"] else "")], cols=3, size=60)])]
    if c["active"]:
        sections.append(Section("当前出战", [Rows([_pet_row(c["active"])])]))
    sections.append(Section("等级最高", [Rows([_pet_row(p) for p in c["pets"]], compact=True, cols=2)]))
    if c["upgrades"]:
        chips = [(u["name"], f"{u['from_name']} → {u['to_name']}", e.RARITY.get(u["to"])) for u in c["upgrades"]]
        sections.append(Section("可以升级稀有度", [Chips(chips)], aside=f"{len(chips)} 种"))
    if c["missing"]:
        chips = [(m["name"], m["tier_name"], e.RARITY.get(m["tier"])) for m in c["missing"]]
        sections.append(Section("缺少的宠物", [Chips(chips)], note="名称后为最高稀有度", aside=f"{len(chips)} 种"))
    return _player(c, "宠物", sections, _lines(f"另有 {c['more']} 只未列出" if c["more"] else "", "图标右上角为使用过的糖果数量，每只最多 10 颗" if c["candy_pets"] else ""))


# ---------- 物品栏、末影箱、背包 ----------
def _worn_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"slot": r["slot"], **(r["item"] or {})} for r in rows]


def _pet_panel(p: dict[str, Any] | None) -> Section:
    if not p:
        return Section("当前宠物", [Note("无", size=e.M)])
    left = f"再 {_count(p['xp_to_next'])} 经验升到 {p['level'] + 1} 级" if p["xp_to_next"] else "已满级"
    held = {"title": p["held_item"] or "无", "sub": "携带的宠物物品", "icon": p["held_icon"] or "BARRIER"}
    candy = {"title": f"{p['candy']}/10", "sub": "使用过的宠物糖果", "icon": "ULTIMATE_CARROT_CANDY"}
    return Section("当前宠物", [
        Level(p["name"], f"Lv{p['level']}", p["progress"], left, f"经验 {num(p['xp'] or 0, 2)}/{num(p['xp_max'], 2)}", p["icon"], e.RARITY.get(p["tier"], XP), p["tier"]), Rows([held, candy], cols=2),
    ])  # fmt: skip


@card("inventory.result")
def _inventory(c: dict[str, Any]) -> Card:
    if not c["readable"]:
        return _empty(c, "物品栏", "无法读取物品栏：玩家未开放物品栏 API。")
    power, packs, ender = c["power"], c["backpacks"], c["ender"]
    top = [
        {"title": power["name"] if power else "未选择", "sub": "当前力量石", "icon": power["icon"] if power else "BARRIER"},
        {"title": _count(c["magical_power"]), "sub": "魔法力量 Accessory Power", "icon": "HEGEMONY_ARTIFACT"},
        {"title": f"{packs['unlocked']}/{packs['max']} 个栏位", "sub": f"已解锁的背包，使用中 {packs['used']} 个", "icon": "JUMBO_BACKPACK"},
        {"title": f"{ender['pages']}/{ender['max']} 页" if ender else "无法读取", "sub": f"已解锁的末影箱，共 {ender['slots']} 格" if ender else "末影箱", "icon": "ENDER_CHEST"},
    ]
    sections = [
        Section("", [Rows(top, cols=2)]),
        Section("盔甲", [Worn(_worn_rows(c["armor"]))], half=True), Section("装备", [Worn(_worn_rows(c["equipment"]))], half=True),
        _pet_panel(c["pet"]), Section("", [Bag(c["items"])]), Section("", [Bag(c["hotbar"])]),
    ]  # fmt: skip
    return _player(c, "物品栏", sections, f"物品说明：/{c['cmd']['invview']} 序号，上方由左上至右下为 1–27，下方为 a–i\n末影箱：/{c['cmd']['enderchest']} {c['player']} 页码　背包：/{c['cmd']['backpack']} {c['player']} 序号")


def _box_card(c: dict[str, Any], title: str, unit: str, closed: str) -> Card:
    """末影箱和背包：上面是每一个用了几格，下面是选中的那一个。"""
    if not c["readable"]:
        return _empty(c, title, closed)
    current = next((b for b in c["boxes"] if b["no"] == c["number"]), None)
    chips = [(f"{b['no']}", f"{b['used']}/{b['size']}", GOLD if b is current else None) for b in c["boxes"]]
    body: Any = Bag(c["items"]) if c["found"] else Note(f"没有第 {c['number']} {unit}的资料：尚未解锁或未放入。", size=e.M)
    sections = [
        Section(f"已解锁 {c['unlocked']}/{c['max']} {unit}", [Chips(chips)], note="序号和已使用的格数"),
        Section(f"第 {c['number']} {unit}", [body], note=c["name"] if unit == "个" else "", aside=f"{current['used']}/{current['size']} 格" if current else "", icon=c["icon"] or None),
    ]
    return _player(c, title, sections, _lines(f"物品说明：/{c['view']} 序号，由左上至右下为 1–{len(c['items'])}" if c["found"] else "", f"下一{unit}：{c['next']}" if c["next"] else ""))


@card("enderchest.result")
def _ender(c: dict[str, Any]) -> Card:
    return _box_card(c, "末影箱", "页", "无法读取末影箱：玩家未开放物品栏 API。")


@card("backpack.result")
def _backpack(c: dict[str, Any]) -> Card:
    return _box_card(c, "背包", "个", "没有背包资料：未放入背包，或玩家未开放物品栏 API。")


@card("itemview.result")
def _itemview(c: dict[str, Any]) -> Card:
    return Card(c["name"], tooltip=e.Tooltip(c["lore"], c["rarity"], f"{c['player']}，{c['place']}"))


@card("collection.result")
def _collection(c: dict[str, Any]) -> Card:
    sections = [Section("", [Stats([
        ("Minion 种类", _read(c["minion_types"])), ("Minion 合成", _read(c["minion_crafted"])), ("图鉴击杀", num(c["bestiary_kills"], 1) if (c["bestiary_kills"] or 0) >= 100000 else _read(c["bestiary_kills"])),
        ("图鉴里程碑", _level(c["bestiary_milestone"])), ("花园铜币", _count(c["copper"])), ("Rift", "已解锁" if c["rift"] else "未解锁"),
    ], cols=3)])]  # fmt: skip
    if c["kuudra"]:
        sections.append(Section("Kuudra 通关次数", [Stats([(k["name"], _count(k["count"])) for k in c["kuudra"]], cols=min(5, max(3, len(c["kuudra"]))))]))
    if c["collections"]:
        rows = [{"title": i["name"], "value": _count(i["count"]), "icon": i.get("icon")} for i in c["collections"]]
        sections.append(Section("收集最多", [Rows(rows, compact=True, cols=2)], aside=f"共 {c['collection_count']} 种"))
    else:
        sections.append(Section("收集最多", [Note("无收集资料，可能未在游戏内开放 API。")]))
    return _player(c, "收集进度", sections)


@card("museum.result")
def _museum(c: dict[str, Any]) -> Card:
    if not c["available"]:
        return _empty(c, "博物馆", c["reason"])
    return _player(c, "博物馆", [Section("", [Hero("博物馆价值", num(c["value"])), Stats([("捐赠组数", _count(c["donated_groups"])), ("捐赠件数", _count(c["donated_items"])), ("鉴定", "已完成" if c["appraisal"] else "未完成")], cols=3)])])


@card("garden.result")
def _garden(c: dict[str, Any]) -> Card:
    if not c["available"]:
        return _empty(c, "花园", "尚未解锁花园。")
    left = f"再 {_count(c['xp_left'])} 经验升到 {c['level'] + 1} 级" if c["xp_left"] else "已满级"
    crops = [
        {
            "name": i["name"], "icon": i["icon"], "value": _count(i["count"]), "pct": i["pct"], "color": GOLD if not i["left"] else XP, "value_color": TEXT,
            "note": f"里程碑 {i['milestone']}/{i['milestone_max']}" + (f"，还需 {_trim(i['left'])}" if i["left"] else ""),
        }
        for i in c["crops"]
    ]  # fmt: skip
    chips = c["chips"]
    rows = [
        {
            "title": i["name"], "icon": i["icon"], "rarity": i["rarity"] if i["level"] else "", "color": None if i["level"] else MUTED, "value": f"{i['level']}/{i['max']}" if i["level"] else "未获得", "value_color": GOLD if not i["left"] else XP if i["level"] else MUTED,
            "sub": f"{i['what']}\n" + ("已满级" if not i["left"] else (f"下一级 {_trim(i['next'])}，" if i["next"] else "") + f"满级 {_trim(i['left'])}"),
        }
        for i in chips["items"]
    ]  # fmt: skip
    level = lambda items: Bars([{"name": u["name"], "value": f"{u['level']}/{u['max']}", "pct": u["level"] / u["max"] * 100, "color": GOLD if u["level"] >= u["max"] else XP} for u in items], cols=1)  # noqa: E731
    sections = [
        Section("", [Level("花园等级 Garden", str(c["level"]), c["pct"], left, f"经验 {_count(c['xp'])}", "ENCHANTED_WHEAT", XP if c["xp_left"] else GOLD)]),
        Section("", [Stats([
            ("作物收获总数", num(c["crop_total"]), GOLD), ("作物里程碑", f"{c['milestones']}/{c['milestones_max']}"), ("铜币", _count(c["copper"])), ("已解锁地块", f"{c['plots']}/{c['plots_max']}"),
            ("访客种类", f"{c['visitors']}/{c['visitors_max']}"), ("完成委托", _count(c["completed"]), None, f"进行中 {c['commissions']} 个"), ("已分析作物", f"{c['analyzed']}/{c['mutations']}", None, f"已发现 {c['discovered']} 种"), ("Wriggling Larva", f"{c['larva']}/5", None, "已食用"),
        ])]),
        Section("作物", [Bars(crops)], note="进度为到下一个里程碑"),
        Section("作物升级", [Chips([(i["name"], f"{i['upgrade']}/{i['upgrade_max']}", GOLD if i["upgrade"] >= i["upgrade_max"] else XP if i["upgrade"] else MUTED) for i in c["crops"]])], aside=f"全部满级还需 {_count(c['copper_left'])} 铜币" if c["copper_left"] else "已全部满级"),
        Section("花园芯片", [Stats([("已投入 Sowdust", num(chips["spent"])), ("全部满级还需", num(chips["left"]) if chips["left"] else "0", GOLD), ("满级芯片", f"{chips['maxed']}/{len(chips['items'])}")], cols=3), Rows(rows, cols=2, compact=True)], note="升到下一级和满级所需的 Sowdust"),
        Section("花园升级", [level(c["upgrades"])], half=True),
        Section("堆肥机", [level(c["composter"])], half=True, note=f"堆肥 {c['compost']:,} 个"),
    ]  # fmt: skip
    return _player(c, "花园", sections, "作物数量为合作存档共同收获；里程碑数值来自社区资料")


# ---------- 存档的其他内容 ----------
_TONES = {"gold": GOLD, "xp": XP, "red": RED, "muted": MUTED, "aqua": AQUA}


def _tone(r: dict[str, Any]) -> Any:
    """color 是稀有度或奖牌的颜色，tone 是状态的颜色。"""
    return e.TIER_COLORS.get(r.get("color")) or e.RARITY.get(r.get("color")) or _TONES.get(r.get("tone"))


def _group_blocks(g: dict[str, Any]) -> list[Any]:
    rows, cols = g["rows"], 1 if g["half"] and g["style"] != "stats" else g["cols"]
    if g["style"] == "stats":
        return [Stats([(r["name"], r["value"], _tone(r), r["sub"]) for r in rows], cols=cols, size=g.get("size", 46))]
    if g["style"] == "bars":
        return [Bars([{**({"icon": r["icon"]} if "icon" in r else {}), "name": r["name"], "value": r["value"], "pct": r.get("pct"), "note": r["sub"], "color": _tone(r) or XP, "value_color": _tone(r) or TEXT} for r in rows], cols=cols)]
    if g["style"] == "chips":
        return [Chips([(r["name"], r["value"], _tone(r)) for r in rows])]
    return [Rows([{"title": r["name"], "value_color": _tone(r), **{k: r[k] for k in ("sub", "value", "icon", "rarity", "tag", "pct") if k in r}} for r in rows], cols=cols, compact=cols > 1, numbered=bool(g.get("numbered")))]


def _sheet(c: dict[str, Any]) -> Card:
    """分组结构相同的查询共用这张卡片，见 services/skyblock/extras.py。"""
    if not c["groups"]:
        return _empty(c, c["title"], c.get("empty") or f"暂无{f' {c["title"]} ' if c['title'].isascii() else c['title']}资料：玩家尚未解锁，或未开放 API。")
    sections = [Section(g["title"], _group_blocks(g), note=g["note"], value=g["value"], icon=g.get("icon"), half=g["half"]) for g in c["groups"]]
    return _player(c, c["title"], sections, c["foot"])


for _key in ("sbextras", "autopet", "cf", "gtc", "eh", "ahh", "forge", "contest", "rift", "safari"):
    card(f"{_key}.result")(_sheet)


_TIER_NAMES = {"bronze": "铜", "silver": "银", "gold": "金", "diamond": "钻石"}


@card("trophy.result")
def _trophy(c: dict[str, Any]) -> Card:
    fish = [{
        "name": f["name"], "icon": f["icon"], "rarity": f["rarity"], "tier": f["best"], "note": f"共 {f['total']:,} 条" if f["best"] else "未获得",
        "cells": [(_cell(n) if n >= 10_000 else str(n), t, n > 0) for t, n in f["counts"].items()],
    } for f in c["fish"]]  # fmt: skip
    order = list(_TIER_NAMES)
    frogs = [{
        "name": f["name"], "icon": f["icon"], "tier": f["best"], "note": f"最高品质：{f['best_name']}" if f["best"] else "未获得",
        "cells": [(_TIER_NAMES[t], t, bool(f["best"]) and order.index(t) <= order.index(f["best"])) for t in order],
    } for f in c["frogs"]]  # fmt: skip
    done, more = c["fish_done"], c["fished"]
    sections = [
        Section("", [Stats([
            ("捕获奖杯鱼", _count(c["total"]), GOLD, f"最近 {c['last']}" if c["last"] else ""), ("Trophy Fisher 段位", c["rank"] or "—", e.TIER_COLORS.get(next((t for t, n in _TIER_NAMES.items() if n == c["rank"]), ""))),
            ("钓鱼总数", _count(more["total"])), ("海怪击杀", _count(more["creatures"])), ("钓到宝藏", _count(more["treasure"])), ("Outstanding 宝藏", _count(more["outstanding"])),
        ], cols=3)]),
        Section("奖杯鱼收集", [Bars([{"name": f"{n}级", "value": f"{done[t]}/{len(fish)}", "pct": done[t] / len(fish) * 100, "color": e.TIER_COLORS[t], "note": f"共 {_count(c['sums'][t])} 条"} for t, n in _TIER_NAMES.items()])]),
        Section("奖杯鱼", [Trophies(fish)], note="由左至右为铜、银、金、钻石的数量"),
        Section("奖杯蛙", [Trophies(frogs)], value=f"{sum(bool(f['tier']) for f in frogs)}/{len(frogs)}", note="仅显示获得过的最高品质"),
    ]  # fmt: skip
    return _player(c, "奖杯鱼和奖杯蛙", sections, "背景颜色为获得过的最高品质；API 未提供奖杯蛙的捕获数量")


@card("abiphone.result")
def _abiphone(c: dict[str, Any]) -> Card:
    if not c["unlocked"]:
        return _empty(c, "Abiphone", "暂无 Abiphone 资料：玩家尚未获得，或未开放 API。")
    slot = lambda i: {"name": i["name"], "icon": i["icon"], "sub": i["place"], "state": i["added"]}  # noqa: E731
    groups = {k: [i for i in c["contacts"] if i["added"] is k] for k in (False, True, None)}
    missing = groups[False]
    todo: Any = Slots([slot(i) for i in missing]) if len(missing) > 24 else Rows([{"title": i["name"], "sub": i["place"] + (f"\n{i['need']}" if i["need"] else ""), "icon": i["icon"]} for i in missing], cols=2, compact=True)
    stats = [("已添加", f"{c['added']}/{c['total']}", GOLD), ("未添加", str(len(missing))), ("来电次数", _count(c["calls"])), ("贪吃蛇最高分", _count(c["snake"]))]
    sections = [
        Section("", [Stats(stats)]),
        *([Section("未添加", [todo], note="所在岛屿和添加条件" if len(missing) <= 24 else "所在岛屿", aside=f"{len(missing)} 位")] if missing else []),
        *([Section("已添加", [Slots([slot(i) for i in groups[True]])], aside=f"{len(groups[True])} 位")] if groups[True] else []),
        *([Section("无法确认", [Slots([slot(i) for i in groups[None]])], note="存档编号尚未确认")] if groups[None] else []),
    ]
    return _player(c, "Abiphone 联系人", sections)


@card("coopbank.result")
def _coop_bank(c: dict[str, Any]) -> Card:
    if c["balance"] is None and not c["records"]:
        return _empty(c, "合作银行记录", "暂无银行资料：玩家未开放银行 API。")
    rows = [[r["time"], (r["name"], GOLD if r["name"].startswith("Bank Interest") else TEXT), ("存入" if r["deposit"] else "取出", XP if r["deposit"] else RED), (("+" if r["deposit"] else "-") + num(r["amount"]), XP if r["deposit"] else RED)] for r in c["records"]]
    sections = [
        Section("", [Stats([("余额", _money(c["balance"]), GOLD), ("存入合计", num(c["deposits"]), XP), ("取出合计", num(c["withdrawals"]), RED)], cols=3, size=60)]),
        Section("最近记录", [Table([("时间", 1.5, "l"), ("成员", 1.4, "l"), ("操作", 0.6, "r"), ("金额", 1, "r")], rows)] if rows else [Note("暂无存取记录。", size=e.M)], aside=f"共 {c['count']} 条"),
    ]
    return _player(c, "合作银行记录", sections, _next(c))


@card("firesale.result")
def _firesale(c: dict[str, Any]) -> Card:
    if not c["sales"]:
        return Card("Fire Sale", "限时商店", sections=[Section("", [Note("目前没有已公布的 Fire Sale。", size=e.M)])])
    sections = []
    for key, title, color in (("ongoing", "正在进行", XP), ("upcoming", "即将开始", GOLD), ("ended", "已结束", MUTED)):
        rows = [{"title": s["name"], "sub": f"{s['price']:,} Gems，限量 {s['amount']:,}\n{s['start_text']} 至 {s['end_text']}", "icon": s["icon"], "value": s["wait_text"], "value_color": color} for s in c["sales"] if s["state"] == key]
        sections += [Section(title, [Rows(rows)], aside=f"{len(rows)} 件")] if rows else []
    return Card("Fire Sale", "限时商店，以 Gems 购买", sections=sections)


@card("bingo.result")
def _bingo(c: dict[str, Any]) -> Card:
    own = [{"title": g["name"], "sub": g["about"], **({"value": "已完成" if g["done"] else "未完成", "value_color": XP if g["done"] else MUTED} if c["joined"] else {})} for g in sorted(c["personal"], key=lambda g: g["done"])]
    team = [{"name": g["name"], "value": f"{g['tier']}/{g['tiers']}", "pct": g["pct"], "color": GOLD if g["pct"] >= 100 else XP, "note": f"{num(g['progress'])} / {num(g['goal'])}，{g['about']}"} for g in c["community"]]
    stats = [("状态", c["state"], XP if c["ongoing"] else None), ("个人目标", f"{c['completed']}/{len(own)}" if c["joined"] else str(len(own)), GOLD), ("社区目标", str(len(team)))]
    if c["asked"]:
        stats += [("本期积分", _count(c["points"]) if c["joined"] else "未参加"), ("参加期数", str(c["past"])), ("累计积分", _count(c["past_points"]))]
    sections = [
        Section("", [Stats(stats, cols=3)]),
        Section("个人目标", [Rows(own, cols=2, compact=True)], note="" if c["joined"] or not c["asked"] else "该玩家本期未参加"),
        *([Section("社区目标", [Bars(team, cols=1, note_lines=2 if any(len(t["note"]) > 90 for t in team) else 1)], note="全服玩家共同完成")] if team else []),
    ]
    title, when = f"{c['name']} Bingo", f"{c['start_text']} 至 {c['end_text']}"
    return Card(title, "" if c["player"] else when, sections=sections, player=c["player"], corner=when if c["player"] else "", status=bool(c["player"]))


# ---------- 总资产 ----------
def _asset(it: dict[str, Any]) -> dict[str, Any]:
    if it["pet_level"]:
        sub = "，".join(x for x in (it["held_item"], "有皮肤" if it["has_skin"] else "") if x)
    else:
        sub = "，".join(x for x in (f"×{it['count']:,}" if it["count"] > 1 else "", "灵魂绑定" if it["soulbound"] else "") if x)
    row = {"title": it["name"], "sub": sub, "stars": it["stars"], "value": num(it["total"]), "icon": it["icon"], "rarity": it["rarity"]}
    return {**row, "tag": f"Lv{it['pet_level']}"} if it["pet_level"] else row


@card("networth.result")
def _networth(c: dict[str, Any]) -> Card:
    if not c["groups"]:
        return _empty(c, "总资产", "没有可估价的物品，可能未在游戏内开放 API。")
    total = c["networth"]
    share = f"占总资产 {c['networth_unbound'] / total * 100:.1f}%" if total else ""
    sections = [Section("", [Note("未开放物品栏 API，结果不完整。", size=e.M)])] if c["closed"] else []
    sections += [
        Section("", [Hero("总资产（不含装饰品）", num(total), f"{total:,.0f} 金币")], half=True),
        Section("", [Stats([("含装饰品", num(c["networth_cosmetic"]), None, f"装饰品 {num(c['networth_cosmetic'] - total)}"), ("非灵魂绑定", num(c["networth_unbound"]), None, share)], cols=2, size=60)], half=True),
        Section("", [Stats([("现金", _money(c["coin_purse"])), ("合作银行", num(c["bank_balance"])), ("个人银行", _money(c["personal_bank"])), ("精粹", _money(c["essence"]))])]),
    ]
    for g in c["groups"]:
        if g["name"] != "精粹":
            sections.append(Section(g["name"], [Rows([_asset(i) for i in g["top"]], compact=True), Note(f"另有 {g['more']} 种未列出") if g["more"] else None], note="不计入总资产" if g["name"] == "装饰品" else f"{g['count']} 件", value=num(g["total"]), half=True))
    more = f"/{c['cmd']['networth']} {c['player']} p2 按价值查看前 {min(40, c['item_count'])} 件，以及无价格的物品"
    return _player(c, "总资产", sections, f"{more}\n集市价格 {c['price_time']}")


@card("networth.more")
def _networth_more(c: dict[str, Any]) -> Card:
    sections = [Section(f"第 1 到 {len(c['items'])} 名", [Rows([_asset(x) for x in c["items"]], compact=True, cols=2)], aside="按价值降序")] if c["items"] else []
    if c["unpriced"]:
        names = "、".join(u["name"] + (f" ×{u['count']}" if (u["count"] or 1) > 1 else "") for u in c["unpriced"])
        sections.append(Section("无价格，未计入", [Note(names)], aside=f"共 {c['unpriced_count']} 种"))
    return _player(c, "价值最高的物品", sections or [Section("", [Note("没有更多内容。", size=e.M)])], f"价格含物品上的皮肤、染料和符文\n集市价格 {c['price_time']}")


@card("coop.result")
def _coop(c: dict[str, Any]) -> Card:
    members = [
        {
            "uuid": m["uuid"], "name": m["name"], "rank": m["rank"], "emblem": _emblem(m), "seen": (m["seen"], XP if m["online"] else MUTED), "value": num(m["total"]), "pct": m["share_pct"], "pct_text": f"{m['share_pct']:.1f}%",
            "sub": "，".join(x for x in (
                f"等级 {m['sb_level']}" if m["sb_level"] is not None else "", f"非灵魂绑定 {num(m['unbound'])}", f"含装饰品 {num(m['cosmetic'])}", f"现金 {num(m['coin_purse'])}",
            "未开放物品栏 API" if m["closed"] else "") if x) if m["available"] else "未开放 API，数据不完整",
        }
        for m in c["members"]
    ]  # fmt: skip
    sections = [
        Section("", [Hero("合计（不含装饰品）", num(c["coop_total"])), Stats([("含装饰品", num(c["coop_cosmetic"])), ("非灵魂绑定", num(c["coop_unbound"])), ("合作银行", num(c["bank"])), ("共享物品", num(c["shared_total"]))])]),
        Section("成员", [Members(members)], note=f"{len(members)} 人"),
    ]
    if (shop := c.get("community")) and shop["items"]:
        sections.append(Section("社区商店升级", [Stats([(i["name"], f"{i['level']} 级") for i in shop["items"]], cols=5)], note=f"升级中：{shop['now']}" if shop["now"] else ""))
    mode = "" if c["mode"] == "普通" else f"，{c['mode']}"
    return Card("合作存档总资产", f"集市价格 {c['price_time']}", sections=sections, corner=f"{c['profile_name']} 存档{mode}")


@card("coophistory.result")
def _coop_history(c: dict[str, Any]) -> Card:
    members = [
        {
            "uuid": m["uuid"], "name": m["name"], "rank": m["rank"], "emblem": _emblem(m), "seen": (m["left"], MUTED), "value": num(m["total"]) if m["available"] else "",
            "sub": "，".join(x for x in (f"等级 {m['sb_level']}" if m["sb_level"] is not None else "", f"现金 {num(m['coin_purse'])}" if m["available"] else "无物品资料") if x),
        }
        for m in c["members"]
    ]  # fmt: skip
    body = [Members(members)] if members else [Note("该存档暂无退出的成员。", size=e.M)]
    mode = "" if c["mode"] == "普通" else f"，{c['mode']}"
    foot = _lines("数值为其留在该存档的资产，不计入合作存档总资产", f"现有成员：/{c['cmd']['coop']} {c['player']}")
    return Card("历史合作成员", f"集市价格 {c['price_time']}", sections=[Section("已退出该存档", body, note=f"{len(members)} 人" if members else "")], corner=f"{c['profile_name']} 存档{mode}", footer=foot)


# ---------- 市场 ----------
def _next(c: dict[str, Any]) -> str:
    return f"下一页：{c['next']}" if c.get("next") else ""


def _lines(*parts: str) -> str:
    return "\n".join(p for p in parts if p)


def _products(rows: list[dict[str, Any]]) -> Grid:
    """集市商品的列表：买卖价、7 日均价、成交量。"""
    items = [
        {
            "title": f"{r['index']}. {r['item_name']}" if "index" in r else r["item_name"], "label": r["item_name"], "icon": r.get("product_id"), "rarity": r.get("rarity"),
            "cells": [(_cell(r["buy_price"]), None), (_cell(r["sell_price"]), None), (_cell(r["avg_7d"]), None), (_amount(r["weekly_volume"]), None)],
        }
        for r in rows
    ]  # fmt: skip
    return Grid([("物品", 3.2), ("买入", 1.2), ("卖出", 1.2), ("7日均价", 1.2), ("一周成交", 1.2)], items)


def _filled(values: list[float | None]) -> list[float]:
    """中间缺的几个点沿用前一个；全部没有时是空的。"""
    last, out = next((v for v in values if v is not None), None), []
    for v in values:
        last = v if v is not None else last
        out.append(last)
    return out if last is not None else []


def _price(v: float | None, digits: int | None = None) -> str:
    """价格：十万以下写完整的数字，差几块也看得出来。"""
    if v is None:
        return "—"
    if abs(v) >= 100_000:
        return num(v, 2 if digits is None else digits)
    return f"{v:,.{0 if abs(v) >= 1000 else 1 if digits is None else digits}f}"


SOFT = (214, 218, 240)  # 均价线：和买入、卖出的颜色分得开，色弱也能分辨


def _margin(buy: float, sell: float, fee_pct: float) -> float:
    """按最高买单价买进、最低卖单价卖出，扣掉手续费后赚百分之几。"""
    return (buy * (1 - fee_pct / 100) - sell) / sell * 100


def _change(value: float | None, before: float | None) -> Any:
    """和前一段时间相比，涨是绿色，跌是红色。"""
    if not value or not before:
        return "—"
    pct = (value / before - 1) * 100
    return (f"{pct:+.1f}%", XP if pct > 0 else RED) if abs(pct) >= 0.05 else ("0.0%", MUTED)


def _period(days: list[dict[str, Any]]) -> str:
    return "每月统计" if len(days[0]["day"]) > 5 else "每天统计"


def _moved(change: float | None, now: float | None) -> str:
    """「24 小时 +196.7（+9.3%）」"""
    if change is None or not now or now == change:
        return ""
    return f"24 小时 {'+' if change >= 0 else '-'}{_price(abs(change), 1)}（{change / (now - change) * 100:+.1f}%）"


def _daily(week: float | None, hours: float) -> str:
    return f"日均 {_amount(week / hours * 24)}" if week is not None and hours >= 48 else ""


def _gain(value: float | None, cost: float | None) -> tuple[str, Any, str]:
    """利润：数字、颜色、百分比。"""
    if value is None or not cost:
        return "—", None, ""
    return f"{'+' if value > 0 else '-' if value < 0 else ''}{_price(abs(value), 1)}", XP if value > 0 else RED, f"{value / cost * 100:+.1f}%"


@card("bazaar.result")
def _bazaar(c: dict[str, Any]) -> Card:
    buy, sell, npc, chart = c["buy_price"], c["sell_price"], c["npc_price"], c["chart"]
    now = [
        ("立即买入价", _price(buy) if buy else "无卖单", GOLD, _moved(c["buy_change_day"], buy)), ("立即卖出价", _price(sell) if sell else "无买单", AQUA, _moved(c["sell_change_day"], sell)),
        ("差价", _price(c["spread"], 1), None, f"{c['spread_pct']:.1f}%" if c["spread"] is not None else ""), ("挂单单件利润", *_gain(c["flip_profit_per_unit"], sell)),
    ]  # fmt: skip
    sections = [Section("当前价格", [Stats(now[:2], cols=2), Stats(now[2:], cols=2)], note="挂单利润已扣除手续费")]
    if c["avg"] is not None:
        hours = (chart["times"][-1] - chart["times"][0]) / 3_600_000
        past = [("均价", _price(c["avg"])), ("买入均价", _price(c["avg_buy"])), ("卖出均价", _price(c["avg_sell"])), ("最高 / 最低", f"{_price(c['high'], 1)} / {_price(c['low'], 1)}")]
        past += [("买入量", _amount(c["buy_volume"]), None, _daily(c["buy_volume"], hours)), ("卖出量", _amount(c["sell_volume"]), None, _daily(c["sell_volume"], hours))]
        if c["low_buy_day"]:
            past += [("24 小时最低买入", _price(c["low_buy_day"], 1)), ("24 小时最高卖出", _price(c["high_sell_day"], 1))]
        sections.append(Section(f"最近 {c['span']}", [Stats(past, cols=4, size=40)]))
    if npc:
        gains = [("NPC 收购价", _price(npc)), ("挂单买入再卖给 NPC", *_gain(npc - sell if sell else None, sell)), ("立即买入再卖给 NPC", *_gain(npc - buy if buy else None, buy))]
        sections.append(Section("卖给 NPC", [Stats(gains, cols=3, size=40)], note="每件的利润"))
    times = chart["times"]
    if len(times) >= 3:
        sections.append(Section("价格走势", [Chart(times, [("买入价", chart["buy"], GOLD), ("卖出价", chart["sell"], AQUA), ("均价", chart["avg"], SOFT)], _price)], note=f"均价线是 {c['smooth']}"))
        margin = [_margin(b, s, c["fee_rate_pct"]) for b, s in zip(chart["buy"], chart["sell"])]
        sections.append(Section("挂单利润率", [Chart(times, [("利润率", margin, XP)], lambda v, d=0: f"{v:.{d}f}%", height=240, marks=False)], note="已扣除手续费"))
    orders = [  # 官方的 buyOrders 是「立即买入」那一边，也就是待售的订单
        ("待售", _amount(c["ask_total"]), GOLD, f"{_count(c['buy_orders'])} 个订单"), ("求购", _amount(c["bid_total"]), AQUA, f"{_count(c['sell_orders'])} 个订单"),
        ("待售总价", _money(c["ask_value"]), None, "最便宜的 15 档"), ("求购总价", _money(c["bid_value"]), None, "出价最高的 15 档"),
    ]  # fmt: skip
    asks, bids = _filled(chart["asks"]), _filled(chart["bids"])
    lines = [Chart(times, [("待售", asks, GOLD), ("求购", bids, AQUA)], num, height=260, zero=True, marks=False)] if len(times) >= 3 and asks and bids else []
    sections.append(Section("挂单数量", [Stats(orders, cols=4, size=40), *lines], note="待售减少、求购增加时，价格容易上涨"))
    if c["days"]:
        rows, last = [], None
        for d in c["days"]:
            rows.append([d["day"], _price(d["buy"], 1), _price(d["sell"], 1), f"{_margin(d['buy'], d['sell'], c['fee_rate_pct']):.1f}%", _change(d["buy"], last)])
            last = d["buy"]
        sections.append(Section(_period(c["days"]), [Table([("日期", 1.0, "l"), ("买入均价", 1.2, "r"), ("卖出均价", 1.2, "r"), ("利润率", 1.0, "r"), ("买入价变化", 1.2, "r")], rows)]))
    if c["similar"]:
        sections.append(Section("名称相近的物品", [_products(c["similar"])], aside=f"共 {c['similar_total']} 个"))
    foot = _lines(
        "" if c["span_complete"] or not chart["times"] else f"没有 {c['asked_span']} 的完整记录，已显示可查询的最长时段",
        f"全部相近物品：{c['similar_more']}" if c["similar_more"] else "",
        "，".join(x for x in (f"物品 ID：{c['id']}", "均价是买入价和卖出价的中间", f"走势来自 {c['source']}" if chart["times"] else "") if x),
    )
    return Card(c["name"] or c["id"], f"集市价格，最近 {c['span']}", corner=f"数据更新 {c['last_updated'][11:]}" if c["last_updated"] else "", sections=sections, icon=c["id"], rarity=c["rarity"], footer=foot)


@card("bazaar.list")
def _bazaar_list(c: dict[str, Any]) -> Card:
    title = f"第 {c['rows'][0]['index']} 到 {c['rows'][-1]['index']} 个"
    foot = _lines(_next(c), "查看单个物品的走势，请使用完整名称查询")
    return Card(f"集市：{c['query']}", "按成交量排序", corner=f"第 {c['page']}/{c['pages']} 页", sections=[Section(title, [_products(c["rows"])], aside=f"共 {c['total']} 个")], footer=foot)


def _pair(a: Any, b: Any, digits: int = 1) -> tuple[str, str]:
    def text(v: Any) -> str:
        if v is None:
            return "—"
        out = num(v, digits)
        return num(v, 1) if len(out) > 6 else out  # 184.00K 太长，改成 184.0K

    return text(a), text(b)


@card("flip.result")
def _flip(c: dict[str, Any]) -> Card:
    budget = bool(c["flips"]) and c["flips"][0]["has_budget"]
    rows = []
    for f in c["flips"]:
        gain = (f"+{num(f['order_book_profit_per_unit'], 1)}", f"+{num(f['budget_profit'], 1)}" if budget else f"{f['flip_profit_margin_pct']:.1f}%", XP)
        cells = [_pair(f["sell_price"], f["buy_price"], 2), _pair(f["sell_1d"], f["buy_1d"], 2), _pair(f["sell_7d"], f["buy_7d"], 2), _pair(f["buy_volume_1d"], f["sell_volume_1d"]), _pair(f["buy_volume_7d"], f["sell_volume_7d"]), gain]
        rows.append({"title": f"{f['index']}. {f['item_name']}", "label": f["item_name"], "icon": f.get("product_id"), "cells": cells})
    columns = [("物品", 3.1), ("现价", 1.2), ("1日均价", 1.2), ("7日均价", 1.2), ("1日量", 1.1), ("7日量", 1.1), ("单件利润", 1.2)]
    first, last = c["flips"][0]["index"], c["flips"][-1]["index"]
    more = f"下一页：/{c['cmd']} p{c['page'] + 1}\n" if c["page"] < c["pages"] else ""
    foot = f"{more}上面一行是买入，下面一行是卖出；最后一栏下面是{'本金预计日利润（数量不超过 1 日量）' if budget else '利润率'}。挂单买入再挂单卖出，已扣除手续费。\n平均价根据机器人每小时的记录计算{'（从 ' + c['since'] + ' 开始）' if c['since'] else ''}；7 日量来自 Hypixel，1 日量为推算值。"
    return Card("倒卖推荐", f"价格时间 {c['price_time']}", corner=f"第 {c['page']}/{c['pages']} 页", sections=[Section(f"第 {first} 到 {last} 名", [Grid(columns, rows)], aside=f"共 {c['total']} 个")], footer=foot)


def _ranks(c: dict[str, Any]) -> str:
    return f"第 {c['rows'][0]['index']} 到 {c['rows'][-1]['index']} 名"


@card("bztop.volume")
def _volume(c: dict[str, Any]) -> Card:
    return Card("集市成交排行", "最近一周", corner=f"第 {c['page']}/{c['pages']} 页", sections=[Section(_ranks(c), [_products(c["rows"])])], footer=_next(c))


@card("bztop.movers")
def _movers(c: dict[str, Any]) -> Card:
    rows = [
        {"title": r["item_name"], "sub": f"{num(r['previous'])} → {num(r['current'])}", "value": f"{r['sign']}{r['change_pct']:.1f}%", "value_color": XP if r["change_pct"] >= 0 else RED, "icon": r.get("product_id"), "rarity": r.get("rarity")}
        for r in c["rows"]
    ]
    return Card(
        f"集市{c['label']}排行", "最近 24 小时", corner=f"第 {c['page']}/{c['pages']} 页",
        sections=[Section(_ranks(c), [Rows(rows, numbered=True, start=c["rows"][0]["index"])])], footer=_lines(_next(c), f"和 {c['ref_time']} 的价格比较"),
    )  # fmt: skip


def _tags(text: str) -> str:
    return text.strip(" （）[]")


def _auction(r: dict[str, Any], *facts: str) -> dict[str, Any]:
    """拍卖行的一行：星星画出来，不写在名字里。"""
    name = str(r["item_name"] or "")
    stars = name.count("✪") + next((i for i, ch in enumerate("➊➋➌➍➎", 1) if ch in name), 0)
    title = "".join(ch for ch in name if ch not in "✪➊➋➌➍➎").strip()
    row = {"title": title, "sub": "，".join(x for x in (_tags(r["tags_text"]), *facts) if x), "value": num(r["price"]), "rarity": str(r.get("tier") or "").lower(), "value_color": GOLD, "icon": r.get("icon")}
    return {**row, "stars": stars} if stars else row


def _inspect(c: dict[str, Any]) -> str:
    return f"查看物品：/{c['inspect']} 编号，例如 /{c['inspect']} {c['rows'][0]['index']}"


@card("ah.result")
def _ah(c: dict[str, Any]) -> Card:
    rows = [
        _auction(
            r, f"卖家 {wording.keep(r['seller'])}" if r["seller"] else "", f"一组 {r['amount']} 个，每个 {num(r['price'] / r['amount'])}" if r["amount"] > 1 else "",
            f"{r['same']} 个同价，最快的剩余 {r['remaining']}" if r["same"] > 1 else f"剩余 {r['remaining']}",
        )
        for r in c["rows"]
    ]  # fmt: skip
    only = f"，仅列出价格最低的 {c['count']} 个" if c["listed"] > c["count"] else ""
    return Card(
        c["name"], "拍卖行一口价", icon=c["icon"], rarity=c["rarity"], corner=f"第 {c['page']}/{c['pages']} 页", footer=_lines(_inspect(c), _next(c), c["scope_text"]),
        sections=[Section("按价格升序", [Rows(rows, numbered=True, start=c["rows"][0]["index"])], aside=f"共 {c['listed']} 个在售{only}")],
    )  # fmt: skip


@card("ah.player")
def _ah_player(c: dict[str, Any]) -> Card:
    stats = [("在售", f"{c['count']} 件"), ("在售总价", num(c["total_price"]), GOLD)]
    if c["source"] == "Hypixel":  # 另一个来源不知道有没有领取
        stats += [("已售出，未领取", f"{c['sold']} 件", XP if c["sold"] else None, num(c["sold_price"]) if c["sold"] else ""), ("已到期，未领取", f"{c['expired']} 件")]
    sections = [Section("拍卖行", [Stats(stats, cols=len(stats))])]
    if c["rows"]:
        rows = [_auction(r, "一口价" if r["bin"] else f"竞价，{r['bids']} 次出价" if r["bids"] else "竞价，已有出价" if r["has_bid"] else "竞价，暂无出价", f"剩余 {r['remaining']}") for r in c["rows"]]
        sections.append(Section("在售的物品", [Rows(rows, numbered=True, start=c["rows"][0]["index"])], aside="按剩余时间升序"))
    return Card("拍卖行", player=c["player"], corner=f"第 {c['page']}/{c['pages']} 页", sections=sections, footer=_lines(_inspect(c) if c["rows"] else "", _next(c), f"数据来自 {c['source']}"))


AH_STATUS = {"active": "在售", "sold": "已售出", "expired": "已到期"}


@card("inspect.result")
def _inspect_item(c: dict[str, Any]) -> Card:
    bids, active = c["bid_count"], c["status"] == "active"
    label = "一口价" if c["bin"] else "当前出价" if c["price"] != c["starting"] or bids else "起拍价"
    price = [(label, num(c["price"]), GOLD, f"每个 {num(c['price'] / c['count'])}" if c["count"] > 1 else ""), ("状态", AH_STATUS[c["status"]], XP if active else MUTED)]
    if not c["bin"]:
        price += [("起拍价", num(c["starting"])), ("出价次数", f"{bids}")]
    price.append(("卖家", wording.keep(c["seller"]) or "—"))
    sections = [Section("", [Stats(price, cols=len(price))])]
    if c["lore"]:
        sections.append(Section("物品说明", [Lore(c["lore"])]))
    elif c["enchantments"]:
        sections.append(Section("附魔", [Chips([(n.rpartition(" ")[0], n.rpartition(" ")[2]) for n in c["enchantments"]])]))
    facts = [("物品 ID", c["item_id"]), ("数量", f"{c['count']}"), ("上架时间", c["start_at"]), ("结束时间", c["end_at"]), ("剩余时间", c["remaining"] if active else ""), ("物品创建时间", c["created_at"]), ("物品 UUID", c["item_uuid"]), ("拍卖 UUID", c["auction"])]
    sections.append(Section("详细信息", [Pairs([(k, v) for k, v in facts if v])]))
    if c["bids"]:
        rows = [[b["at"], b["bidder"], (num(b["amount"]), GOLD)] for b in c["bids"]]
        sections.append(Section("最近出价", [Table([("时间", 1.3, "l"), ("玩家", 1.3, "l"), ("出价", 1.0, "r")], rows)], aside=f"共 {bids} 次"))
    return Card(c["item_name"], "拍卖行物品", corner="一口价" if c["bin"] else "竞价", icon=c["item_id"], rarity=c["rarity"], sections=sections, footer=f"游戏内查看：/viewauction {c['auction']}")


@card("ah.ended")
def _ah_ended(c: dict[str, Any]) -> Card:
    return Card(c["name"], "暂无在售", icon=c["icon"], rarity=c["rarity"], sections=[Section("最近的成交价", [Rows([_auction(r, f"{r['ended_at']} 成交") for r in c["rows"]])])])


@card("ahtrend.result")
def _ahtrend(c: dict[str, Any]) -> Card:
    low, high, latest = c["min"], c["max"], c["latest"]
    gap = (latest / c["avg"] - 1) * 100
    where = "与均价相同" if abs(gap) < 0.05 else f"比均价{'高' if gap > 0 else '低'} {abs(gap):.1f}%"
    place = Meter(_price(latest), where, (latest - low) / (high - low) * 100 if high > low else 50, f"最低 {_price(low)}", f"最高 {_price(high)}", GOLD)
    stats = [("在售最低价", _price(c["lowest_bin"]) if c["lowest_bin"] else "—", GOLD), ("均价", _price(c["avg"]))]
    stats += [(label, *(_change(100 + v, 100) if v is not None else ("—",))) for label, v in (("24 小时变化", c["change_day_pct"]), (f"{c['span']}变化", c["change_pct"]))]
    sections = [Section(c["price_label"], [place, Stats(stats, cols=4)], aside=f"成交 {c['samples']:,}")]
    if len(c["times"]) > 1:
        bars = ("成交数量", *zip(*c["volumes"]), AQUA) if c["volumes"] else None
        sections.append(Section("价格走势", [Chart(c["times"], [("最低成交价", c["points"], GOLD), ("均价", c["points_avg"], SOFT)], _price, bars=bars)], note=f"均价线是 {c['smooth']}"))
    if c["days"]:
        rows, last = [], None
        for d in c["days"]:
            rows.append([d["day"], _price(d["min"], 1), _change(d["min"], last), _price(d["avg"], 1), f"{d['volume']:,}"])
            last = d["min"]
        sections.append(Section(_period(c["days"]), [Table([("日期", 1.0, "l"), ("最低成交价", 1.3, "r"), ("变化", 1.0, "r"), ("平均成交价", 1.3, "r"), ("成交", 0.8, "r")], rows)], note="平均价包含强化过的物品"))
    if c["anomaly"]:
        sections.append(Section("", [Note("当前价格与平均价差距较大，请谨慎。", color=RED, size=e.M)]))
    return Card(c["item_name"], f"拍卖行价格走势，最近 {c['span']}", sections=sections, icon=c["item_id"], rarity=c["rarity"], footer=c["scope_text"])


# ---------- 市长 ----------
def _mayor_color(name: str) -> Any:
    """游戏里这位市长名字的颜色，调柔和一些。"""
    return e.mix(e.legible(mc_color(load("mayors")["colors"].get(name, "gold"))), TEXT, 0.3)


def _mayor_icon(name: str) -> str:
    return f"MAYOR_{name.upper()}"


def _day(text: str) -> str:
    """「2027-01-07 18:15:00」→「01-07 18:15:00」"""
    return text[5:]


def _votes(rows: list[dict[str, Any]]) -> Candidates:
    return Candidates([
        {
            "icon": _mayor_icon(r["name"]), "name": r["name"], "votes": f"{r['votes_text']} 票", "pct": r["pct"], "pct_text": r["pct_text"], "color": _mayor_color(r["name"]),
            "sub": "、".join(p["name"] for p in r.get("perks") or []),
        }
        for r in rows
    ])  # fmt: skip


@card("mayor.result")
def _mayor(c: dict[str, Any]) -> Card:
    name, m, s = c["mayor_name"], c["minister"], c["next_special"]
    color = _mayor_color(name)
    term = [(0.0, "就任", _day(c["term_start_text"])), (c["open_pct"], "选举开始", _day(c["election_open_text"])), (100.0, "任期结束", _day(c["term_end_text"]))]
    sections = [Section("任期", [Timeline(term, c["term_pct"], color)], aside=f"剩余 {c['term_left_text']}")]
    if c["perks"]:
        sections.append(Section("能力", [Tiles([(p["name"], p["description"]) for p in c["perks"]], color)]))
    if m:
        sections.append(Section("", [Person(_mayor_icon(m["name"]), m["name"], "部长", color=_mayor_color(m["name"])), Terms([(m["perk_name"], m["perk_description"])])], half=bool(s)))
    if s:
        when = [("参选", _day(s["open_text"])), ("就任", _day(s["close_text"])), ("距离就任" if s["is_ongoing"] else "距离参选", s["wait_text"])]
        sections.append(Section("", [Person(_mayor_icon(s["name"]), s["name"], "正在参选的特殊市长" if s["is_ongoing"] else "下一位特殊市长", color=_mayor_color(s["name"])), Stats(when[:2], cols=2, size=36), Stats(when[2:], cols=1, size=40)], half=bool(m)))
    if c["candidates"]:
        sections.append(Section(f"第 {c['election_year']} 年选举", [_votes(c["candidates"])], note=f"共 {c['total_votes_text']} 票", aside=f"剩余 {c['election_wait_text']}" if c["election_open"] else "已结束"))
    elif c["last_candidates"]:
        sections.append(Section(f"第 {c['elected_year']} 年选举结果", [_votes(c["last_candidates"])], note=f"共 {c['last_votes_text']} 票"))
    foot = "" if c["election_open"] else f"第 {c['election_year']} 年选举将在 {c['election_wait_text']}后开始"
    return Card(name, f"任期到 {_day(c['term_end_text'])}", caption="现任市长", icon=_mayor_icon(name), corner=f"第 {c['elected_year']} 年当选", sections=sections, footer=foot)


@card("sm.result")
def _special(c: dict[str, Any]) -> Card:
    sections, shown = [], set()
    for s in c["specials"]:
        name, color = s["name"], _mayor_color(s["name"])
        when = [("参选", _day(s["open_text"])), ("就任", _day(s["close_text"]))]
        state = "，正在参选" if s["is_ongoing"] else "，下一位" if s["is_next"] else ""
        if s["perks"] and name not in shown:  # 每个人的能力只写一次
            shown.add(name)
            who = Person(_mayor_icon(name), name, f"第 {s['year']} 年{state}", s["wait_text"], "距离就任" if s["is_ongoing"] else "距离参选", color)
            sections.append(Section("", [who, Stats(when, cols=2), Tiles([(p["name"], p["description"]) for p in s["perks"]], color)]))
        else:
            who = Person(_mayor_icon(name) if s["known"] else "", name if s["known"] else "未公布", f"第 {s['year']} 年{state}", color=color if s["known"] else MUTED)
            sections.append(Section("", [who, Stats(when, cols=2, size=36)], half=True))
    first = c["specials"][0]
    foot = _lines("" if all(s["known"] for s in c["specials"]) else "Scorpius 已不再参选，由谁接替尚未公布", "投票胜出后当选。时间为推算值，以游戏内为准")
    caption = f"{first['name']} {'正在参选' if first['is_ongoing'] else '将在 ' + _day(first['open_text']) + ' 参选'}"
    return Card("特殊市长", "每 8 个 SkyBlock 年出现一位", caption=caption, icon=_mayor_icon(first["name"]), sections=sections, footer=foot)


# ---------- 日历 ----------
_EVENT_STATE = {"ongoing": ("进行中", XP), "upcoming": ("即将开始", GOLD), "ended": ("已结束", MUTED)}


def _event_row(v: dict[str, Any]) -> dict[str, Any]:
    when = f"{v['start_text']} 至 {v['end_text']}"
    wait = f"剩余 {v['wait_text']}" if v["state"] == "ongoing" else f"{v['wait_text']}后" if v["state"] == "upcoming" else "已结束"
    return {"title": v["name"], "sub": "\n".join((when, "，".join(x for x in (v["sb_text"], v["kind"], v["about"]) if x))), "value": wait, "value_color": _EVENT_STATE[v["state"]][1], "icon": v["icon"], "color": MUTED if v["state"] == "ended" else None}


@card("calendar.result")
def _calendar(c: dict[str, Any]) -> Card:
    days = [
        {
            "day": d["day"], "time": d["time"], "state": d["state"], "names": [v["name"] for v in d["events"]],
            "tops": [(v["icon"], v["name"]) for v in d["events"]], "crops": d["crops"],
            "icons": [("WHEAT", "竞")] if d["contest"] else [("NETHER_BRICK", "拍")] if d["auction"] else [],
        }
        for d in c["days"]
    ]  # fmt: skip
    legend = [{"title": "农业竞赛", "sub": "每 3 天一次，当天开始时举行，持续 20 分钟", "icon": "WHEAT"}, {"title": "Dark Auction", "sub": "每 3 天一次，当天开始时举行", "icon": "NETHER_BRICK"}]
    contests = [
        {"title": f"{d['day']} 日　{d['date'][5:]} {d['time']}", "sub": ("、".join(x["name"] for x in d["crops"]) or "作物未公布") + ("（预测）" if d["predicted"] else ""), "icon": d["crops"][0]["icon"] if d["crops"] else "WHEAT"}
        for d in c["days"] if d["contest"] and not d["contest_over"]
    ]  # fmt: skip
    foot = _lines(
        f"时间为 {c['zone']}，由游戏历法推算", "作物资料来自 jacobs.strassburger.dev" + (f"，由 Elite SkyBlock 补充：{c['link']}" if c["link"] else ""),
        f"全年活动：/{c['cmd']['events']}　更多竞赛：/{c['cmd']['fc']}",
    )  # fmt: skip
    sections = [
        Section("", [Stats([("今天", f"{c['month_name']} {c['day']}", GOLD), ("游戏时间", c["clock"]), ("本月剩余", c["left_text"])], cols=3), Stats([("本月开始", c["start_text"]), ("本月结束", c["end_text"])], cols=2, size=36)]),
        Section(c["month_name"], [Month(days)], note="日期下方为当天开始的现实时间" + ("，金框为当季作物" if any(x["hot"] for d in c["days"] for x in d["crops"]) else "")),
        *([Section("本月剩余的农业竞赛", [Rows(contests, cols=2)], aside=f"{len(contests)} 场")] if contests else []),
        *([Section("本月活动", [Rows([_event_row(v) for v in c["events"]])])] if c["events"] else []),
        Section("固定活动", [Rows(legend, cols=2)]),
    ]
    return Card("SkyBlock 日历", f"第 {c['year']} 年 {c['month_name']}", sections=sections, footer=foot)


@card("events.result")
def _events(c: dict[str, Any]) -> Card:
    sections = [Section("", [Year(f"第 {c['year']} 年　{c['date_text']}", c["pct"], f"{c['start_text']} 至 {c['end_text']}", f"剩余 {c['left_text']}")])]
    for state in ("ongoing", "upcoming", "ended"):
        if c[state]:
            sections.append(Section(_EVENT_STATE[state][0], [Rows([_event_row(v) for v in c[state]])], aside=f"{len(c[state])} 个"))
    foot = _lines(f"时间为 {c['zone']}，由游戏历法推算", "" if c["mayor_known"] else "市长查询失败，未列出市长活动", "市长活动按现任市长计算，换届后会改变；农业竞赛见 /" + c["cmd"]["fc"])
    return Card("SkyBlock 活动", sections=sections, footer=foot)


@card("fc.result")
def _contests(c: dict[str, Any]) -> Card:
    rows = [
        {"index": r["index"], "start": r["start_text"], "sub": (f"进行中，剩余 {r['wait_text']}" if r["ongoing"] else f"{r['wait_text']}后") + ("，预测" if r["predicted"] else ""), "ongoing": r["ongoing"], "crops": r["crops"]} for r in c["contests"]
    ]
    first = rows[0]["index"]
    foot = _lines(
        f"第 {c['page']}/{c['pages']} 页{'。下一页：' + c['next'] if c['next'] else ''}", f"时间为 {c['zone']}，每场持续 20 分钟", "未公布的作物会在新的 SkyBlock 年开始后由玩家收集更新" if c["unknown"] else "",
        "作物资料来自 jacobs.strassburger.dev" + (f"，由 Elite SkyBlock 补充：{c['link']}" if c["link"] else ""),
    )
    note = f"金色为当季作物：{'、'.join(c['season'])}" if c["season"] else ""
    return Card("农业竞赛", f"第 {first} 至 {rows[-1]['index']} 场，共 {c['count']} 场", sections=[Section("即将开始", [Contests(rows)], note=note)], footer=foot)


# ---------- 玩家 ----------
_MODELS = {"slim": "纤细（Alex）", "default": "经典（Steve）", "classic": "经典（Steve）"}


def _figure(image: Any, text: str) -> Any:
    """皮肤模型；玩家用的是默认皮肤或读不到时写一行字。"""
    return Picture(image, 1) if image is not None else Note(text, size=e.M)


@card("mc.result")
def _mc(c: dict[str, Any]) -> Card:
    names, capes = c["history"], c["capes"]
    official = sum(x["kind"] == "official" for x in capes)
    changed = next((str(n["date"])[:10] for n in names if n["date"]), "")
    wearing = next((x["name"] for x in capes if x["active"]), "")
    account = [
        ("曾用名", f"{c['name_count'] - 1} 个" if names else "无" if c["history_known"] else "查询失败"), ("上次改名", changed or ("无" if c["history_known"] else "查询失败")),
        ("皮肤模型", _MODELS.get(c["skin_model"], "默认皮肤")), ("官方披风", f"{official} 件" if official else "查询失败" if c["capes_note"] else "无"),
        ("使用中的披风", wearing or ("查询失败" if c["capes_note"] else "无")), ("OptiFine 披风", c["optifine"]), ("UUID", c["uuid"]),
    ]  # fmt: skip
    sections = [
        Section("皮肤", [_figure(c.get("figure"), "皮肤查询失败" if c["skin_model"] else "使用默认皮肤")], half=True),
        Section("账号", [Facts(account)], half=True),
        Section("披风", [Capes([{"name": x["name"], "image": x.get("image"), "active": x["active"]} for x in capes]) if capes else Note("无" if not c["capes_note"] else "披风查询失败")], note=c["capes_note"] or ("金色边框为当前使用" if any(x["active"] for x in capes) else "")),
    ]
    if names:
        rows = [[str(n["no"]), (n["name"], TEXT) if n["name"] else ("隐藏", MUTED), n["date"] or "初始名称"] for n in names]
        sections.append(Section("历史 ID", [Table([("#", 0.3, "l"), ("名字", 1.5, "l"), ("更改时间", 1.2, "r")], rows)]))
    foot = "官方披风记录来自第三方网站：玩家佩戴过，且佩戴时被网站查询到，才会有记录，可能不完整。" + (f"\n名称较多，仅列出最近 {len(names) - 1} 个和初始名称" if c["name_count"] > len(names) > 0 else "")
    return Card("Minecraft 账号", player=c["name"], sections=sections, footer=foot, scene="minecraft", status=False)


@card("hypixel.result")
def _hypixel(c: dict[str, Any]) -> Card:
    guild, online = c["guild"], c["status"] == "online"
    sections = [
        Section("", [Level("Hypixel 等级", c["level"], c["level_pct"], f"再 {_count(c['next_exp'])} 经验升到 {c['next_level']} 级", icon="EXP_BOTTLE")]),
        *([Section("", [Picture(c["figure"], 1)], half=True)] if c.get("figure") is not None else []),
        Section("在线", [Pairs([
            *([("当前游戏", c["playing"] or "大厅")] if online else [("最近游戏", c["recent"])] if c["recent"] else []),
            ("最后登录", c["last_login"] or "未公开"), ("最后登出", c["last_logout"] or "未公开"), ("首次登录", c["first_login"] or "查询失败"),
        ])], half=True),
        Section("公会", [Pairs([("名字", f"{guild['name']} [{guild['tag']}]" if guild["tag"] else guild["name"]), ("职位", guild["rank"] or "成员"), ("加入时间", guild["joined"] or "查询失败"), ("人数", f"{guild['members']} 人")]) if guild else Note("公会查询失败" if guild is None else "未加入公会", size=e.M)], half=True),
        Section("成就和任务", [Stats([("成就点数", _count(c["achievement_points"]), GOLD), ("完成任务", _count(c["quests"])), ("完成挑战", _count(c["challenges"])), ("声望 Karma", _count(c["karma"]), PINK)], cols=4)]),
        Section("每日奖励和其他", [Stats([("连续领取", f"{_count(c['reward_streak'])} 天"), ("最长连续", f"{_count(c['reward_best'])} 天"), ("累计领取", f"{_count(c['reward_total'])} 次"), ("赠送会员", f"{_count(c['ranks_gifted'])} 次"), ("游戏语言", c["language"] or "未设置")], cols=5, size=38)]),
    ]
    foot = "\n".join(x for x in (f"Discord：{c['discord']}" if c["discord"] else "", f"小游戏数据请使用 /{c['cmd']['bedwars']}、/{c['cmd']['skywars']} 等指令") if x)
    return Card("Hypixel 账号", player=c["player"], sections=sections, footer=foot, scene="castle")


@card("stats.empty")
def _stats_empty(c: dict[str, Any]) -> Card:
    return Card(c["game"], player=c["player"], sections=[Section("", [Note("暂无该游戏的记录", size=e.M)])], scene=c["key"])


def _even(items: list[tuple]) -> Stats:
    """整行宽的数据格：一般一行 4 个，和其他面板对齐；换成 5 个或 3 个刚好排满时才换。"""
    return Stats(items, cols={5: 5, 10: 5, 6: 3, 9: 3}.get(len(items), 4), size=40)


def _pairs(groups: list[dict[str, Any]]) -> list[Section]:
    """小分组两个一排。只有行数一样的才放在同一排，两边才一样高；剩下单独一个的用整行宽。"""
    cells = []
    for g in groups:
        items = [(s["name"], s["value"]) for s in g["stats"]]
        cols = 4 if len(items) == 4 and max(len(v) for _, v in items) <= 6 else 3
        cells.append((g["title"], items, cols, math.ceil(len(items) / cols)))
    out = []
    for rows in dict.fromkeys(x[3] for x in cells):
        same = [x for x in cells if x[3] == rows]
        paired = len(same) // 2 * 2
        out += [Section(title, [Stats(items, cols=cols, size=36)], half=True) for title, items, cols, _ in same[:paired]]
        out += [Section(title, [_even(items)]) for title, items, *_ in same[paired:]]
    return out


@card("stats.result")
def _stats_game(c: dict[str, Any]) -> Card:
    lv, versus = c["level"], c["versus"]
    sections = [Section("", [Level(lv["name"], lv["value"], lv["pct"], lv["left"], lv["right"], icon=c["icon"], color=GOLD)])] if lv else []
    if versus:
        cells = [x for v in versus for x in ((v["win"], v["got"], XP), (v["lose"], v["lost"]), (v["name"], v["ratio"], GOLD), (f"{v['name']} +0.01 所需", f"{v['next']:,} 次" if v["next"] else "—", MUTED))]
        sections.append(Section("胜负与击杀", [Stats(cells, cols=4, size=40)]))
    sections.append(Section("数据", [_even([(s["name"], s["value"]) for s in c["stats"]])]))
    sections += _pairs(c["groups"])
    if c["modes"]:
        m = c["modes"]
        columns = [("模式", 1.5, "l"), *((name, 1, "r") for name in m["columns"])]
        ratios = [i for i, name in enumerate(m["columns"], 1) if name in ("胜负比", "FKDR", "BBLR", "K/D")]
        rows = [[(v, GOLD) if i in ratios else v for i, v in enumerate(r)] for r in m["rows"]]
        sections.append(Section("模式数据", [Table(columns, rows)], note=f"胜场最多的 {len(m['rows'])} 个" if m["more"] else ""))
    return Card(c["game"], player=c["player"], icon=c["icon"], sections=sections, scene=c["key"])


def _member_table(rows: list[dict[str, Any]]) -> Table:
    columns = [("#", 0.3, "l"), ("成员", 2.1, "l"), ("职位", 1.1, "l"), ("近 7 天经验", 0.9, "r")]
    return Table(columns, [[(str(m["no"]), GOLD if m["me"] else MUTED), _guild_member(m) if m["name"] else ("名称查询失败", MUTED), (m["rank"], MUTED), (_count(m["week"]), XP if m["week"] else MUTED)] for m in rows])


def _guild_unread(c: dict[str, Any]) -> str:
    return "部分成员的称号尚未读取，稍后重新查询即可显示" if c["unread"] else ""


def _guild_member(m: dict[str, Any]) -> list[tuple[str, Any]]:
    return e.rank_parts(m["title"], wording.keep(m["name"])) if m["name"] else [("名称查询失败", MUTED)]


def _guild_tag(c: dict[str, Any]) -> tuple[str, Any] | None:
    """公会标签，用公会自己设置的颜色。"""
    return (f"[{c['tag']}]", e.legible(mc_color(c["tag_color"], "gray"))) if c["tag"] else None


@card("guild.result")
def _guild(c: dict[str, Any]) -> Card:
    top = max((d["exp"] for d in c["days"]), default=0) or 1
    most = max((g["exp"] for g in c["games"]), default=0) or 1
    facts = [("会长", wording.keep(c["master"]) or "查询失败"), ("成员", f"{c['count']} / 125"), ("创建时间", c["created"] or "查询失败"), ("加入方式", "可直接加入" if c["joinable"] else "需要邀请")]
    sections = [
        Section("", [Level("公会等级", str(c["level"]), c["level_pct"], f"再 {_count(c['next_exp'])} 经验升到 {c['level'] + 1} 级", f"累计 {_count(c['exp'])}", icon="EXP_BOTTLE")]),
        Section("公会资料", [Facts([*facts, *([("主要游戏", "、".join(c["preferred"]))] if c["preferred"] else []), *([("简介", c["description"])] if c["description"] else [])])]),
        Section("公会记录", [Stats([("近 7 天经验", _count(c["week"]), XP), ("单日最高经验", _count(c["best_exp"]), GOLD), ("同时在线最多", f"{_count(c['best_online'])} 人"), ("单日最多胜场", _count(c["best_wins"]))], cols=4)]),
        Section("每日经验", [Rows([{"title": d["date"], "value": _count(d["exp"]), "pct": d["exp"] / top * 100} for d in c["days"]])], half=True),
        Section("各游戏累计经验", [Rows([{"title": g["name"], "value": _count(g["exp"]), "pct": g["exp"] / most * 100} for g in c["games"][:7]]) if c["games"] else Note("无")], half=True),
        Section("近 7 天经验最高", [_member_table(c["top"]) if c["top"] else Note("近 7 天无经验记录")]),
        Section("职位", [Chips([(f"{r['name']} [{r['tag']}]" if r["tag"] else r["name"], f"{r['count']} 人") for r in c["ranks"]])]),
    ]
    return Card(c["name"], f"Hypixel 公会，{c['count']} 名成员", sections=sections, footer=_lines(_guild_unread(c), f"成员名单：{c['list']}", f"在线成员：{c['online']}"), scene="castle", tag=_guild_tag(c))


@card("guild.list")
def _guild_list(c: dict[str, Any]) -> Card:
    def row(m: dict[str, Any]) -> dict[str, Any]:
        return {"no": m["no"], "me": m["me"], "name": _guild_member(m), "value": _count(m["week"]), "value_color": XP if m["week"] else MUTED, "sub": f"{m['joined']} 加入" if m["joined"] else ""}

    ranks = [(rank, [row(m) for m in people]) for rank, people in groupby(c["members"], key=lambda m: m["rank"])]
    return Card(c["name"], f"公会成员，共 {c['count']} 人，右侧为近 7 天经验", sections=[Section(rank, [e.Roster(rows)], note=f"{len(rows)} 人") for rank, rows in ranks], footer=_guild_unread(c), scene="castle", tag=_guild_tag(c))


@card("guild.online")
def _guild_online(c: dict[str, Any]) -> Card:
    rows = [{"no": i, "me": m["me"], "name": _guild_member(m), "value": "", "value_color": MUTED, "sub": m["game"] or "在线", "sub_color": e.STATUS["online"][0]} for i, m in enumerate(c["members"], 1)]
    foot = _lines(_guild_unread(c), f"{c['unchecked']} 人的在线状态尚未读取，稍后重新查询即可显示" if c["unchecked"] else "")
    return Card(c["name"], f"在线成员，{len(rows)}/{c['count']} 人", sections=[Section("", [e.Roster(rows) if rows else Note("无在线成员")])], footer=foot, scene="castle", tag=_guild_tag(c))


@card("guildnw.result")
def _guild_networth(c: dict[str, Any]) -> Card:
    rows = [{
        "no": m["no"], "me": m["me"], "name": _guild_member(m), "value": num(m["networth"]), "value_color": MUTED if m["closed"] else GOLD,
        "sub": "未开放物品栏 API" if m["closed"] else f"{m['profile']} 存档" + (f"，{m['sb_level']} 级" if m["sb_level"] is not None else ""),
    } for m in c["members"]]  # fmt: skip
    head = Section("", [Stats([("合计", num(c["total"]), GOLD), ("平均每人", num(c["average"])), ("计入成员", f"{c['read']}/{c['count']}")], cols=3, size=60)])
    foot = _lines("不含博物馆和装饰品，同一合作存档的银行只计入合计一次", f"{c['empty']} 人没有 SkyBlock 存档" if c["empty"] else "", f"{c['failed']} 人读取失败，重新查询时再次读取" if c["failed"] else "", f"数据时间 {c['data_time']} 起" if c["data_time"] else "")
    return Card(c["name"], f"公会总资产，{c['count']} 名成员", sections=[head, Section("成员", [e.Roster(rows) if rows else Note("无可用数据")])], footer=foot, scene="castle", tag=_guild_tag(c))


@card("counts.result")
def _counts(c: dict[str, Any]) -> Card:
    def item(g: dict[str, Any]) -> dict[str, Any]:
        zh, _, en = g["name"].partition(" ") if not g["name"][:1].isascii() else (g["name"], "", "")  # 中文名和英文名分两行
        return {"title": zh, "sub": en, "value": _count(g["players"]), "value_color": GOLD if g["players"] else MUTED, "icon": g["icon"]}

    def block(title: str, games: list[dict[str, Any]]) -> list[Section]:
        return [Section(title, [Rows([item(g) for g in games], compact=True, cols=3)])] if games else []

    return Card("Hypixel 在线人数", scene="castle", sections=[Section("", [Hero("全服", _count(c["total"]))]), *block("游戏", c["games"]), *block("大厅和其他", c["places"])])

"""名称总表：机器人回复里会用到的全部名称，集中在后台「名称」页修改。

页面以英文原名为主，旁边是默认的中文翻译，可以改成自己想要的。
名称来自 app/gamedata 的资料文件，新增技能、任务、地区、小游戏后会自动出现在表里；写在程序里的常用词和英文原名列在 names.json。
改过的名称保存在设置 card_words，由 app/core/wording.py 在回复时替换。同一个词在表里只有一行，改一次，所有用到的地方一起变。
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from app.core import wording
from app.core.config.settings import settings
from app.gamedata import load

_CHINESE = re.compile(r"[\u4e00-\u9fff]")


def _split(name: str) -> tuple[str, str]:
    """「农业 Farming」分成中文和英文；其他名称保持完整，英文原名查 names.json，本来就是英文的就是它自己。"""
    if en := load("names")["en"].get(name):
        return name.removesuffix(f" {en}"), en
    first, _, rest = name.partition(" ")
    if rest and _CHINESE.search(first) and re.fullmatch(r"[A-Za-z' ]+", rest):
        return first, load("names")["en"].get(first, rest)
    return name, "" if _CHINESE.search(name) else name


def _groups() -> Iterator[tuple[str, list[str]]]:
    game, exp = load("game"), load("sbxp")["categories"]
    for g in load("names")["groups"]:
        yield g["label"], g["names"]
    yield "技能", [s["name"] for s in load("skills")["skills"].values()]
    yield "Slayer", [b["name"] for b in load("slayers")["bosses"].values()]
    yield "地牢职业", [c["name"] for c in load("dungeons")["classes"].values()]
    yield "地区", [*game["areas"].values(), *filter(_CHINESE.search, game["games"].values())]
    yield "永久加成", [s[0] for s in game["stats"].values()]
    yield "Kuudra 难度和存档模式", [*game["kuudra"].values(), *game["modes"].values()]
    yield "SkyBlock 经验的类别", [f"{c['name']} {c['en']}" for c in exp]
    yield "SkyBlock 经验的项目", [t["name"] for c in exp for t in c["tasks"]]
    games = load("hypixel_games")["games"]
    yield "Hypixel 小游戏", [*(g["name"] for g in games), *(title for g in games for title, _ in g.get("groups") or [])]
    # 「胜」「负」这样的单个字不列：换掉以后会改到「胜利」等其他词
    yield "小游戏的数据", [n for g in games for n in (*(w for v in g["versus"] for w in v[:2]), *(s[0] for s in g["stats"]), *(s[0] for _, items in g.get("groups") or [] for s in items), *(c[0] for c in (g.get("modes") or {}).get("columns", []))) if len(n) > 1]
    yield "小游戏的模式", [name for g in games for name, _ in (g.get("modes") or {}).get("rows", [])]


def catalog() -> dict[str, Any]:
    """groups：每个名称的 en（英文原名）、name（默认翻译）、own（自己改的）、auto（没有自己改时显示什么）；others：表里没有的词。"""
    words = wording.current()
    groups, seen = [], set()
    for label, names in _groups():
        items = []
        for raw in names:
            name, en = _split(raw)
            if name in seen or not re.search(r"[A-Za-z]{3}|[\u4e00-\u9fff]", name):  # 前面的类别已经有了；K/D、4v4 不用翻译
                continue
            seen.add(name)
            items.append({"name": name, "en": en, "own": words.get(name, ""), "auto": wording.without(words, name)})
        if items:
            groups.append({"label": label, "items": items})
    return {"groups": groups, "others": [[old, new] for old, new in words.items() if old not in seen], "text": settings.card_words}

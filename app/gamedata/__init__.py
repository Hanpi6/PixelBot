"""游戏资料：等级经验表、奖励、名称、颜色。

SkyBlock 更新后，多数情况只要改这个目录里的 JSON，不用改代码。完整清单和步骤见 docs/游戏更新指南.md：
    skills.json    技能名称、上限、经验（每天用 Hypixel 官方资料自动覆盖）
    slayers.json   Slayer 等级经验和每级奖励
    dungeons.json  地牢经验、职业、RTCA 的经验加成
    game.json      等级颜色、称号、加成名称、Kuudra 难度等
    sbxp.json      SkyBlock 经验：每一项怎么算、上限、升级指南的内容
    hypixel_games.json  Hypixel 小游戏的字段、等级、段位和简写
    capes.json     官方披风的名称和贴图（capes.me 连不上时用）
    names.json     后台「名称」页的常用词
    icon_heads.json   宠物、碎片、符文的备用图标，市长的头像
    mayors.json    市长名字的颜色，特殊市长的顺序和能力
    pets.json      每种宠物有哪些稀有度
    shards.json    属性碎片的名字和稀有度
    xp_tasks.json、xp_costs.json  /expguide 的任务清单和费用
    trees.json     山心、树心的天赋
    events.json    日历、活动和农业竞赛的作物
    emblems.json   玩家 ID 后面的徽章
    contacts.json  Abiphone 联系人
    extras.json    奖杯鱼、芯片、锻造时间、巧克力工厂、Safari 等其他内容
    sbxp_tables.json  经验用到的长表：博物馆物品、属性、作物里程碑

accessories、xp_costs、trees 三个由 NEU 资料库产生，机器人会自动更新到 data/gamedata/（见 app/services/neu.py），读取时优先使用；
neu.json.gz 是产生它们的原始文件。这里的文件部署了新内容后，旧的自动更新结果不再使用，等重新整理。

改完执行 python scripts/check_gamedata.py 检查。
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_DIR = Path(__file__).parent
LIVE = Path("data/gamedata")  # 自动更新的结果
_AUTO = frozenset({"accessories", "xp_costs", "trees"})


@lru_cache(maxsize=None)
def shipped(name: str) -> dict[str, Any]:
    """随程序部署的那一份。"""
    return json.loads((_DIR / f"{name}.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def shipped_mark(name: str) -> str:
    return hashlib.sha1((_DIR / f"{name}.json").read_bytes(), usedforsecurity=False).hexdigest()


@lru_cache(maxsize=len(_AUTO))
def _live(name: str, stamp: int) -> dict[str, Any] | None:
    """自动更新的那一份；不是根据现在部署的资料产生的就不用。stamp 是修改时间，文件换了会重新读。"""
    try:
        body = json.loads((LIVE / f"{name}.json").read_text(encoding="utf-8"))
        return body["data"] if body["base"] == shipped_mark(name) else None
    except (OSError, ValueError, KeyError):
        return None


def is_live(name: str) -> bool:
    try:
        return _live(name, (LIVE / f"{name}.json").stat().st_mtime_ns) is not None
    except OSError:
        return False


def load(name: str) -> dict[str, Any]:
    if name in _AUTO and is_live(name):
        return _live(name, (LIVE / f"{name}.json").stat().st_mtime_ns) or shipped(name)
    return shipped(name)


def color(name: str | None, default: str = "white") -> tuple[int, int, int]:
    """游戏颜色名（gold、dark_red…）转成 RGB。"""
    table = load("game")["colors"]
    value = table.get(str(name or default).lower()) or table[default]
    return int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)


def level_color(level: int | None) -> str:
    """SkyBlock 等级在游戏里的颜色名。"""
    steps = [s["color"] for s in load("game")["level_colors"] if (level or 0) >= s["from"]]
    return steps[-1]

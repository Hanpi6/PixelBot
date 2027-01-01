"""SkyBlock 存档查询：每类数据一条指令。

/sb 概览　/skill 技能　/dungeon 地牢　/slayer Slayer　/pet 宠物
/collection 收集进度　/museum 博物馆　/garden 花园
/etc 到指定地牢等级还要打几场　/exp SkyBlock 经验进度　/expguide 还缺哪些经验　/missing 缺少的护符　/hotm 山心　/hotf 树心
存档的其他内容（/trophy、/cf、/forge 等）在 skyblock_extra.py

都支持：指令 [玩家名] [存档名]，不写玩家名时查自己绑定的账号。流程见 app/bot/query.py。
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import structlog

from app.bot.core import Finished, Message, MessageEvent, on_command
from app.bot.query import Query, fail, parse, player_command, reply, saves, split_args
from app.core.cpu import run_cpu
from app.core.timeutil import now_ms
from app.gamedata import load
from app.services import command_registry, market_prices, mayor, networth, skycrypt
from app.services import output_system as out
from app.services.skyblock import accessories, dungeons, extras
from app.services.skyblock import format as fmt
from app.services.skyblock import player as sb_player
from app.services.skyblock import resources, sbxp, trees, xpsteps
from app.services.skyblock.nbt import parse_container_items, parse_slots

logger = structlog.get_logger("bot.skyblock")
_NETWORTH_WAIT = 12.0  # /sb 里的总资产算太久时先不显示

# 以前用 /sb 玩家 p2 查技能，继续支持旧写法
_OLD_PAGES = {2: ("skill.result", fmt.skill_ctx), 4: ("collection.result", fmt.collection_ctx), 5: ("pet.result", fmt.pet_ctx)}


async def _summary(q: Query) -> dict[str, Any]:
    return await sb_player.query_player_summary(q.uuid, q.profile)


async def _backup(player: str, profile: str | None, reason: str) -> str | None:
    return await skycrypt.fallback_text(player, profile, reason, include_networth=False)


async def _overview(q: Query) -> tuple[str, dict[str, Any]]:
    result = await _summary(q)
    if q.page in _OLD_PAGES:
        key, build = _OLD_PAGES[q.page]
        return key, build(result, q.player)
    if q.page == 3:
        return "dungeon.result", await _dungeon_ctx(result, q.player)
    names = await command_registry.command_names("skill", "dungeon", "slayer", "pet", "networth")
    s = result["selected"]
    assets, donated = await asyncio.gather(
        asyncio.wait_for(networth.calculate_personal_networth(q.uuid, s.get("cute_name"), profiles=result.get("raw_profiles")), _NETWORTH_WAIT),
        asyncio.wait_for(sb_player.get_donated_ids(s["profile_id"], result["uuid"]), _NETWORTH_WAIT),
        return_exceptions=True,
    )
    if isinstance(assets, BaseException):
        logger.info("overview_networth_skipped", player=q.player, error=repr(assets))
        assets = None
    if isinstance(donated, BaseException):
        logger.info("overview_museum_skipped", player=q.player, error=repr(donated))
        donated = None
    return "sb.result", {**await run_cpu(fmt.overview_ctx, result, q.player, assets, sbxp.museum_level(donated)), "cmd": names}


async def _dungeon_ctx(result: dict[str, Any], player: str) -> dict[str, Any]:
    rtca = recent = None
    try:
        recent = dungeons.recent_runs(result.get("member") or {}, now_ms())
    except Exception as e:  # noqa: BLE001
        logger.warning("recent_runs_failed", player=player, error=repr(e))
    if result["selected"].get("dungeon_classes") and result.get("member"):
        try:
            rtca = await run_cpu(dungeons.rtca, result["selected"], result["member"])
        except Exception as e:  # noqa: BLE001
            logger.warning("rtca_failed", player=player, error=repr(e))
    return fmt.dungeon_ctx(result, player, rtca, recent)


async def _dungeon(q: Query) -> tuple[str, dict[str, Any]]:
    return "dungeon.result", await _dungeon_ctx(await _summary(q), q.player)


def cata_args(text: str) -> tuple[str, int, float] | None:
    """[玩家名] [存档名] 等级 [额外加成] → (前面的部分, 等级, 加成)；没有写等级时是 None。玩家名也可能全是数字。"""
    names, _, as_text = split_args(text)
    tail: list[float] = []
    while names and len(tail) < 2 and (m := re.fullmatch(r"\+?(\d{1,4}(?:\.\d+)?)%?", names[-1])):
        tail.insert(0, float(m[1]))
        names.pop()
    ok = lambda n: n == int(n) and 1 <= n <= dungeons.MAX_TARGET  # noqa: E731
    if len(tail) == 2 and not ok(tail[0]) and not names:  # 第一个数字是玩家名
        names, tail = [str(int(tail[0]))], tail[1:]
    if not tail or not ok(tail[0]):
        return None
    return " ".join([*names, *(["文字"] if as_text else [])]), int(tail[0]), min(1000.0, tail[1]) if len(tail) > 1 else 0.0


etc_cmd = on_command("etc", aliases={"exptocata", "地牢经验"})


@etc_cmd.handle()
async def handle_etc(event: MessageEvent, arg: Message) -> None:
    """/etc [玩家名] 等级 [额外加成]"""
    try:
        got = cata_args(arg.extract_plain_text())
        q = await parse(event, got[0]) if got else None
        if got is None or q is None:
            await etc_cmd.finish(await out.render("etc.usage"))
        async with saves:
            result = await _summary(q)
        try:
            now = (await mayor.get_election())["mayor"]
        except Exception as e:  # noqa: BLE001
            logger.info("etc_mayor_unavailable", error=repr(e))
            now = None
        data = await run_cpu(dungeons.to_cata, result["selected"], result["member"], got[1], now, got[2])
        await reply(etc_cmd, "etc.result", {**fmt.base_ctx(result, q.player), **data, "mayor_known": now is not None}, as_text=q.as_text, uuid=q.uuid)
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        await fail(etc_cmd, e)


def _simple(key: str, build: Any) -> Any:
    async def load(q: Query) -> tuple[str, dict[str, Any]]:
        return key, build(await _summary(q), q.player)

    return load


async def _museum(q: Query) -> tuple[str, dict[str, Any]]:
    result = await _summary(q)
    museum = await sb_player.get_museum(result["selected"]["profile_id"], result["uuid"])
    return "museum.result", fmt.museum_ctx(result, museum, q.player)


async def _garden(q: Query) -> tuple[str, dict[str, Any]]:
    result = await _summary(q)
    return "garden.result", {**fmt.base_ctx(result, q.player), **extras.garden_ctx(result["member"], await sb_player.get_garden_raw(result["selected"]["profile_id"]))}


async def _exp_source(q: Query, result: dict[str, Any]) -> dict[str, Any]:
    """计算经验需要的其他资料：合作成员、花园和博物馆。"""
    pid = result["selected"]["profile_id"]

    async def extra(name: str, job: Any) -> Any:
        try:
            return await asyncio.wait_for(job, 8.0)
        except Exception as e:  # noqa: BLE001
            logger.info("exp_extra_unavailable", part=name, player=q.player, error=repr(e))
            return None  # 花园和博物馆要另外读取，读不到时这几项显示「读不到」

    garden, museum = await asyncio.gather(extra("garden", sb_player.get_garden_raw(pid)), extra("museum", sb_player.get_donated_ids(pid, result["uuid"])))
    source = {"team": result["team"], "garden": garden, "museum": museum}
    try:  # 顺便看看游戏有没有更新，发现资料里没有的项目时在后台概览提醒
        await sbxp.remember_gaps(await run_cpu(sbxp.gaps, result["member"], **source))
    except Exception as e:  # noqa: BLE001
        logger.info("sbxp_gaps_failed", error=repr(e))
    return source


async def _exp(q: Query) -> tuple[str, dict[str, Any]]:
    result = await _summary(q)
    data = await run_cpu(sbxp.progress, result["member"], **await _exp_source(q, result))
    names = await command_registry.command_names("exp", "expguide")
    return ("exp.category" if q.option else "exp.result"), fmt.exp_ctx(result, q.player, data, names, q.option)


async def _expguide(q: Query) -> tuple[str, dict[str, Any]]:
    result = await _summary(q)
    member, only = result["member"], None if (q.option or "").isdigit() else q.option
    page = int(q.option) if q.option and only is None else q.page  # /expguide 3 和 /expguide p3 一样
    source, pricer, table = await asyncio.gather(_exp_source(q, result), networth.build_pricer(), resources.collections())
    bag_data = (((member.get("inventory") or {}).get("bag_contents") or {}).get("talisman_bag") or {}).get("data")

    def build() -> dict[str, Any]:
        bag = parse_container_items(bag_data) if bag_data else None
        return xpsteps.guide(member, page, pricer.cost_of, pricer.items, bag=bag, collections=table, only=only, **source)

    data = await run_cpu(build)
    names = await command_registry.command_names("exp", "expguide")
    word = {"play": "任务"}.get(only or "", data["category"])
    more = " ".join(x for x in (f"/{names['expguide']}", q.player, q.profile, word, f"p{data['page'] + 1}") if x) if data["page"] < data["pages"] else ""
    failed = [name for name, value in (("博物馆", source["museum"]), ("花园", source["garden"]), ("护符袋", bag_data)) if value is None]
    return "expguide.result", {**fmt.base_ctx(result, q.player), **data, "next": more, "ready": bool(pricer.market_prices or pricer.products), "failed": failed, "cmd": names}


_STASH = ("inventory", "enderchest", "personal_vault", "storage")


async def _missing(q: Query) -> tuple[str, dict[str, Any]]:
    result = await _summary(q)
    member = result["member"]
    names = await command_registry.command_names("missing")
    base = {**fmt.base_ctx(result, q.player), "cmd": names["missing"]}
    bag_data = (((member.get("inventory") or {}).get("bag_contents") or {}).get("talisman_bag") or {}).get("data")
    if not bag_data:  # 没有开放背包 API 时不猜，否则会把全部护符都列成缺少
        return "missing.result", {**base, "readable": False}
    pricer, sold = await asyncio.gather(networth.build_pricer(), market_prices.get_sold_prices())
    cheap = set(load("accessories")["cheap"])

    def price(i: str) -> tuple[float, bool] | None:
        """集市买入价 → 成交中位数 → 参考价（近期没有成交）。"""
        if (now := pricer.buy_now(i)) or (now := sold.get(i)):
            return now, True
        if (now := pricer.market_price(i)) is not None:
            return now, not sold  # 成交价还没有更新过时，不能说成近期无成交
        return (0, True) if i in cheap else None

    def build() -> dict[str, Any]:
        stash = [it for kind, it in networth.collect_items(member) if kind in _STASH]
        return accessories.report(member, parse_container_items(bag_data), stash, price, pricer.items, q.page, q.option, size=len(parse_slots(bag_data)))

    data = await run_cpu(build)
    words = {"all": "全部", "hard": "难", "mid": "中", "easy": "易", "r3k": "r3k"}
    more = " ".join(x for x in (f"/{names['missing']}", q.player, q.profile, words.get(data["only"]), f"p{data['page'] + 1}") if x) if data["page"] < data["pages"] else ""
    return "missing.result", {**base, **data, "readable": True, "next": more, "sold": bool(sold), "ready": bool(pricer.market_prices or pricer.products)}


_MISSING_OPTIONS = {"全部": "all", "all": "all", "难": "hard", "中": "mid", "易": "easy", "hard": "hard", "mid": "mid", "easy": "easy", "r3k": "r3k", "重组": "r3k"}


def _guide_option(word: str) -> str | None:
    if word.isdigit() and len(word) < 3:
        return word
    return "play" if word.lower() in {"任务", "play", "tasks"} else sbxp.find_category(word)


def _tree(kind: str) -> Any:
    async def load(q: Query) -> tuple[str, dict[str, Any]]:
        result = await _summary(q)
        data = trees.tree_ctx(kind, result["member"]) or {"name": trees.KINDS[kind]["name"], "nodes": []}
        data |= {"crystals": extras.crystals(result["member"])} if kind == "hotm" else {"gifts": extras.tree_gifts(result["member"])}
        return f"{kind}.result", {**fmt.base_ctx(result, q.player), **data, "page": min(2, q.page), "cmd": (await command_registry.command_names(kind))[kind]}

    return load


expguide_cmd = player_command("expguide", {"升级指南", "xpguide"}, "expguide.usage", _expguide, option=_guide_option)
missing_cmd = player_command("missing", {"缺少护符", "护符"}, "missing.usage", _missing, option=lambda word: _MISSING_OPTIONS.get(word.lower()))
hotm_cmd = player_command("hotm", {"山心", "采矿之心"}, "hotm.usage", _tree("hotm"))
hotf_cmd = player_command("hotf", {"树心", "森林之心", "林心"}, "hotf.usage", _tree("hotf"))
exp_cmd = player_command("exp", {"sbxp", "sblevel", "经验", "等级进度"}, "exp.usage", _exp, option=sbxp.find_category)
sb_cmd = player_command("sb", {"skyblock", "查sb", "查岛", "sbcard", "sbimg", "查卡"}, "sb.usage", _overview, fallback=_backup)
skill_cmd = player_command("skill", {"skills", "技能"}, "skill.usage", _simple("skill.result", fmt.skill_ctx))
dungeon_cmd = player_command("dungeon", {"dungeons", "地牢", "地下城"}, "dungeon.usage", _dungeon)
slayer_cmd = player_command("slayer", {"杀手"}, "slayer.usage", _simple("slayer.result", fmt.slayer_ctx))
pet_cmd = player_command("pet", {"pets", "宠物"}, "pet.usage", _simple("pet.result", fmt.pet_ctx))
collection_cmd = player_command("collection", {"收集", "minion"}, "collection.usage", _simple("collection.result", fmt.collection_ctx))
museum_cmd = player_command("museum", {"sbmuseum", "sbmu", "博物馆"}, "sbmuseum.usage", _museum)
garden_cmd = player_command("garden", {"sbgarden", "sbg", "花园"}, "sbgarden.usage", _garden)

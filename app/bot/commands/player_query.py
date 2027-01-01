"""玩家信息查询：/mc 账号　/skin 皮肤原图　/hypixel 账号资料　/bw、/sw 等小游戏数据　/guild 公会　/online 在线人数

除了 /online，不写玩家名时查自己绑定的账号。流程见 app/bot/query.py。
"""

from __future__ import annotations

import asyncio
from functools import partial
from typing import Any

import structlog

from app.bot.core import Bot, Finished, Message, MessageEvent, MessageSegment, on_command
from app.bot.query import Query, fail, parse, player_command, reply, split_args, take_text_flag
from app.core.http_client import http_manager
from app.renderer import skin
from app.services import command_registry
from app.services import output_system as out
from app.services import permissions
from app.services.hypixel import guild as guild_svc
from app.services.hypixel import guild_networth
from app.services.hypixel import player as hypixel_player
from app.services.hypixel import stats
from app.services.minecraft import player as mc_player

logger = structlog.get_logger("bot.player_query")


_LATEST = 40  # 改名特别多的人只列最近这么多个，再加最初的名字


async def _identity(q: Query) -> tuple[str, dict[str, Any]]:
    base = asyncio.ensure_future(mc_player.resolve_player(q.uuid))  # 几个来源同时查，不用一个等一个

    async def wearing() -> str:
        textures = ((await base).get("skin") or {}).get("textures") or {}
        return str((textures.get("CAPE") or {}).get("url") or "")

    info, (capes, complete), (of_cape, of_known), loaded = await asyncio.gather(base, mc_player.get_capes(q.uuid, wearing()), skin.optifine_cape(q.player), _skin_of(q.uuid))
    name = info["current_name"] or q.player
    names = [{"no": i, **h} for i, h in enumerate(info["name_history"], 1)][::-1]
    textures = (info.get("skin") or {}).get("textures") or {}
    images = await asyncio.gather(*(skin.cape_image(c["url"]) for c in capes))
    shown = [{**c, "kind": "official", "image": skin.cape_face(i) if i else None} for c, i in zip(capes, images)]
    if of_cape is not None:
        shown.append({"name": "OptiFine", "url": "", "active": False, "kind": "optifine", "image": skin.cape_face(of_cape)})
    on_back = next((i for c, i in zip(capes, images) if c["active"] and i), None) or of_cape
    texture = textures.get("SKIN") or {}
    return "mc.result", {
        "name": name,
        "uuid": info["uuid"],
        "history": (names if len(names) <= _LATEST + 1 else [*names[:_LATEST], names[-1]]) if len(names) > 1 else [],
        "history_known": info["history_known"],
        "name_count": len(names),
        "skin_model": (texture.get("metadata") or {}).get("model", "classic") if texture else "",
        "capes": shown,
        "capes_note": "" if complete else "部分披风数据查询失败",
        "optifine": "有" if of_cape is not None else "无" if of_known else "查询失败",
        "figure": await skin.pose(*loaded, on_back, back=True) if loaded else None,
    }


async def _skin_of(uuid: str) -> tuple[Any, bool] | None:
    """皮肤贴图。读不到时卡片不画模型，其他内容照常显示。"""
    try:
        return await skin.load(uuid)
    except Exception as e:  # noqa: BLE001
        logger.info("skin_unavailable", uuid=uuid, error=repr(e))
        return None


async def _account(q: Query) -> tuple[str, dict[str, Any]]:
    ctx, loaded = await asyncio.gather(stats.profile_ctx(q.uuid, q.player), _skin_of(q.uuid))
    return "hypixel.result", {**ctx, "cmd": await command_registry.command_names("bedwars", "skywars"), "figure": await skin.pose(*loaded, height=640) if loaded else None}


async def _stats(game: dict[str, Any], q: Query) -> tuple[str, dict[str, Any]]:
    ctx = stats.game_ctx(await stats.fetch(q.uuid), game["key"], q.player)
    return ("stats.result", ctx) if ctx else ("stats.empty", {"player": q.player, "game": game["name"], "key": game["key"]})


mc_cmd = player_command("mc", {"查玩家", "玩家"}, "mc.usage", _identity, save=False)
hypixel_cmd = player_command("hypixel", {"hyp", "查状态"}, "hypixel.usage", _account, save=False)
for _game in stats.games():  # 每个小游戏一条指令
    player_command(_game["aliases"][0], set(_game["aliases"][1:]), "stats.usage", partial(_stats, _game), save=False)

skin_cmd = on_command("skin", aliases={"皮肤"})


@skin_cmd.handle()
async def handle_skin(bot: Bot, event: MessageEvent, arg: Message):
    try:
        q = await parse(event, arg.extract_plain_text())
        if q is None:
            await skin_cmd.finish(await out.render("skin.usage"))
        data = await skin.raw(q.uuid)
        if data is None:
            await skin_cmd.finish(await out.render("skin.no_custom", name=q.player))
        if not await bot.send_file(event, data, f"{q.player}.png"):
            await skin_cmd.finish(MessageSegment.image(data) + "\n" + await out.render("skin.caption", name=q.player))
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        await fail(skin_cmd, e)


guild_cmd = on_command("guild", aliases={"公会", "工会"})


async def _guild_of(matcher: Any, event: MessageEvent, words: list[str]) -> tuple[dict[str, Any], str]:
    """返回 (公会, 查到它的玩家 UUID)。没有写名字时查自己的公会，也没有绑定时回复用法。"""
    if words:
        by_name = len(words) > 1 and words[0] in ("公会", "工会", "name")
        return await guild_svc.find(" ".join(words[1:] if by_name else words), by_name=by_name)
    q = await parse(event, "")
    if q is None:
        await matcher.finish(await out.render("guild.usage"))
    return await guild_svc.of_player(q.uuid, q.player), q.uuid


@guild_cmd.handle()
async def handle_guild(event: MessageEvent, arg: Message):
    """/guild 玩家名或公会名，最后加 list 看成员，加 online 看谁在线，加 nw 看总资产。两种都有时先算玩家，第一个词写「公会」就只查公会名。"""
    words, _, as_text = split_args(arg.extract_plain_text())
    last = words[-1].lower() if words else ""
    listing, online = last in ("list", "成员", "名单"), last in ("online", "在线")
    if listing or online:
        words.pop()
    if last in ("nw", "networth", "资产", "总资产"):
        if await permissions.feature_allowed(event, "networth"):
            await _guild_networth(guild_cmd, event, words[:-1], as_text)
        return
    try:
        guild, uuid = await _guild_of(guild_cmd, event, words)
        seconds = await guild_svc.reading_time(guild, online) if listing or online else 0
        if seconds > 10:
            await guild_cmd.send(await out.render("guild.wait", name=guild.get("name") or "", count=len(guild.get("members") or []), seconds=seconds))
        wait = guild_svc.WAIT + seconds * 1.3
        if online:
            await reply(guild_cmd, "guild.online", await guild_svc.online_ctx(guild, uuid, wait), as_text=as_text)
        ctx = await guild_svc.guild_ctx(guild, uuid, listing, wait)
        name = (await command_registry.command_names("guild"))["guild"]
        ctx |= {k: " ".join([f"/{name}", *words, k]) for k in ("list", "online")}
        await reply(guild_cmd, "guild.list" if listing else "guild.result", ctx, as_text=as_text)
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        await fail(guild_cmd, e)


async def _guild_networth(matcher: Any, event: MessageEvent, words: list[str], as_text: bool) -> None:
    """公会总资产。第一次要逐个读取成员，先回复要等多久，算完再发结果。"""
    try:
        guild, uuid = await _guild_of(matcher, event, words)
        key = await guild_networth.match(guild, uuid)
        todo = await guild_networth.waiting(guild)
        if busy := guild_networth.running.get(guild["_id"]):
            await matcher.finish(await out.render("guildnw.wait", name=guild.get("name") or "", count=busy[1], done=busy[0], minutes=0, busy=True))
        if todo:
            if http_manager.budget_exceeded():
                await matcher.finish(await out.render("common.error_failed", message="今日流量已达上限，请明天再试"))
            work = guild_networth.start(guild, key, todo)
            if len(todo) > 3:
                await matcher.send(await out.render("guildnw.wait", name=guild.get("name") or "", count=len(todo), done=0, minutes=max(1, round(len(todo) * guild_networth.SECONDS_EACH / 60)), busy=False))
            await work
        await reply(matcher, "guildnw.result", await guild_networth.ctx(guild, uuid), as_text=as_text)
    except Finished:
        raise
    except guild_networth.KeyMismatch:
        await matcher.finish(await out.render("guildnw.mismatch"))
    except Exception as e:  # noqa: BLE001
        await fail(matcher, e)


guildnw_cmd = on_command("guildnw", aliases={"公会资产", "公会总资产"})


@guildnw_cmd.handle()
async def handle_guildnw(event: MessageEvent, arg: Message):
    """/guild … nw 的旧写法，没有列在指令列表里。"""
    words, _, as_text = split_args(arg.extract_plain_text())
    await _guild_networth(guildnw_cmd, event, words, as_text)


counts_cmd = on_command("online", aliases={"在线人数", "人数", "在线", "hypixel人数"})


@counts_cmd.handle()
async def handle_counts(event: MessageEvent, arg: Message):
    try:
        ctx = stats.counts_ctx(await hypixel_player.fetch_counts())
    except Exception as e:  # noqa: BLE001
        await fail(counts_cmd, e)
        return
    await reply(counts_cmd, "counts.result", ctx, as_text=take_text_flag(arg.extract_plain_text())[1])

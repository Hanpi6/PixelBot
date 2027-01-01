"""SkyBlock 存档的其他内容，以及 Hypixel 公开的 Fire Sale 和 Bingo。

/inventory 物品栏　/ec 末影箱　/bp 背包　/invview、/ecview、/bpview 其中一件物品的说明
/sbextras 其他资料　/autopet 自动换宠规则　/trophy 奖杯鱼和奖杯蛙　/abiphone 联系人　/cf 巧克力工厂
/gtc 冰川尸体　/eh 活动记录　/ahh 拍卖累计　/forge 锻造　/forgenotify 锻造完成提醒　/forgemonitor 锻造监控（超级管理员）　/contest 农业竞赛成绩　/rift　/safari
/firesale 限时商店　/bingo [玩家名] 本期 Bingo
数据的整理在 app/services/skyblock/extras.py 和 boards.py。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any


from app.bot.core import Finished, Message, MessageEvent, on_command
from app.bot.query import OFF_WORDS, PROFILE_NAMES, Query, fail, last_box, parse, player_command, reply, saves, split_args, take_text_flag
from app.core.cpu import run_cpu
from app.core.numbers import to_int
from app.services import audit, command_registry, permissions, player_bindings, subscriptions
from app.services import output_system as out
from app.services.minecraft import player as mc_player
from app.services.skyblock import boards, extras, forge, storage
from app.services.skyblock import format as fmt
from app.services.skyblock import player as sb_player


def _member(key: str, build: Callable[[dict[str, Any]], dict[str, Any]]) -> Any:
    async def load(q: Query) -> tuple[str, dict[str, Any]]:
        result = await sb_player.query_player_summary(q.uuid, q.profile)
        return key, {**fmt.base_ctx(result, q.player), **await run_cpu(build, result["member"])}

    return load


async def _forge(q: Query) -> tuple[str, dict[str, Any]]:
    result = await sb_player.query_player_summary(q.uuid, q.profile)
    return "forge.result", {**fmt.base_ctx(result, q.player), **await run_cpu(extras.forge_ctx, result["member"], await forge.cole_start())}


async def _bank(q: Query) -> tuple[str, dict[str, Any]]:
    result = await sb_player.query_player_summary(q.uuid, q.profile)
    profile = next((p for p in result["raw_profiles"] if p.get("profile_id") == result["selected"]["profile_id"]), {})
    data = extras.bank_ctx(profile, q.page)
    more = " ".join(x for x in ("/coopbankhistory", q.player, q.profile, f"p{data['page'] + 1}") if x) if data["page"] < data["pages"] else ""
    return "coopbank.result", {**fmt.base_ctx(result, q.player), **data, "next": more}


async def _inventory(q: Query) -> tuple[str, dict[str, Any]]:
    result = await sb_player.query_player_summary(q.uuid, q.profile)
    data = await run_cpu(storage.inventory_ctx, result["member"], result["selected"].get("active_pet"))
    seen = {"player": q.player, "number": 0, "slots": await run_cpu(storage.pack_lore, result["member"], "inv")}
    return "inventory.result", {**fmt.base_ctx(result, q.player), **data, "cmd": await command_registry.command_names("enderchest", "backpack", "invview"), **({"box": ("inv", seen)} if data["readable"] else {})}


def _boxes(key: str, kind: str, build: Callable[..., dict[str, Any]]) -> Any:
    async def load(q: Query) -> tuple[str, dict[str, Any]]:
        result = await sb_player.query_player_summary(q.uuid, q.profile)
        data = await run_cpu(build, result["member"], to_int(q.option) or (q.page if q.page > 1 else None))
        names = await command_registry.command_names(key, f"{kind}view")
        box = {"box": (kind, {"player": q.player, "number": data["number"], "slots": await run_cpu(storage.pack_lore, result["member"], kind, data["number"])})} if data["found"] else {}
        more = " ".join(x for x in (f"/{names[key]}", q.player, q.profile, f"p{data['after']}") if x) if data["after"] else ""
        return f"{key}.result", {**fmt.base_ctx(result, q.player), **data, **box, "next": more, "view": names[f"{kind}view"]}

    return load


def _number(word: str) -> str | None:
    """第几页、第几个背包。玩家名至少三个字，不会弄混。"""
    return word if re.fullmatch(r"\d{1,2}", word) else None


inventory_cmd = player_command("inventory", {"inv", "物品栏"}, "inventory.usage", _inventory)
ec_cmd = player_command("ec", {"enderchest", "末影箱"}, "enderchest.usage", _boxes("enderchest", "ec", storage.ender_ctx), option=_number)
bp_cmd = player_command("bp", {"backpack", "背包"}, "backpack.usage", _boxes("backpack", "bp", storage.backpack_ctx), option=_number)


def _view_command(kind: str, source: str, place: Callable[[int, str], str]) -> Any:
    """查看刚才的（或引用的）物品栏、末影箱、背包里的一件物品。"""
    cmd = on_command(f"{kind}view")

    @cmd.handle()
    async def _handle(event: MessageEvent, arg: Message) -> None:
        word, as_text = take_text_flag(arg.extract_plain_text())
        index, seen = storage.slot_index(kind, word), last_box(event, kind)
        if index is None or seen is None:
            names = await command_registry.command_names(source, f"{kind}view")
            await cmd.finish(await out.render("itemview.usage", source=names[source], view=names[f"{kind}view"], kind=kind, expired=index is not None))
        where = place(seen["number"], word.lower())
        item = await run_cpu(storage.item_at, seen["slots"], index)
        if item is None:
            await cmd.finish(await out.render("itemview.empty", player=seen["player"], place=where))
        await reply(cmd, "itemview.result", {**item, "player": seen["player"], "place": where}, as_text=as_text)

    return cmd


invview_cmd = _view_command("inv", "inventory", lambda _, w: f"快捷栏 {w}" if w.isalpha() else f"物品栏 {w}")
ecview_cmd = _view_command("ec", "enderchest", lambda n, w: f"末影箱第 {n} 页 {w}")
bpview_cmd = _view_command("bp", "backpack", lambda n, w: f"第 {n} 个背包 {w}")
sbextras_cmd = player_command("sbextras", {"sbe", "其他资料"}, "sbextras.usage", _member("sbextras.result", extras.extras_ctx))
autopet_cmd = player_command("autopet", {"换宠规则", "自动换宠"}, "autopet.usage", _member("autopet.result", extras.autopet_ctx))
trophy_cmd = player_command("trophy", {"trophyfish", "trophyfrog", "奖杯鱼", "奖杯蛙"}, "trophy.usage", _member("trophy.result", extras.trophy_ctx))
abiphone_cmd = player_command("abiphone", {"contacts", "联系人"}, "abiphone.usage", _member("abiphone.result", extras.abiphone_ctx))
cf_cmd = player_command("cf", {"chocolatefactory", "巧克力工厂"}, "cf.usage", _member("cf.result", extras.factory_ctx))
gtc_cmd = player_command("gtc", {"glacitecorpse", "corpse", "冰川尸体"}, "gtc.usage", _member("gtc.result", extras.corpses_ctx))
eh_cmd = player_command("eh", {"eventshistory", "活动记录"}, "eh.usage", _member("eh.result", extras.events_ctx))
ahh_cmd = player_command("ahh", {"ahhistory", "拍卖累计"}, "ahh.usage", _member("ahh.result", extras.auctions_ctx))
forge_cmd = player_command("forge", {"锻造"}, "forge.usage", _forge)
forge_notify_cmd = on_command("forgenotify", aliases={"锻造提醒"})
forge_monitor_cmd = on_command("forgemonitor", aliases={"锻造监控"})
_TEST = {"test", "测试"}


@forge_notify_cmd.handle()
async def handle_forge_notify(event: MessageEvent, arg: Message) -> None:
    """只看自己绑定的账号，后面只能写存档名，test 测试推送，或 off 取消。"""
    word = arg.extract_plain_text().strip()
    try:
        if word.lower() in OFF_WORDS:
            await forge.cancel(str(event.get_user_id()))
            await forge_notify_cmd.finish(await out.render("forgenotify.off"))
        test = word.lower() in _TEST
        q = await parse(event, "") if not word or test or word.lower() in PROFILE_NAMES else None
        if q is None:
            await forge_notify_cmd.finish(await out.render("forgenotify.usage"))
        group = getattr(event, "group_id", None)
        if test:
            sent = await forge.push_test(str(event.get_user_id()), str(group) if group else None, q.player)
            await forge_notify_cmd.finish(await out.render("forgenotify.test", sent=sent, group=bool(group)))
        async with saves:
            ctx = await forge.arm(str(event.get_user_id()), str(group) if group else None, q.uuid, q.player, word or None)
        ctx["reached"] = not group or not ctx["pushes"] or await forge.confirm(str(event.get_user_id()), q.player, ctx["pushes"])
        await forge_notify_cmd.finish((await out.render("forgenotify.result", **ctx)).strip())
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        await fail(forge_notify_cmd, e)


_MONITOR_CTX = {"enabled": True, "player": "", "target": "", "players": [], "sent": False, "warning": False, "reached": True}  # 文字模板要用到的全部变量


async def _forge_monitor(event: MessageEvent, words: list[str]) -> dict[str, Any]:
    """/forgemonitor 的回复内容。推送到绑定了这名玩家的 QQ 的私聊。"""
    hide = event.group_id is not None  # 群里不公开别人的 QQ 号
    watched = [s for s in await subscriptions.list_subscriptions() if s["source"] == "forge"]
    if not words:
        rows = [{"name": s["ref_name"], "target": "、".join(("私聊" if hide else f"QQ {t['target_id']}") if t["target_type"] == "private" else f"群 {t['target_id']}" for t in s["targets"]) or "未设置推送目标"} for s in watched]
        return {"state": "list", "players": rows, "enabled": subscriptions.enabled("forge")}
    action = words[0].lower() if len(words) > 1 else ""
    if len(words) > 1 and words[-1].lower() in OFF_WORDS:  # /forgemonitor 玩家名 off
        action, words = "off", words[:-1]
    uuid, player = await mc_player.identify(words[-1])
    mine = [s for s in watched if s["ref_id"] == uuid]
    private = [(s["id"], t["target_id"]) for s in mine for t in s["targets"] if t["target_type"] == "private"]
    if action in {"del", "remove", "删除", *OFF_WORDS}:
        for sub_id, target in private:  # 后台加的群推送保留
            if not await subscriptions.remove_target(sub_id, "private", target):
                await subscriptions.delete_subscription(sub_id)
        if private:
            await audit.write("subscription.delete", f"锻造监控 {player}", username=f"QQ:{event.get_user_id()}", actor="qq")
        return {"state": "removed" if private else "not_found", "player": player}
    qq = await player_bindings.owner_of(uuid)
    if not qq:
        return {"state": "unbound", "player": player}
    base = {"player": player, "target": "绑定的 QQ" if hide else f"QQ {qq}"}
    if action in _TEST:
        return {**base, "state": "test", "sent": await forge.push_test(qq, None, player)}
    subscriptions.require_enabled("forge")
    if any(target == qq for _, target in private):
        return {**base, "state": "exists"}
    warning = False
    if mine:
        await subscriptions.add_target(mine[0]["id"], "private", qq)
    else:
        made = await subscriptions.add_subscription("forge", player, targets=[("private", qq)], admin=True)
        warning = not (made.get("baseline") or {"ok": True}).get("ok")
    await audit.write("subscription.create", f"锻造监控 {player}", username=f"QQ:{event.get_user_id()}", actor="qq")
    return {**base, "state": "added", "warning": warning, "reached": await forge.confirm(qq, player)}


@forge_monitor_cmd.handle()
async def handle_forge_monitor(event: MessageEvent, arg: Message) -> None:
    """/forgemonitor 列表　/forgemonitor 玩家名 开启　玩家名 off 取消　test 玩家名 推送测试"""
    if not permissions.is_superuser(str(event.get_user_id())):
        await forge_monitor_cmd.finish(await out.render("common.super_only"))
    try:
        ctx = {**_MONITOR_CTX, **await _forge_monitor(event, arg.extract_plain_text().split())}
        await forge_monitor_cmd.finish((await out.render("forgemonitor.result", **ctx)).strip())
    except Finished:
        raise
    except ValueError as e:
        await forge_monitor_cmd.finish(await out.render("common.error_op", message=str(e)))
    except Exception as e:  # noqa: BLE001
        await fail(forge_monitor_cmd, e)


contest_cmd = player_command("contest", {"jacob", "竞赛成绩"}, "contest.usage", _member("contest.result", extras.contest_ctx))
rift_cmd = player_command("rift", {"裂隙"}, "rift.usage", _member("rift.result", extras.rift_ctx))
safari_cmd = player_command("safari", {"critter", "critters"}, "safari.usage", _member("safari.result", extras.safari_ctx))
# 使用者决定：这条不登记到指令列表，/help 和网站都不显示
bank_cmd = player_command("coopbankhistory", set(), "coopbank.usage", _bank)

firesale_cmd = on_command("firesale", aliases={"fs", "firesales", "限时商店"})
bingo_cmd = on_command("bingo", aliases={"宾果"})


@firesale_cmd.handle()
async def handle_firesale(event: MessageEvent, arg: Message) -> None:
    try:
        await reply(firesale_cmd, "firesale.result", await boards.firesale_context(), as_text=split_args(arg.extract_plain_text())[2])
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        await fail(firesale_cmd, e)


@bingo_cmd.handle()
async def handle_bingo(event: MessageEvent, arg: Message) -> None:
    text = arg.extract_plain_text()
    try:
        q = await parse(event, text)  # 没有绑定、也没有写玩家名时，只显示本期的目标
        data = await boards.bingo_context(q.uuid if q else "")
        await reply(bingo_cmd, "bingo.result", {**data, "player": q.player if q else ""}, as_text=split_args(text)[2], uuid=q.uuid if q else None)
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        await fail(bingo_cmd, e)

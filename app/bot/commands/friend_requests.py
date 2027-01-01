"""超级管理员在私聊里处理好友和加群申请：/acceptfriend、/acceptgroup、/addfriend、/joingroup。"""

from __future__ import annotations


from app.bot.core import Bot, Message, MessageEvent, on_command
from app.services import audit, bot_requests, command_registry, permissions
from app.services import output_system as out

accept_friend = on_command("acceptfriend", aliases={"同意好友"})
accept_group = on_command("acceptgroup", aliases={"同意加群"})
add_friend = on_command("addfriend", aliases={"加好友"})
join_group = on_command("joingroup", aliases={"加群"})

_NO = {"no", "拒绝", "取消"}
_ALL = {"all", "全部"}


async def _refused(event: MessageEvent) -> str:
    if not permissions.is_superuser(str(event.get_user_id())):
        return await out.render("common.super_only")
    return await out.render("requests.private") if event.group_id is not None else ""


async def _accept(event: MessageEvent, command: str, kinds: tuple[str, ...], words: list[str]) -> str:
    if refused := await _refused(event):
        return refused
    cmd, by = await command_registry.command_names(command), f"QQ:{event.get_user_id()}"
    approve = not (len(words) > 1 and words[1].lower() in _NO)
    every = bool(words) and words[0].lower() in _ALL
    if words and (len(words) > 2 or (len(words) == 2 and approve) or not (every or (words[0].isdigit() and len(words[0]) <= 12))):
        return await out.render("requests.usage", cmd=cmd[command], group="invite" in kinds)
    found = await bot_requests.find(kinds, "" if every or not words else words[0], waiting=not words or (not approve and not every))
    # 同一个群号可能有好几个人申请，要用编号指定
    if not words or not found or (len(found) > 1 and not every):
        return await out.render("requests.list", items=found, asked=words[0] if words and not every else "", cmd=cmd[command], group="invite" in kinds)
    results = []
    for item in found:
        try:
            await bot_requests.decide(item["id"], approve, by)
            results.append({**item, "error": ""})
            await audit.write("request.approve" if approve else "request.reject", bot_requests.title(item), username=by, actor="qq")
        except ValueError as e:
            results.append({**item, "error": str(e)})
    return await out.render("requests.done", items=results, approve=approve)


async def _add(bot: Bot, event: MessageEvent, command: str, kind: str, words: list[str]) -> str:
    if refused := await _refused(event):
        return refused
    cmd, by = await command_registry.command_names(command), f"QQ:{event.get_user_id()}"
    if len(words) != 1:
        return await out.render("requests.add_usage", cmd=cmd[command], group=kind == "invite")
    try:
        result = await bot_requests.add(kind, words[0], by)
    except ValueError as e:
        return await out.render("common.error_op", message=str(e))
    await audit.write("request.add", f"{'群' if kind == 'invite' else 'QQ'} {words[0]}", username=by, actor="qq")
    return await out.render("requests.added", state=result["state"], target=words[0], bot_qq=bot.self_id if bot.platform == "qq" else "", group=kind == "invite")


@accept_friend.handle()
async def _(event: MessageEvent, arg: Message) -> None:
    await accept_friend.finish(await _accept(event, "acceptfriend", ("friend",), arg.extract_plain_text().split()))


@accept_group.handle()
async def _(event: MessageEvent, arg: Message) -> None:
    await accept_group.finish(await _accept(event, "acceptgroup", ("invite", "join"), arg.extract_plain_text().split()))


@add_friend.handle()
async def _(bot: Bot, event: MessageEvent, arg: Message) -> None:
    await add_friend.finish(await _add(bot, event, "addfriend", "friend", arg.extract_plain_text().split()))


@join_group.handle()
async def _(bot: Bot, event: MessageEvent, arg: Message) -> None:
    await join_group.finish(await _add(bot, event, "joingroup", "invite", arg.extract_plain_text().split()))

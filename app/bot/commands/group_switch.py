"""群开关。

/enable、/disable：机器人管理员用，决定机器人在不在这个群工作，和后台「群聊」的名单是同一个设置。
/mute、/mute all、/unmute：群主、群管理员和机器人管理员用，只是静音机器人，群仍然是启用的：
  /mute 停止主动推送，指令照常；/mute all 不发送任何消息。
群停用或完全静音后，哪些指令还听得到见 handlers/access.py。
"""

from __future__ import annotations


from app.bot.core import Message, MessageEvent, on_command
from app.bot.query import OFF_WORDS
from app.services import audit, command_registry, permissions
from app.services import output_system as out

enable_cmd = on_command("enable", aliases={"启用", "开启机器人"})
disable_cmd = on_command("disable", aliases={"停用", "关闭机器人"})
mute_cmd = on_command("mute", aliases={"静音"})
unmute_cmd = on_command("unmute", aliases={"取消静音", "解除静音"})

_ALL = {"all", "全部", "所有"}
_AUDIT = {"off": "取消静音", "push": "静音：停止推送", "all": "静音：不发任何消息"}


async def _switch(event: MessageEvent, on: bool) -> str:
    if event.group_id is None:
        return await out.render("group_switch.private")
    gid, qq = str(event.group_id), str(event.get_user_id())
    if not await permissions.is_admin(qq):
        return await out.render("group_switch.denied", cmd=await command_registry.command_names("mute"))
    changed = await permissions.set_group_enabled(gid, on)
    if changed:
        await audit.write("group.enable" if on else "group.disable", gid, f"在群里{'启用' if on else '停用'}机器人", username=f"QQ:{qq}", actor="qq")
    names = await command_registry.command_names("enable", "unmute", "help")
    return await out.render("group_switch.on" if on else "group_switch.off", changed=changed, level=permissions.mute_level(await permissions.get_group(gid)), cmd=names)


async def _mute(event: MessageEvent, level: str) -> str:
    if event.group_id is None:
        return await out.render("group_switch.private")
    if not await permissions.can_manage_chat(event):
        return await out.render("mute.denied")
    gid = str(event.group_id)
    changed = await permissions.set_group_mute(gid, level)
    if changed:
        await audit.write("group.mute", gid, _AUDIT[level], username=f"QQ:{event.get_user_id()}", actor="qq")
    return await out.render("mute.result", level=level, changed=changed, cmd=await command_registry.command_names("mute", "unmute"))


@enable_cmd.handle()
async def _enable(event: MessageEvent) -> None:
    await enable_cmd.finish(await _switch(event, True))


@disable_cmd.handle()
async def _disable(event: MessageEvent) -> None:
    await disable_cmd.finish(await _switch(event, False))


@mute_cmd.handle()
async def _mute_on(event: MessageEvent, arg: Message) -> None:
    word = arg.extract_plain_text().strip().lower()
    if word and word not in _ALL | OFF_WORDS:
        await mute_cmd.finish(await out.render("mute.usage", cmd=await command_registry.command_names("mute", "unmute")))
    await mute_cmd.finish(await _mute(event, "all" if word in _ALL else "off" if word in OFF_WORDS else "push"))


@unmute_cmd.handle()
async def _mute_off(event: MessageEvent) -> None:
    await unmute_cmd.finish(await _mute(event, "off"))

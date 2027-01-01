"""绑定自己的游戏 ID：绑定后查自己不用再写名字。

/bind 玩家名    绑定，换一个玩家时替换原来的
/bind           查看现在绑定的是谁
/unbind         解除绑定

管理员替别人绑定用 /qqadmin bind；以前的 /bind list、add、del 仍然可以用。
"""

from __future__ import annotations

import re


from app.bot.core import Message, MessageEvent, on_command
from app.bot.commands.admin_ops import do_binding
from app.services import output_system as out
from app.services import permissions, player_bindings
from app.services.minecraft.player import clean_name
from app.services.web_guard import RateLimiter

bind_cmd = on_command("bind", aliases={"绑定"})
unbind_cmd = on_command("unbind", aliases={"解绑"})

_attempts = RateLimiter(10, 600)  # 每个 QQ 10 分钟最多 10 次，避免频繁请求 Mojang
_NAME = re.compile(r"[A-Za-z0-9_]{1,16}|[0-9a-fA-F-]{32,36}")
_ADMIN_WORDS = {"list", "ls", "列表", "add", "添加", "del", "delete", "删除"}


async def bind_text(qq: str, name: str) -> str:
    name = clean_name(name)
    mine = await player_bindings.list_bindings(qq)
    if not name:
        current = await player_bindings.default_for(qq)
        if current is None:
            return await out.render("bind.usage")
        others = [b["minecraft_name"] for b in mine if b["id"] != current["id"]]
        return await out.render("bind.show", name=current["minecraft_name"], others=others)
    if not _NAME.fullmatch(name):
        return await out.render("bind.failed", error="玩家名只能包含英文、数字和下划线")
    if not _attempts.allow(qq):
        return await out.render("bind.failed", error="操作太频繁，请 10 分钟后再试")
    try:
        row = await player_bindings.add(qq, name)
    except ValueError as e:
        return await out.render("bind.failed", error=str(e).removeprefix("无法获取 Minecraft 玩家信息："))
    return await out.render("bind.ok", name=row["minecraft_name"], replaced=[b["minecraft_name"] for b in mine if b["minecraft_uuid"] != row["minecraft_uuid"]])


async def unbind_text(qq: str, name: str) -> str:
    name = clean_name(name)
    gone = await player_bindings.unbind(qq, name)
    if gone is None:
        return await out.render("bind.none", name=name)
    return await out.render("bind.removed", name=gone["minecraft_name"], next=gone["next"])


@bind_cmd.handle()
async def handle_bind(event: MessageEvent, arg: Message):
    if not await permissions.access_allowed(event):
        return
    qq, words = str(event.get_user_id()), arg.extract_plain_text().split()
    if words and words[0].lower() in _ADMIN_WORDS and await permissions.is_admin(qq):
        await bind_cmd.finish((await do_binding(words))[:3900])
    await bind_cmd.finish(await bind_text(qq, words[0] if words else ""))


@unbind_cmd.handle()
async def handle_unbind(event: MessageEvent, arg: Message):
    if not await permissions.access_allowed(event):
        return
    await unbind_cmd.finish(await unbind_text(str(event.get_user_id()), arg.extract_plain_text().strip()))

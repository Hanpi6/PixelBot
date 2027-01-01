"""确认机器人能不能收发消息：/ping，或者直接发 ping。"""

from __future__ import annotations


from app.bot.core import Bot, MessageEvent, on_command, on_message
from app.services import command_registry
from app.services import output_system as out

ping = on_command("ping", aliases={"在吗"})


@ping.handle()
async def handle_ping(bot: Bot, event: MessageEvent) -> None:
    await ping.finish(await out.render("ping.ok"))


async def _is_ping(event: MessageEvent) -> bool:
    return event.get_plaintext().strip().lower() == "ping"


ping_echo = on_message(_is_ping)


@ping_echo.handle()
async def handle_bare_ping(event: MessageEvent) -> None:
    if await command_registry.allowed("ping", event):
        await ping_echo.finish(await out.render("ping.bare", scene="私聊" if event.group_id is None else "群聊"))

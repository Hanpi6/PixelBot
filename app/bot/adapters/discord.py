"""Discord：用 discord.py 直接连接，填写 DISCORD_TOKEN 后启用。

三种用法：斜线指令、@机器人加文字、私聊。不需要「Message Content」特权，因为只读得到 @ 它和私聊的内容。
一个频道算一个群：/enable、/mute 和订阅推送都以频道为单位。频道和用户的编号是 17 到 19 位数字，不会和 QQ 号相同。
"""

from __future__ import annotations

import asyncio
import io
import re
from typing import Any

import discord
import structlog
from discord import app_commands

from app.bot import core
from app.core.config.settings import settings
from app.services import command_registry

logger = structlog.get_logger("bot.discord")
_LIMIT = 2000  # 一条消息最多多少个字符
_NAME = re.compile(r"[\w-]{1,32}")
_SLASH_MAX = 100  # Discord 规定最多 100 条斜线指令


def split(text: str) -> list[str]:
    """太长的文字按行分成几条。"""
    parts = [""]
    for line in text.splitlines(keepends=True):
        while len(line) > _LIMIT:
            parts, line = [*parts, line[:_LIMIT]], line[_LIMIT:]
        if len(parts[-1]) + len(line) > _LIMIT:
            parts.append("")
        parts[-1] += line
    return [p for p in (x.strip("\n") for x in parts) if p]


def render(message: core.Message) -> tuple[str, list[discord.File]]:
    text, files = "", []
    for s in message:
        if s.type == "text":
            text += discord.utils.escape_markdown(s.data["text"])
        elif s.type == "at":
            text += f"<@{s.data['user']}>"
        elif s.type in ("image", "file"):
            files.append(discord.File(io.BytesIO(s.data["data"]), s.data.get("name") or f"card{len(files) + 1}.png"))
    return text.strip(), files


def _role(user: Any, channel: Any, permissions: discord.Permissions | None) -> str:
    guild = getattr(channel, "guild", None)
    if guild is not None and guild.owner_id == user.id:
        return "owner"
    return "admin" if permissions is not None and permissions.manage_guild else "member"


class DiscordBot(core.Bot):
    platform = "discord"

    def __init__(self) -> None:
        self.client: discord.Client | None = None

    @property
    def self_id(self) -> str:  # type: ignore[override]
        return str(self.client.user.id) if self.client and self.client.user and self.client.is_ready() else ""

    def owns(self, target_id: str) -> bool:
        return 17 <= len(target_id) <= 19

    async def _deliver(self, target_type: str, target_id: str, message: core.Message, event: core.MessageEvent | None) -> str:
        text, files = render(message)
        parts = split(text) or [""]
        sent: Any = None
        try:
            send = await self._sender(target_type, target_id, event)
            for i, part in enumerate(parts):
                last = i == len(parts) - 1
                sent = await send(part or None, files if last else [])
        except discord.HTTPException as e:  # 没有权限、对方关闭了私信等
            raise core.ActionFailed(str(e), code=e.code) from e
        return str(getattr(sent, "id", ""))

    async def _sender(self, target_type: str, target_id: str, event: core.MessageEvent | None) -> Any:
        if isinstance(event and event.raw, discord.Interaction):
            return lambda text, files: event.raw.followup.send(text or discord.utils.MISSING, files=files, wait=True)
        if event is not None:
            return lambda text, files: event.raw.reply(text, files=files, mention_author=False)
        if self.client is None or not self.client.is_ready():
            raise RuntimeError("Discord 尚未连接")
        number = int(target_id)
        if target_type == "group":
            where: Any = self.client.get_channel(number) or await self.client.fetch_channel(number)
        else:
            where = self.client.get_user(number) or await self.client.fetch_user(number)
        return lambda text, files: where.send(text, files=files)

    # ---------- 收消息 ----------

    def _event(self, user: Any, channel: Any, text: str, permissions: discord.Permissions | None, raw: Any, **more: Any) -> core.MessageEvent:
        return core.MessageEvent(
            user_id=str(user.id),
            group_id=str(channel.id) if getattr(channel, "guild", None) is not None else None,
            message=core.Message(text),
            role=_role(user, channel, permissions),
            nickname=user.global_name or user.name,
            raw=raw,
            **more,
        )

    async def on_message(self, message: discord.Message) -> None:
        me = self.client.user if self.client else None
        if me is None or message.author.bot or (message.guild is not None and me not in message.mentions):
            return
        text = re.sub(rf"<@!?{me.id}>", "", message.content).strip()
        if not text:
            return
        permissions = message.channel.permissions_for(message.author) if message.guild else None
        reply = message.reference.message_id if message.reference else None
        # 已经指明是对机器人说的，不写斜线也当作指令
        await core.handle(self, self._event(
            message.author, message.channel, text if text[0] in "/／" else f"/{text}", permissions, message,
            message_id=str(message.id), reply_id=str(reply or ""), time=int(message.created_at.timestamp())))  # fmt: skip

    async def _slash(self, interaction: discord.Interaction, name: str, args: str) -> None:
        await interaction.response.defer(thinking=True)  # 3 秒内要先回应，查询通常更久
        event = self._event(interaction.user, interaction.channel, f"/{name} {args}".strip(), interaction.permissions, interaction, time=int(interaction.created_at.timestamp()))
        await core.handle(self, event)
        if not self._answered(await interaction.original_response()):
            await interaction.delete_original_response()  # 没有权限等情况不回复，也不要一直显示「正在思考」

    @staticmethod
    def _answered(message: discord.InteractionMessage) -> bool:
        return not message.flags.loading

    async def slash_commands(self) -> list[app_commands.Command[Any, Any, Any]]:
        """公开的指令都做成斜线指令，名称和说明跟着后台「指令管理」。"""
        out = []
        for c in await command_registry.get_commands():
            if c["permission"] != "public" or not c.get("enabled", True) or c["key"] in command_registry.QUIET or c["name"] != c["name"].lower() or not _NAME.fullmatch(c["name"]):
                continue

            def make(name: str) -> Any:
                async def run(interaction: discord.Interaction, args: str = "") -> None:
                    await self._slash(interaction, name, args)

                return run

            func = app_commands.describe(args=(c.get("root_args") or "不用填写")[:100])(make(c["name"]))
            out.append(app_commands.Command(name=c["name"], description=(c["summary"] or c["name"])[:100], callback=func))
        return out[:_SLASH_MAX]

    # ---------- 连接 ----------

    async def _connect(self) -> None:
        intents = discord.Intents(guilds=True, guild_messages=True, dm_messages=True)
        client = self.client = discord.Client(intents=intents, proxy=settings.discord_proxy or None, allowed_mentions=discord.AllowedMentions(everyone=False, roles=False))
        tree = app_commands.CommandTree(client)
        client.event(self.on_message)

        async def setup() -> None:
            for command in await self.slash_commands():
                tree.add_command(command)
            try:
                logger.info("discord_commands_synced", count=len(await tree.sync()))
            except discord.HTTPException as e:  # 斜线指令登记失败时，@ 和私聊仍然能用
                logger.warning("discord_sync_failed", error=repr(e))

        client.setup_hook = setup  # type: ignore[method-assign]
        async with client:
            await client.start(settings.discord_token)

    async def run(self) -> None:
        """断线由 discord.py 自动重连，这里只处理一开始就连不上的情况。"""
        while True:
            try:
                await self._connect()
            except discord.LoginFailure:
                logger.error("discord_login_failed", hint="DISCORD_TOKEN 不正确")
                return
            except Exception as e:  # noqa: BLE001
                logger.warning("discord_connect_failed", error=repr(e))
            await asyncio.sleep(60)

"""phase45：Discord 接入层。没有安装 discord.py 时跳过。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.bot import core

discord = pytest.importorskip("discord")


def test_discord_text_and_files():
    from app.bot.adapters.discord import render, split

    text, files = render(core.Message("zi__min *x*") + core.MessageSegment.at("123") + core.MessageSegment.image(b"p") + core.MessageSegment.file(b"f", "a.png"))
    assert text == r"zi\_\_min \*x\*<@123>" and [f.filename for f in files] == ["card1.png", "a.png"]
    parts = split("\n".join(["x" * 900] * 5) + "\n" + "y" * 4500)
    assert all(0 < len(p) <= 2000 for p in parts) and "".join(parts).replace("\n", "") == "x" * 4500 + "y" * 4500
    assert split("") == []


async def test_discord_slash_commands(temp_db):
    from app.bot.adapters.discord import DiscordBot

    made = await DiscordBot().slash_commands()
    names = {c.name for c in made}
    assert {"sb", "bind", "bazaar", "help"} <= names and not names & {"watch", "coopbankhistory", "qqadmin", "sub"}
    assert len(made) <= 100
    tree = discord.app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
    for command in made:
        tree.add_command(command)
        data = command.to_dict(tree)
        assert data["description"] and data["options"][0]["name"] == "args" and not data["options"][0].get("required")


async def test_discord_messages(monkeypatch):
    from app.bot.adapters.discord import DiscordBot

    heard = []

    async def handle(_bot, event, _matched=None):
        heard.append(event)

    monkeypatch.setattr(core, "handle", handle)
    bot, me = DiscordBot(), SimpleNamespace(id=1)
    bot.client = SimpleNamespace(user=me)
    guild = SimpleNamespace(owner_id=8)
    room = SimpleNamespace(id=333, guild=guild, permissions_for=lambda _u: discord.Permissions(manage_guild=True))

    def message(content, user=5, mentions=(), channel=room, robot=False):
        from datetime import datetime, timezone

        author = SimpleNamespace(id=user, bot=robot, global_name=None, name="tom")
        return SimpleNamespace(id=9, content=content, author=author, mentions=list(mentions), channel=channel, guild=channel.guild, reference=None, created_at=datetime.now(timezone.utc))

    await bot.on_message(message("sb Steve"))  # 没有 @ 它
    await bot.on_message(message("<@1> sb", mentions=[me], robot=True))
    assert not heard
    await bot.on_message(message("<@1> sb Steve", mentions=[me]))
    await bot.on_message(message("<@!1> /sb", mentions=[me], user=8))
    await bot.on_message(message("sb", channel=SimpleNamespace(id=4, guild=None)))
    assert [(e.get_plaintext(), e.group_id, e.role) for e in heard] == [("/sb Steve", "333", "admin"), ("/sb", "333", "owner"), ("/sb", None, "member")]

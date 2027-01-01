"""phase45：自己的消息接口、QQ 接入层、通用接口（AstrBot 等）和 Discord。"""

from __future__ import annotations

import ast
import asyncio
import base64
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from app.bot import core
from app.core.config.settings import settings

ROOT = Path(__file__).resolve().parents[1]


class Recorder(core.Bot):
    platform = "test"

    def __init__(self, own=lambda _id: True):
        self.sent, self.owns = [], own

    async def _deliver(self, target_type, target_id, message, event):
        self.sent.append((target_type, target_id, message, event))
        return "1"


# ---------- 核心 ----------


def test_only_the_qq_adapter_uses_nonebot():
    """指令不能依赖某个框架，否则换平台时要全部重写。"""
    users = set()
    for path in (ROOT / "app").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            if any(n.split(".")[0] in ("nonebot", "discord") for n in names):
                users.add(path.name)
    assert users == {"qq.py", "discord.py"}


@pytest.fixture
def commands(monkeypatch):
    monkeypatch.setattr(core, "commands", {})
    return core.on_command


def _match(text, *more, user="5"):
    found = core._command(core.MessageEvent(user, core.Message(text) + core.Message(more)))
    return found and (found[0], found[1].extract_plain_text())


def test_command_matching(commands, monkeypatch):
    monkeypatch.setattr(settings, "superusers", "9")
    sb, sbx, sh, boss = commands("sb"), commands("sbextras", aliases={"其他"}), commands("sh"), commands("ahrefresh", superuser=True)
    assert _match("/sb Steve") == (sb, "Steve") == _match("  /sb   Steve") and _match("/sbSteve") is None
    assert _match("/sb") == (sb, "") and _match("/sbextras x") == (sbx, "x") and _match("/其他 x") == (sbx, "x")
    assert _match("/sh") == (sh, "") and _match("/sh a") == (sh, "a") and _match("/shop") is None
    assert _match("sb") is None and _match("/unknown") is None and _match("") is None
    assert _match("/ahrefresh") is None and _match("/ahrefresh 3", user="9") == (boss, "3")
    at = core.MessageSegment.at(7)
    assert core._command(core.MessageEvent("5", core.Message("/sb ") + at))[1] == core.Message(at)
    with pytest.raises(ValueError, match="重复"):
        commands("x", aliases={"sb"})


def test_text_is_never_parsed_as_a_mention():
    assert core.Message("[CQ:at,qq=1]") == core.Message([core.MessageSegment.text("[CQ:at,qq=1]")])
    assert [s.type for s in core.parse_push("a[CQ:at,qq=1]b[CQ:image,file=x]")] == ["text", "at", "text"]


async def test_push_goes_to_the_platform_that_owns_the_number(monkeypatch):
    qq, other = Recorder(lambda i: len(i) < 12), Recorder(lambda i: len(i) > 12)
    monkeypatch.setattr(core, "bots", [qq, other])
    assert await core.push("group", "777", "a") and await core.push("private", "1" * 18, "b")
    assert [s[:2] for s in qq.sent] == [("group", "777")] and [s[:2] for s in other.sent] == [("private", "1" * 18)]
    monkeypatch.setattr(core, "bots", [qq])
    with pytest.raises(RuntimeError, match="没有启用"):
        await core.push("private", "1" * 18, "b")


# ---------- QQ ----------


async def test_qq_replies_quote_the_command(monkeypatch):
    from nonebot.adapters.onebot.v11 import ActionFailed, Message, PrivateMessageEvent

    from app.bot.adapters.qq import incoming, qq

    calls = []

    class Native:
        async def call_api(self, api, **params):
            calls.append((api, params))
            if len(calls) > 2:
                raise ActionFailed(status="failed", retcode=1200, wording="被拒绝")
            return {"message_id": 42}

    native = PrivateMessageEvent(
        time=1, self_id=1, post_type="message", sub_type="group", message_type="private", message_id=77, user_id=5, group_id=9, message=Message("/sb"), original_message=Message("/sb"),
        raw_message="/sb", font=0, sender={"user_id": 5, "nickname": "n"},
    )  # fmt: skip
    event = incoming(Native(), native)
    assert event.group_id is None and event.get_plaintext() == "/sb"
    assert await qq.send(event, core.MessageSegment.image(b"png") + "结果") == {"message_id": "42"}
    api, params = calls[0]
    message = params.pop("message")
    assert api == "send_msg" and params == {"message_type": "private", "user_id": 5, "group_id": 9}  # 临时会话要带群号
    assert [s.type for s in message] == ["reply", "image", "text"] and message[0].data["id"] == "77" and message[1].data["file"].startswith("base64://")

    monkeypatch.setattr("nonebot.get_bots", lambda: {"1": event.raw[0]})
    await qq.push("group", "9", core.parse_push("好了\n[CQ:at,qq=5]"))
    assert calls[1][0] == "send_group_msg" and calls[1][1]["group_id"] == 9 and [s.type for s in calls[1][1]["message"]] == ["text", "at"]
    with pytest.raises(core.ActionFailed) as error:
        await qq.push("private", "5", "x")
    assert error.value.info["wording"] == "被拒绝"  # 好友申请要显示原因


# ---------- 通用接口 ----------


def test_bridge_ids_are_stable_and_cannot_be_forged():
    from app.bot.adapters.bridge import make_id

    assert make_id("aiocqhttp", "user", "10001") == "10001"
    a, b, c = make_id("telegram", "user", "10001"), make_id("telegram", "group", "10001"), make_id("discord", "user", "10001")
    assert len({a, b, c}) == 3 and all(re.fullmatch(r"9\d{19}", x) for x in (a, b, c)) and a == make_id("telegram", "user", "10001")
    assert make_id("aiocqhttp", "user", "abc").startswith("9") and len(make_id("aiocqhttp", "user", "1" * 18)) == 20


@pytest.fixture
async def bridge(temp_db, monkeypatch):
    import socket

    from app.bot.adapters.bridge import BridgeBot

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(settings, "bridge_token", "secret")
    monkeypatch.setattr(settings, "bridge_port", port)
    core.load_commands()
    bot = BridgeBot()
    task = asyncio.create_task(bot.run())
    await asyncio.sleep(0.1)
    yield bot, f"ws://127.0.0.1:{port}"
    task.cancel()


async def test_bridge_round_trip(bridge):
    bot, url = bridge
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        with pytest.raises(InvalidStatus):
            await connect(url, additional_headers=headers)
    with pytest.raises(RuntimeError, match="没有框架"):
        await bot.push("group", "9" * 20, "x")

    async with connect(url, additional_headers={"Authorization": "Bearer secret"}) as ws:

        async def get():
            return json.loads(await asyncio.wait_for(ws.recv(), 10))

        async def say(text, number):
            await ws.send(json.dumps({"type": "message", "id": number, "platform": "telegram", "user": {"id": "42", "name": "Tom"}, "group": {"id": "-100"}, "text": text, "message_id": "m1"}))

        await ws.send("not json")  # 坏掉的消息不会中断连接
        await say("大家好", 1)
        assert (await get())["handled"] is False
        await say("/ping", 2)
        ack = await get()
        assert ack["handled"] is True and ack["id"] == 2 and len(ack["group"]) == 20
        reply = await get()
        assert reply["type"] == "send" and reply["to"] == {"type": "group", "id": ack["group"]} and reply["reply_to"] == "m1" and reply["message"][0]["type"] == "text"
        await ws.send(json.dumps({"type": "result", "id": reply["id"], "ok": True, "message_id": "m2"}))

        push = asyncio.create_task(bot.push("group", ack["group"], core.MessageSegment.image(b"png")))
        sent = await get()
        assert base64.b64decode(sent["message"][0]["data"]) == b"png" and sent["reply_to"] == ""
        await ws.send(json.dumps({"type": "result", "id": sent["id"], "ok": False, "error": "不支持"}))
        with pytest.raises(core.ActionFailed, match="不支持"):
            await push
    await asyncio.sleep(0.1)
    assert bot.self_id == "" and not bot._home


async def test_bridge_role_is_member_unless_told(bridge, monkeypatch):
    """没有写身份、写了不认识的身份，都当作普通成员。"""
    _bot, url = bridge
    seen: list[str] = []

    async def handle(_self, event, tell):
        seen.append(event.role)
        await tell(False)

    monkeypatch.setattr(core, "handle", handle)
    async with connect(url, additional_headers={"Authorization": "Bearer secret"}) as ws:
        for role in ({}, {"role": "boss"}, {"role": "admin"}, {"role": "owner"}):
            await ws.send(json.dumps({"type": "message", "id": 1, "platform": "telegram", "user": {"id": "42", "name": "Tom", **role}, "group": {"id": "-100"}, "text": "/ping", "message_id": "m1"}))
            await asyncio.wait_for(ws.recv(), 10)
    assert seen == ["member", "member", "admin", "owner"]


# ---------- AstrBot 插件 ----------


def _fake_astrbot(monkeypatch):
    """只有插件用到的部分，写法照 AstrBot 4.30.5。"""
    from types import ModuleType

    class Component:
        def __init__(self, *args, **data):
            self.args = args
            self.__dict__.update(data)

    names = {n: type(n, (Component,), {}) for n in ("Reply", "At", "File")}

    class Plain(Component):
        def __init__(self, text):
            self.text = text

    class Image(Component):
        fromBase64 = staticmethod(lambda data: Image(data))  # noqa: N815

    class MessageChain:
        def __init__(self, chain):
            self.chain = chain

    class Star:
        def __init__(self, context):
            self.context, self.kv = context, {}

        async def get_kv_data(self, key, default):
            return self.kv.get(key, default)

        async def put_kv_data(self, key, value):
            self.kv[key] = dict(value)

    log = SimpleNamespace(info=lambda *_: None, warning=lambda *_: None, error=lambda *_: None)
    decorator = SimpleNamespace(event_message_type=lambda *_a, **_k: lambda f: f, EventMessageType=SimpleNamespace(ALL=1))
    parts = {
        "astrbot": {}, "astrbot.api": {"AstrBotConfig": dict, "logger": log},
        "astrbot.api.message_components": {**names, "Plain": Plain, "Image": Image},
        "astrbot.api.event": {"AstrMessageEvent": object, "MessageChain": MessageChain, "filter": decorator},
        "astrbot.api.star": {"Context": object, "Star": Star, "StarTools": object},
    }  # fmt: skip
    for name, values in parts.items():
        module = ModuleType(name)
        module.__dict__.update(values)
        monkeypatch.setitem(__import__("sys").modules, name, module)
    monkeypatch.setattr(__import__("sys").modules["astrbot.api"], "message_components", __import__("sys").modules["astrbot.api.message_components"], raising=False)
    return Plain


async def test_astrbot_plugin(bridge, monkeypatch):
    pytest.importorskip("aiohttp")
    import importlib.util

    bot, url = bridge
    plain = _fake_astrbot(monkeypatch)
    spec = importlib.util.spec_from_file_location("pixelbot_plugin", ROOT / "integrations/astrbot_plugin_pixelbot/main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    pushed, replied, stopped = [], [], []

    async def send_message(origin, chain):
        pushed.append((origin, chain.chain))
        return True

    def event(text, number):
        async def send(chain):
            replied.append(chain.chain)

        return SimpleNamespace(
            get_messages=lambda: [plain(text)], get_group_id=lambda: "-100", get_platform_name=lambda: "telegram", get_sender_id=lambda: "42", get_sender_name=lambda: "Tom",
            is_admin=lambda: False, unified_msg_origin="tg:GroupMessage:-100", message_obj=SimpleNamespace(message_id=number, raw_message=None), send=send, stop_event=lambda: stopped.append(number),
        )  # fmt: skip

    plugin = module.PixelBotPlugin(SimpleNamespace(send_message=send_message), {"url": url, "token": "secret"})
    await plugin.initialize()
    try:
        for _ in range(50):
            if plugin.ws:
                break
            await asyncio.sleep(0.05)
        await plugin.on_message(event("大家好", "a"))
        assert not stopped  # 不是指令，留给 AstrBot
        await plugin.on_message(event("/ping", "b"))
        assert stopped == ["b"]
        for _ in range(50):
            if replied:
                break
            await asyncio.sleep(0.05)
        assert type(replied[0][0]).__name__ == "Reply" and replied[0][0].id == "b" and "pong" in replied[0][1].text

        from app.bot.adapters.bridge import make_id

        group, user = make_id("telegram", "group", "-100"), make_id("telegram", "user", "42")
        await bot.push("group", group, core.parse_push(f"好了[CQ:at,qq={user}]"))
        origin, chain = pushed[0]
        assert origin == "tg:GroupMessage:-100" and chain[1].qq == "42"  # @ 要换回对方平台的编号
        with pytest.raises(core.ActionFailed, match="还没有收到过"):
            await bot.push("private", user, "x")
        assert plugin.kv["places"][f"group:{group}"] == origin  # 重启后还能推送
    finally:
        await plugin.terminate()


async def test_slow_name_lookup_corrects_itself(temp_db, monkeypatch):
    """查名字太慢时先用绑定里的旧名字，查到后改回真实 ID，绑定也一起更新。"""
    import app.database as db
    from app.bot import query
    from app.core.cache import AsyncTTLCache
    from app.database.models_business import PlayerBinding
    from app.services import player_bindings
    from app.services.minecraft import player

    release = asyncio.Event()

    async def current(_uuid):
        await release.wait()
        return "Steve"

    monkeypatch.setattr(player, "_uuid_name_cache", AsyncTTLCache(maxsize=8, default_ttl=60.0))
    monkeypatch.setattr(player, "_NAME_WAIT", 0.05)
    monkeypatch.setattr(player, "get_current_name", current)
    async with db.async_session_factory() as session:
        session.add(PlayerBinding(qq_id="5", minecraft_uuid="a" * 32, minecraft_name="steve", is_default=True))
        await session.commit()

    event = core.MessageEvent("5", core.Message("/nw"))
    assert (await query.parse(event, "")).player == "steve"
    release.set()
    await asyncio.gather(*player._lookups)
    assert (await query.parse(event, "")).player == "Steve"
    assert (await player_bindings.default_for("5"))["minecraft_name"] == "Steve"

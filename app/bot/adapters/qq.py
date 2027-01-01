"""QQ：用 NoneBot2 连接 OneBot v11。全项目只有这个文件使用 NoneBot。

不想用 NoneBot 时，另外写一个接入层取代这个文件即可，指令不用改。
"""

from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable
from typing import Any

import nonebot
import structlog
from nonebot.adapters.onebot.v11 import ActionFailed as OneBotFailed
from nonebot.adapters.onebot.v11 import Adapter, FriendRequestEvent, GroupDecreaseNoticeEvent, GroupIncreaseNoticeEvent, GroupMessageEvent, GroupRequestEvent
from nonebot.adapters.onebot.v11 import Bot as OneBot
from nonebot.adapters.onebot.v11 import Message as OneBotMessage
from nonebot.adapters.onebot.v11 import MessageEvent as OneBotEvent
from nonebot.adapters.onebot.v11 import MessageSegment as Segment

from app.bot import core
from app.bot.review import clean_text
from app.core.config.settings import settings
from app.services import bot_requests

logger = structlog.get_logger("bot.qq")
_TEXTS = ("name", "reason", "title", "content", "card")  # 拒绝申请的理由、文件名等不是消息的文字


def _outgoing(message: core.Message) -> OneBotMessage:
    out = OneBotMessage()
    for s in message:
        if s.type == "text":
            out.append(Segment.text(s.data["text"]))
        elif s.type == "image":
            out.append(Segment.image(s.data["data"]))
        elif s.type == "at":
            out.append(Segment.at(s.data["user"]))
        elif s.type == "file":
            out.append(Segment("file", {"file": _base64(s.data["data"]), "name": s.data["name"]}))
    return out


def _base64(data: bytes) -> str:
    return "base64://" + base64.b64encode(data).decode()


def incoming(bot: OneBot | None, event: OneBotEvent) -> core.MessageEvent:
    """NoneBot 已经去掉开头的引用和 @机器人。"""
    return core.MessageEvent(
        user_id=str(event.user_id),
        group_id=str(event.group_id) if isinstance(event, GroupMessageEvent) else None,
        message=core.Message(core.MessageSegment.text(s.data.get("text", "")) if s.type == "text" else core.MessageSegment(s.type, dict(s.data)) for s in event.message),
        message_id=str(event.message_id),
        role=event.sender.role or "member",
        nickname=event.sender.nickname or "",  # QQ 昵称，不用群名片
        reply_id=str(event.reply.message_id) if event.reply else "",
        time=event.time,
        raw=(bot, {k: v for k in ("message_type", "user_id", "group_id") if (v := getattr(event, k, None)) is not None}),  # 临时会话的私聊也有群号
    )


class QQBot(core.Bot):
    platform = "qq"

    @property
    def self_id(self) -> str:  # type: ignore[override]
        return next(iter(nonebot.get_bots()), "")

    def owns(self, target_id: str) -> bool:
        return len(target_id) <= 12

    async def call_api(self, action: str, _bot: OneBot | None = None, **params: Any) -> Any:
        """调用 OneBot 接口。_bot 是收到消息的那个 QQ，不写就用第一个已连接的。"""
        bot = _bot or next(iter(nonebot.get_bots().values()), None)
        if bot is None:
            raise RuntimeError("QQ Bot 尚未连接 NeroNet")
        for key in _TEXTS:
            if isinstance(params.get(key), str):
                params[key] = clean_text(params[key])
        try:
            return await bot.call_api(action, **params)
        except OneBotFailed as e:
            raise core.ActionFailed(repr(e), **e.info) from e

    async def _deliver(self, target_type: str, target_id: str, message: core.Message, event: core.MessageEvent | None) -> str:
        content = _outgoing(message)
        if event is not None and event.message_id:  # 引用原来的消息，群里几个人同时查询时不会弄混
            content.insert(0, Segment.reply(int(event.message_id)))
        if event is not None:
            bot, where = event.raw
            sent = await self.call_api("send_msg", bot, **where, message=content)
        else:
            where = {"group_id": int(target_id)} if target_type == "group" else {"user_id": int(target_id)}
            sent = await self.call_api(f"send_{target_type}_msg", **where, message=content)
        return str((sent or {}).get("message_id") or "")

    async def send_file(self, event: core.MessageEvent, data: bytes, name: str) -> bool:
        """群里先传到群文件，放不下就发临时文件；私聊直接发文件。

        只有 QQ 明确拒绝才换下一种方式：超时的时候可能已经发出去了，再发会重复。
        """
        file = _base64(data)
        ways = [("upload_private_file", {"user_id": int(event.user_id), "file": file, "name": name})]
        if event.group_id is not None:
            group = int(event.group_id)
            ways = [("send_group_msg", {"group_id": group, "message": [Segment("file", {"file": file, "name": clean_text(name)})]})]
            if await self._group_has_room(event, group, len(data)):
                ways.insert(0, ("upload_group_file", {"group_id": group, "file": file, "name": name}))
        for action, params in ways:
            try:
                await self.call_api(action, event.raw[0], **params)
                return True
            except core.ActionFailed as e:
                logger.warning("file_send_failed", api=action, error=repr(e))
        return False

    async def _group_has_room(self, event: core.MessageEvent, group: int, size: int) -> bool:
        """群文件还放不放得下。问不到时当作放得下，直接上传试试。"""
        try:
            info = await self.call_api("get_group_file_system_info", event.raw[0], group_id=group) or {}
        except core.ActionFailed:
            return True
        space, files = (int(info.get(k) or 0) for k in ("total_space", "limit_count"))
        return not (space and int(info.get("used_space") or 0) + size > space) and not (files and int(info.get("file_count") or 0) >= files)


qq = QQBot()


async def _message(bot: OneBot, event: OneBotEvent) -> None:
    await core.handle(qq, incoming(bot, event))


# ---------- 好友申请、加群申请、机器人进群和离群、新成员欢迎词。规则在 app/services/bot_requests.py ----------


async def _friend(event: FriendRequestEvent) -> None:
    await bot_requests.receive("friend", str(event.user_id), flag=event.flag, comment=event.comment or "")


async def _group(event: GroupRequestEvent) -> None:
    kind = "invite" if event.sub_type == "invite" else "join"
    await bot_requests.receive(kind, str(event.user_id), str(event.group_id), event.flag, event.comment or "")


def _operator(event: GroupIncreaseNoticeEvent | GroupDecreaseNoticeEvent) -> str:
    return "" if event.operator_id in (0, event.self_id) else str(event.operator_id)


async def _increase(event: GroupIncreaseNoticeEvent) -> None:
    gid = str(event.group_id)
    if event.user_id == event.self_id:
        await bot_requests.joined(gid, _operator(event))
    elif text := await bot_requests.welcome_text(gid, str(event.user_id)):
        await qq.push("group", gid, core.MessageSegment.at(event.user_id) + f" {text}")


async def _decrease(event: GroupDecreaseNoticeEvent) -> None:
    if event.user_id == event.self_id:
        await bot_requests.left(str(event.group_id), _operator(event))


async def _connected(_bot: OneBot) -> None:
    try:
        await bot_requests.connected()
    except Exception as e:  # noqa: BLE001
        logger.warning("requests_sync_failed", error=repr(e))


def run(startup: Callable[[], Awaitable[None]], shutdown: Callable[[], Awaitable[None]]) -> None:
    """启动 NoneBot 并一直运行到程序结束。startup、shutdown 是和平台无关的部分。"""
    nonebot.init(superusers=settings.superuser_set)
    driver = nonebot.get_driver()
    driver.register_adapter(Adapter)
    driver.on_startup(startup)
    driver.on_shutdown(shutdown)
    driver.on_bot_connect(_connected)
    nonebot.on_message(priority=1, block=True, handlers=[_message])
    nonebot.on_request(priority=1, block=False, handlers=[_friend, _group])
    nonebot.on_notice(priority=1, block=False, handlers=[_increase, _decrease])
    core.bots.insert(0, qq)
    bot_requests.set_api(qq.call_api)
    nonebot.run()

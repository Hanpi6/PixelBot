"""机器人自己的消息接口。指令、权限和推送只用这里的东西，不知道消息来自哪个平台。

平台由 app/bot/adapters/ 里的接入层负责：把收到的消息变成 MessageEvent 交给 handle()，
再实现 Bot._deliver() 把回复发出去。新增平台的步骤见 docs/接入其他平台.md。
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import pkgutil
import re
import time
from collections.abc import Awaitable, Callable, Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

import structlog

from app.bot import timing
from app.bot.review import clean_message
from app.core.config.settings import settings

logger = structlog.get_logger("bot.core")


# ---------- 消息 ----------


@dataclass
class MessageSegment:
    """消息的一段：text 文字、image 图片、at 提到某人、file 文件。图片和文件的内容是 bytes。"""

    type: str
    data: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def text(cls, text: str) -> MessageSegment:
        return cls("text", {"text": text})

    @classmethod
    def image(cls, data: bytes) -> MessageSegment:
        return cls("image", {"data": data})

    @classmethod
    def at(cls, user_id: Any) -> MessageSegment:
        return cls("at", {"user": str(user_id)})

    @classmethod
    def file(cls, data: bytes, name: str) -> MessageSegment:
        return cls("file", {"data": data, "name": name})

    def is_text(self) -> bool:
        return self.type == "text"

    def __add__(self, other: Any) -> Message:
        return Message(self) + other


class Message(list[MessageSegment]):
    """一条消息。文字原样当作文字，不会被解析成 @ 或图片。"""

    def __init__(self, value: str | MessageSegment | Iterable[MessageSegment] = ()) -> None:
        super().__init__([MessageSegment.text(value)] if isinstance(value, str) else [value] if isinstance(value, MessageSegment) else value)

    def __add__(self, other: Any) -> Message:
        return Message([*self, *Message(other)])

    def extract_plain_text(self) -> str:
        return "".join(s.data["text"] for s in self if s.is_text())


_AT = re.compile(r"\[CQ:at,qq=(\d+)\]")


def parse_push(content: str) -> Message:
    """推送在数据库里是文字，其中的 [CQ:at,qq=编号] 是要提到的人。"""
    parts = _AT.split(content)
    return Message([MessageSegment.at(p) if i % 2 else MessageSegment.text(p) for i, p in enumerate(parts) if p])


@dataclass
class MessageEvent:
    """收到的一条消息。编号都是只有数字的字符串，不同平台的编号不会相同（见 docs/接入其他平台.md）。"""

    user_id: str
    message: Message
    group_id: str | None = None  # None 是私聊；Discord 的一个频道算一个群
    message_id: str = ""
    role: str = "member"  # 在群里的身份：member、admin、owner
    nickname: str = ""
    reply_id: str = ""  # 引用了哪一条消息
    time: int = field(default_factory=lambda: int(time.time()))
    raw: Any = None  # 平台原来的对象，只有接入层使用

    def get_user_id(self) -> str:
        return self.user_id

    def get_plaintext(self) -> str:
        return self.message.extract_plain_text()


# ---------- 平台 ----------


class ActionFailed(Exception):
    """平台明确拒绝了这次操作。超时不算，因为消息可能已经发出。info 是平台返回的内容。"""

    def __init__(self, message: str = "", **info: Any) -> None:
        super().__init__(message or info)
        self.info = info


class Bot:
    """一个平台。子类实现 owns() 和 _deliver()，其他的已经处理好。"""

    platform = ""
    self_id = ""  # 机器人自己的编号，没有连接时是空的

    def owns(self, target_id: str) -> bool:
        """这个编号的用户或群是不是属于这个平台。推送时用来决定由谁发送。"""
        raise NotImplementedError

    async def _deliver(self, target_type: str, target_id: str, message: Message, event: MessageEvent | None) -> str:
        """发送，返回消息编号（没有就返回空字符串）。event 不是 None 时是回复，要引用那条消息。"""
        raise NotImplementedError

    async def send(self, event: MessageEvent, message: Any) -> dict[str, str]:
        """回复一条消息。"""
        target = ("private", event.user_id) if event.group_id is None else ("group", event.group_id)
        with timing.step("send"):
            try:
                return {"message_id": await self._deliver(*target, clean_message(Message(message)), event)}
            except Exception as e:
                e.while_sending = True  # type: ignore[attr-defined]  # 见 handle()
                raise

    async def push(self, target_type: str, target_id: str, message: Any) -> None:
        """主动发送。"""
        await self._deliver(target_type, target_id, clean_message(Message(message)), None)

    async def send_file(self, event: MessageEvent, data: bytes, name: str) -> bool:
        """发送文件，平台拒绝时返回 False。"""
        try:
            await self.send(event, MessageSegment.file(data, name))
            return True
        except ActionFailed as e:
            logger.warning("file_send_failed", platform=self.platform, error=repr(e))
            return False


bots: list[Bot] = []  # 已经启用的平台


def reachable(target_id: str) -> bool:
    """这个编号所属的平台现在有没有连接。没有启用的平台算有，让发送直接失败。"""
    bot = next((b for b in bots if b.owns(target_id)), None)
    return bot is None or bool(bot.self_id)


async def push(target_type: str, target_id: str, content: str) -> bool:
    """通知中心用的发送函数：按编号找到平台。"""
    bot = next((b for b in bots if b.owns(target_id)), None)
    if bot is None:
        raise RuntimeError("没有启用这个编号所属的平台")
    await bot.push(target_type, target_id, parse_push(content))
    return True


# ---------- 指令 ----------


class Finished(Exception):
    """指令已经处理完。matcher.finish() 会抛出，except Exception 之前要先放行。"""


class Ignored(Exception):
    """这条消息不用处理。"""


current_bot: ContextVar[Bot] = ContextVar("current_bot")
current_event: ContextVar[MessageEvent] = ContextVar("current_event")


class Matcher:
    """一条指令。处理函数按参数名取得 bot、event、arg，不需要的可以不写。"""

    def __init__(self, *, superuser: bool = False, rule: Callable[[MessageEvent], Awaitable[bool]] | None = None) -> None:
        self.superuser, self.rule = superuser, rule
        self.handlers: list[Callable[..., Awaitable[Any]]] = []

    def handle(self) -> Callable[[Any], Any]:
        def add(func: Any) -> Any:
            self.handlers.append(func)
            return func

        return add

    async def send(self, message: Any) -> dict[str, str]:
        return await current_bot.get().send(current_event.get(), message)

    async def finish(self, message: Any = None) -> None:
        if message is not None:
            await self.send(message)
        raise Finished

    async def run(self, bot: Bot, event: MessageEvent, arg: Message) -> None:
        current_bot.set(bot)
        current_event.set(event)
        values = {"bot": bot, "event": event, "arg": arg}
        try:
            for func in self.handlers:
                await func(**{k: v for k, v in values.items() if k in inspect.signature(func).parameters})
        except Finished:
            pass


commands: dict[str, Matcher] = {}  # 指令名和别名 → 指令
_plain: list[Matcher] = []  # 不用斜线的消息，见 on_message


def on_command(name: str, *, aliases: Iterable[str] = (), superuser: bool = False) -> Matcher:
    """登记一条指令。superuser：其他人使用时没有反应。"""
    matcher = Matcher(superuser=superuser)
    for word in {name, *aliases}:
        if word in commands:
            raise ValueError(f"指令重复：{word}")
        commands[word] = matcher
    return matcher


def on_message(rule: Callable[[MessageEvent], Awaitable[bool]]) -> Matcher:
    """登记一种不是指令的消息。比指令先判断，符合时不再当作指令。"""
    matcher = Matcher(rule=rule)
    _plain.append(matcher)
    return matcher


def _command(event: MessageEvent) -> tuple[Matcher, Message] | None:
    """指令名和后面的内容之间必须有空格，否则 /coopkick 会变成 /coop 查询 kick。"""
    if not event.message or not event.message[0].is_text():
        return None
    found = re.match(r"\s*/(\S+)\s*", text := event.message[0].data["text"])
    if found is None or found[1] not in commands:
        return None
    matcher, tail, rest = commands[found[1]], text[found.end() :], Message(event.message[1:])
    if matcher.superuser and event.user_id not in settings.superuser_set:
        return None
    return matcher, Message(tail) + rest if tail else rest


async def match(bot: Bot, event: MessageEvent) -> tuple[Matcher, Message] | None:
    """检查权限、处理改名和自定义指令，然后找出对应的指令。"""
    from app.bot.handlers.command_router import before_commands

    try:
        await before_commands(bot, event)
    except Ignored:
        return None
    for matcher in _plain:
        if await matcher.rule(event):  # type: ignore[misc]
            return matcher, Message()
    return _command(event)


async def _apologize(bot: Bot, event: MessageEvent) -> None:
    from app.services import output_system as out

    try:
        await bot.send(event, await out.render("common.error_failed", message="查询出错，请稍后再试"))
    except Exception as e:  # noqa: BLE001
        logger.warning("error_reply_failed", error=repr(e))


async def handle(bot: Bot, event: MessageEvent, matched: Callable[[bool], Awaitable[None]] | None = None) -> bool:
    """处理一条消息，返回它是不是指令。matched 在开始执行之前调用，接入层可以先告诉平台结果。"""
    found = await match(bot, event)
    if matched:
        await matched(found is not None)
    if found is None:
        return False
    with timing.record(event):
        try:
            await found[0].run(bot, event, found[1])
        except Exception as e:  # noqa: BLE001
            logger.error("command_failed", error=repr(e), exc_info=True)
            if not hasattr(e, "while_sending"):  # 发送失败时不再回复：可能已经发出去了
                await _apologize(bot, event)
    return True


def load_commands() -> None:
    """载入 app/bot/commands/ 里的全部指令。"""
    import app.bot.commands as package

    for module in pkgutil.iter_modules(package.__path__):
        importlib.import_module(f"{package.__name__}.{module.name}")


_tasks: set[asyncio.Task[Any]] = set()


def spawn(work: Any) -> asyncio.Task[Any]:
    """在后台执行，并保留引用，否则可能在完成前被回收。"""
    task = asyncio.create_task(work)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task

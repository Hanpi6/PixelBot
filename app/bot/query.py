"""查询指令共用的流程：认出要查谁 → 读取数据 → 用卡片或文字回复。

- 不写玩家名时查自己绑定的账号（/bind）
- 显示的永远是玩家的真实 ID，不是用户输入的文字
- 在指令后面加「文字」可以得到文字版；卡片生成或发送失败时也会自动改发文字
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any

import structlog

from app.bot.core import ActionFailed, Finished, Message, MessageEvent, MessageSegment, current_event, on_command
from app.core.cache import TTLCache
from app.bot.timing import step
from app.core.config.settings import settings
from app.core.exceptions import APIError, APINotFoundError
from app.renderer import assets, cards
from app.services import output_system as out
from app.services import player_bindings
from app.services.minecraft import player as mc_player
from app.services.skyblock import sbxp

logger = structlog.get_logger("bot.query")

# SkyBlock 的存档名只会是这些水果。只写一个存档名时，当作查自己的那个存档
PROFILE_NAMES = {
    "apple", "banana", "blueberry", "coconut", "cucumber", "grapes", "kiwi", "lemon", "lime", "mango", "orange", "papaya",
    "peach", "pear", "pineapple", "pomegranate", "raspberry", "strawberry", "tomato", "watermelon", "zucchini",
}  # fmt: skip
_TEXT_WORDS = {"文字", "text"}
OFF_WORDS = {"off", "取消", "关闭"}  # 有开关的指令都在最后加 off 关闭
_IGNORED = {"card", "图片", "卡片"}  # 以前用来要求卡片，现在默认就是卡片


# 发出去的内容，之后用编号查看：「种类:消息编号」或「种类:群和人」→ 内容。种类 ah 是拍卖编号（/inspect），inv、ec、bp 是每一格的说明（/invview 等）
_lists: TTLCache[Any] = TTLCache(maxsize=512, default_ttl=3600.0)


def _where(event: Any) -> str:
    return f"{getattr(event, 'group_id', 0)}:{event.get_user_id()}"


def _remember(what: Any, sent: Any, kind: str = "ah") -> None:
    event = current_event.get(None)
    if event is not None:
        _lists.set(f"{kind}:{_where(event)}", what)
    if isinstance(sent, dict) and sent.get("message_id"):
        _lists.set(f"{kind}:m{sent['message_id']}", what)


def last_list(event: Any) -> list[str] | None:
    """引用了一张列表时用那一张，否则用这个人在这里最近一次查到的。"""
    return last_box(event, "ah")


def last_box(event: Any, kind: str) -> Any | None:
    """引用了消息时只认那一张：引用的已经过期，不能换成另一张。"""
    return _lists.get(f"{kind}:m{event.reply_id}" if event.reply_id else f"{kind}:{_where(event)}")


@dataclass
class Query:
    uuid: str
    player: str  # 真实 ID
    profile: str | None = None
    page: int = 1
    as_text: bool = False
    option: str | None = None  # 指令自己的选项，例如 /exp 的类别


def take_text_flag(text: str) -> tuple[str, bool]:
    """去掉末尾的「文字」，返回 (剩下的内容, 是否要文字版)。"""
    words = text.split()
    if words and words[-1].lower() in _TEXT_WORDS:
        return " ".join(words[:-1]), True
    return text.strip(), False


def split_args(text: str) -> tuple[list[str], int, bool]:
    """返回 (玩家名和存档名, 页码, 是否要文字版)。"""
    names, page, as_text = [], 1, False
    for tok in text.split():
        low = tok.lower()
        if low in _TEXT_WORDS:
            as_text = True
        elif re.fullmatch(r"p\d{1,2}", low):
            page = max(1, int(low[1:]))
        elif low not in _IGNORED:
            names.append(tok)
    return names, page, as_text


async def parse(event: MessageEvent, text: str) -> Query | None:
    """没有写玩家名、也没有绑定时返回 None。"""
    names, page, as_text = split_args(text)
    if not names or (len(names) == 1 and names[0].lower() in PROFILE_NAMES):
        mine = await player_bindings.default_for(str(event.get_user_id()))
        if mine is not None:
            uuid, player = await mc_player.identify(mine["minecraft_uuid"], fallback=mine["minecraft_name"])
            if player != mine["minecraft_name"]:  # 查不到时会得到旧名字，所以不同就是真实 ID
                await player_bindings.rename(mine["minecraft_uuid"], player)
            return Query(uuid, player, names[0] if names else None, page, as_text)
        if not names:
            return None
    uuid, player = await mc_player.identify(names[0])
    return Query(uuid, player, names[1] if len(names) > 1 else None, page, as_text)


async def reply(matcher: Any, key: str, ctx: dict[str, Any], *, as_text: bool = False, uuid: str | None = None) -> None:
    """发送查询结果并结束。key 同时是文字模板和卡片的名字。ctx 里的 auctions 是列表里每一行的拍卖编号，box 是 (种类, 每一格的说明)，link 是来源要求附上的可点击链接。"""
    kind, seen = ctx.get("box") or ("ah", ctx.get("auctions"))
    png = None
    if settings.reply_as_card and not as_text and key in cards.CARDS:
        try:
            card = cards.build(key, ctx, uuid)
            with step("icons"):
                images = await assets.load(card)
            with step("draw"):
                png = await cards.draw_async(card, images)
        except Exception as e:  # noqa: BLE001
            logger.error("card_render_failed", key=key, error=repr(e))
    if png is not None:
        try:
            image = MessageSegment.image(png)
            sent = await matcher.send(image + f"资料来源：{ctx['link']}" if ctx.get("link") else image)
            if seen:
                _remember(seen, sent, kind)
            await matcher.finish()
        except ActionFailed as e:  # 平台明确拒收才改发文字；超时可能已经发出，再发会重复
            logger.warning("card_send_failed", key=key, error=repr(e))
    text = "\n".join(x for x in ((await out.render(key, **ctx)).strip()[:3900], sbxp.version_note(key)) if x)
    if seen:
        _remember(seen, await matcher.send(text), kind)
        await matcher.finish()
    await matcher.finish(text)


def parse_amount(text: str) -> float:
    """「50000000」「50,000,000」「50m」「1.5b」都可以。"""
    low = text.lower().replace(",", "").replace("，", "")
    scale = {"k": 1e3, "m": 1e6, "b": 1e9}.get(low[-1:], 1)
    value = float(low[:-1] if scale > 1 else low) * scale
    if not 0 < value < 1e15:
        raise ValueError(text)
    return value


async def fail(matcher: Any, error: Exception, fallback: str | None = None) -> None:
    """统一的失败回复。fallback 是备用来源查到的内容。"""
    if fallback:
        await matcher.finish(fallback)
    message = getattr(error, "message", None) or str(error)
    if isinstance(error, APINotFoundError):
        await matcher.finish(await out.render("common.error_not_found", message=message))
    if not isinstance(error, APIError):
        logger.error("query_failed", error=repr(error))
        message = "查询出错，请稍后再试"
    await matcher.finish(await out.render("common.error_failed", message=message))


saves = asyncio.Semaphore(4)
Loader = Callable[[Query], Awaitable[tuple[str, dict[str, Any]]]]


def player_command(
    name: str,
    aliases: set[str],
    usage: str,
    load: Loader,
    *,
    fallback: Callable[[str, str | None, str], Awaitable[str | None]] | None = None,
    option: Callable[[str], str | None] | None = None,
    save: bool = True,
) -> Any:
    """登记一条「查某个玩家」的指令。load 返回 (模板 key, 变量)，其余的事情这里都处理好。

    option：认出这条指令自己的选项（例如 /exp 的类别），认不出时返回 None。选项写在哪里都可以。
    save：要读取 SkyBlock 存档。一份存档解析后占十几 MB，所以同时只处理 4 个，其他的排队。
    """
    cmd = on_command(name, aliases=aliases)

    @cmd.handle()
    async def _handle(event: MessageEvent, arg: Message) -> None:
        text, picked = arg.extract_plain_text(), None
        if option is not None:
            words = text.split()
            at = next((i for i, w in enumerate(words) if option(w)), None)
            if at is not None:  # 只拿走第一个，后面的可能是玩家名
                picked = option(words.pop(at))
            text = " ".join(words)
        q: Query | None = None
        try:
            q = await parse(event, text)
            if q is not None:
                q.option = picked
                async with saves if save else nullcontext():
                    key, ctx = await load(q)
        except Finished:
            raise
        except Exception as e:  # noqa: BLE001
            backup = None
            if fallback is not None and not (q is None and isinstance(e, APINotFoundError)):  # 玩家不存在时，备用来源也不会有
                names = [q.player, q.profile] if q else [*split_args(text)[0], None, None]
                if names[0]:
                    backup = await fallback(str(names[0]), names[1], getattr(e, "message", None) or str(e))
            await fail(cmd, e, backup)
            return
        if q is None:
            await cmd.finish(await out.render(usage, word=name))
        await reply(cmd, key, ctx, as_text=q.as_text, uuid=q.uuid)

    return cmd

"""全局访问控制：黑名单/白名单模式 + 活跃用户/群记录。由 command_router 在处理每条消息前调用。"""

from __future__ import annotations

import time

import structlog

from app.bot.core import Ignored, MessageEvent
from app.core.config.settings import settings
from app.services import command_registry, custom_commands, permissions
from app.services import output_system as out
from app.services.notifications import notifier

logger = structlog.get_logger("bot.access")
_NOTICE_GAP = 600  # 同一个人每 10 分钟最多提醒一次
_noticed: dict[str, float] = {}


async def _still_heard(event: MessageEvent) -> bool:
    """群停用或完全静音时，仍然要听得到的指令，不然没办法恢复：

    /enable 只听机器人管理员的；/mute、/unmute 听群主和管理员的，但群要先是启用的。
    """
    gid = getattr(event, "group_id", None)
    word = (event.get_plaintext().strip().split() or [""])[0].lower()
    if gid is None or word[:1] not in ("/", "／"):
        return False
    key = next((c["key"] for c in await command_registry.get_commands() if c["key"] in ("enable", "mute", "unmute") and c.get("enabled", True) and word[1:] in {str(n).lower() for n in (c["name"], *c["aliases"])}), None)
    if key == "enable":
        return await permissions.is_admin(str(event.get_user_id()))
    return key is not None and permissions.group_enabled(await permissions.get_group(str(gid))) and await permissions.can_manage_chat(event) and not await permissions.is_banned(str(event.get_user_id()))


async def _report_banned(event: MessageEvent) -> None:
    """黑名单里的人想用指令时，私聊告诉超级管理员；对他本人和群里什么都不发。普通聊天不提醒。"""
    qq, text = str(event.get_user_id()), event.get_plaintext().strip()
    if not settings.blacklist_notify or not text or not await permissions.is_banned(qq):
        return
    word = text.split()[0].lower()
    known = {str(n).lower() for c in await command_registry.get_commands() if c.get("enabled", True) for n in (c["name"], *c["aliases"])}
    if not (word[:1] in ("/", "／") and word[1:] in known) and (await custom_commands.match_incoming(text))[0] is None:
        return
    now = time.monotonic()
    if now - _noticed.get(qq, -_NOTICE_GAP) < _NOTICE_GAP:
        return
    _noticed[qq] = now
    user, group_id = await permissions.get_qq_user(qq) or {}, getattr(event, "group_id", None)
    group = await permissions.get_group(str(group_id)) if group_id is not None else None
    where = "私聊" if group_id is None else f"群 {(group or {}).get('group_name') or ''}（{group_id}）".replace(" （", "（")
    content = await out.render("qqadmin.ban_notice", name=user.get("nickname") or qq, qq=qq, where=where, text=text[:100], note=user.get("note") or "")
    for boss in sorted(settings.superuser_set):
        await notifier.send(f"blacklist:{qq}:{int(time.time())}", "private", boss, content)


async def guard(event: MessageEvent) -> None:
    """不能使用机器人时抛出 Ignored，这条消息就到此为止。"""
    try:
        # 先记录活跃用户/群（即使被拦截也要让管理员能在后台看到并加白名单）
        await permissions.touch_activity(
            str(event.get_user_id()), getattr(event, "group_id", None), event.nickname
        )
        if not await permissions.access_allowed(event) and not await _still_heard(event):
            try:
                await _report_banned(event)
            except Exception as e:  # noqa: BLE001
                logger.warning("blacklist_notice_failed", error=repr(e))  # 提醒失败也不能让他用到机器人
            raise Ignored("access_denied")
    except Ignored:
        raise
    except Exception:  # noqa: BLE001
        # 权限检查异常时放行，避免数据库抖动导致机器人完全不可用（仅记录到内部日志）
        return

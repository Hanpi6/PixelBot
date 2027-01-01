"""帮助指令：/help 列出现在能用的指令，/help 指令名 看这条指令的用法。"""

from __future__ import annotations

import structlog

from app.bot.core import Bot, Message, MessageEvent, on_command
from app.bot.query import reply, take_text_flag
from app.services import command_registry, custom_commands, permissions
from app.services.help_docs import build_help, list_ctx, resolve_category

logger = structlog.get_logger("bot.help")

help_cmd = on_command("help", aliases={"帮助", "菜单", "指令"})


@help_cmd.handle()
async def handle_help(bot: Bot, event: MessageEvent, arg: Message):
    if not await permissions.access_allowed(event):
        return
    qq = str(event.get_user_id())
    is_admin = await permissions.is_admin(qq)
    is_super = permissions.is_superuser(qq)
    word, as_text = take_text_flag(arg.extract_plain_text())
    try:
        cmds = await command_registry.get_commands()
        if is_super:  # 不公开的指令只有超级管理员看得到
            cmds += command_registry.UNLISTED_COMMANDS
        else:
            cmds = [c for c in cmds if c["key"] not in command_registry.QUIET]
        feat_cache: dict[str, bool] = {}
        visible: set[str] = set()
        for c in cmds:
            if not c.get("enabled", True):
                continue
            perm = c.get("permission", "public")
            if perm == "admin" and not is_admin:
                continue
            if perm == "super" and not is_super:
                continue
            if perm == "group" and not (getattr(event, "group_id", None) is not None and await permissions.can_manage_chat(event)):
                continue
            feat = c.get("feature") or ""
            if feat:
                if feat not in feat_cache:
                    feat_cache[feat] = await permissions.feature_allowed(event, feat)
                if not feat_cache[feat]:
                    continue
            visible.add(c["key"])
        custom: list[dict] = []
        try:
            rows = await custom_commands.list_commands()
        except Exception as e:  # noqa: BLE001
            logger.debug("help_custom_commands_failed", error=repr(e))
            rows = []
        for c in rows:
            if not c.get("is_enabled"):
                continue
            if c.get("require_admin") and not is_admin:
                continue
            feat = c.get("feature") or ""
            if feat:
                if feat not in feat_cache:
                    feat_cache[feat] = await permissions.feature_allowed(event, feat)
                if not feat_cache[feat]:
                    continue
            custom.append(c)
    except Exception as e:  # noqa: BLE001
        logger.error("help_build_failed", error=repr(e))
        await help_cmd.finish("⚠️ 指令列表读取失败，请稍后再试。")
        return
    category = resolve_category(word, cmds) if word else ""
    if category is None:
        await help_cmd.finish(build_help(word, custom, commands=cmds, visible_keys=visible)[:3900])
    ctx = list_ctx(custom, category=category, commands=cmds, visible_keys=visible)
    await reply(help_cmd, "help.result", ctx, as_text=as_text)

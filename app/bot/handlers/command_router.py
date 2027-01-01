"""动态指令路由：在 core.handle() 认出指令之前，按注册表改写消息。

- 自定义缩写（alias）先展开为内置指令
- 后台修改过的指令主名 / 别名 / 子指令名改写成静态处理器期望的 canonical 文本
- 已改名或停用的旧名称静默拦截
- 只处理以 / 或 ／ 开头的消息（自定义缩写除外，它与固定回复一样允许省略斜杠）
- 普通聊天到这里就结束，不再逐条比对六十多条指令
"""

from __future__ import annotations

import structlog

from app.bot.core import Bot, Ignored, Message, MessageEvent, MessageSegment
from app.bot.handlers import access
from app.services import audit, command_registry, permissions
from app.services import custom_commands as cc
from app.services import output_system as out

logger = structlog.get_logger("bot.command_router")


def _set_text(event: MessageEvent, text: str) -> None:
    """替换消息文本，保留 @、图片等非文本段。"""
    message = Message(MessageSegment.text(text))
    message.extend(seg for seg in event.message if not seg.is_text())
    event.message = message


async def _expand_alias(bot: Bot, event: MessageEvent, text: str) -> str | None:
    """把自定义缩写展开为内置指令文本；无权限时返回 None。"""
    cmd, args = await cc.match_incoming(text, kind="alias")
    if not cmd:
        return text
    if not await permissions.access_allowed(event):
        return None
    if cmd.get("feature") and not await permissions.feature_allowed(event, cmd["feature"]):
        return None
    if cmd.get("require_admin") and not await permissions.is_admin(event.get_user_id()):
        await bot.send(event, await out.render("custom.alias_admin_only"))
        return None
    expanded = cc.render_alias_target(cmd["target"], args)
    if not expanded:
        return None
    await cc.increment_use(int(cmd["id"]))
    logger.info("custom_alias_expanded", trigger=cmd["trigger"], target=expanded)
    return expanded


# 会改变数据的 QQ 指令；只读的子指令不记录
_AUDITED = {"monitor", "sub", "qqadmin", "bind", "customcmd", "mayor", "unbind"}
_READ_ONLY = {
    "list", "ls", "列表", "help", "status", "状态", "show", "查看", "history", "历史", "log", "logs", "日志",
    "sources", "api", "tasks", "notifications", "通知", "通知记录", "overview",
}  # fmt: skip


async def _audit_command(event: MessageEvent, text: str) -> None:
    """把管理类指令写入操作记录，和网站上的操作一起追溯。"""
    tokens = text.lstrip("/／").split()
    key = command_registry._STATIC_TOP_TOKENS.get(tokens[0].lower()) if len(tokens) > 1 else None
    if key not in _AUDITED:
        return
    action = tokens[1].lower()
    if action in _READ_ONLY or (key == "qqadmin" and action == "notify") or (key == "qqadmin" and tokens[-1].lower() == "show"):
        return
    if key == "mayor" and (action != "notify" or tokens[-1].lower() in _READ_ONLY):
        return
    qq = str(event.get_user_id())
    permission = next((c["permission"] for c in command_registry.DEFAULT_COMMANDS if c["key"] == key), "public")
    denied = permission in ("admin", "super") and not await permissions.is_admin(qq)
    group = getattr(event, "group_id", None)
    where = f"群 {group}" if group is not None else "私聊"
    await audit.write(
        f"qq.{key}", action, f"{where}：{text[:500]}" + ("（没有权限，未执行）" if denied else ""), username=f"QQ:{qq}", actor="qq"
    )


async def route_event(bot: Bot, event: MessageEvent) -> bool:
    """按需要改写消息。返回这条消息有没有可能触发指令，普通聊天是 False。"""
    original = event.get_plaintext().strip()
    if not original:
        return False
    if original.lower() == "ping":  # 不写斜杠也会回复，见 ping.py
        return True
    custom, _ = await cc.match_incoming(original)
    if custom and custom.get("kind") == "reply":
        return True  # 固定回复交给 custom.py
    if not event.message[0].is_text():
        return False
    text = await _expand_alias(bot, event, original) if custom else original
    if text is None:
        return False
    if text[:1] not in ("/", "／"):
        return False
    result = await command_registry.route_text(text)
    kind = result.get("kind")
    if kind == "block":
        logger.debug("command_blocked", reason=result.get("reason"), command=result.get("command"))
        return False
    if "command" not in result:
        return False
    if kind == "rewrite" and result.get("text"):
        text = str(result["text"])
    try:  # 群功能开关在这里统一检查，各条指令不用再写。查不到设置时当作关闭
        if not await command_registry.allowed(str(result["command"]), event):
            return False
    except Exception as e:  # noqa: BLE001
        logger.error("feature_check_failed", error=repr(e))
        return False
    if text != original:
        _set_text(event, text)
    if await permissions.access_allowed(event):
        await _audit_command(event, text)
    return True


async def before_commands(bot: Bot, event: MessageEvent) -> None:
    await access.guard(event)
    try:
        wanted = await route_event(bot, event)
    except Exception as e:  # noqa: BLE001
        # 路由异常时放行原消息，不影响其他指令
        logger.warning("command_route_failed", error=repr(e))
        return
    if not wanted:
        raise Ignored("not a command")

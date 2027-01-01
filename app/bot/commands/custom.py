"""自定义指令 / 自定义缩写（Bot 运行时）。

- 后台配置的 alias：由 app/bot/handlers/command_router.py 在指令解析前展开为内置指令
- 后台配置的 reply：命中触发词后直接回复模板文本（{args}/{qq}/{group}/{time}/{date}）
- /customcmd 管理指令（管理员）：list / add alias / add reply / del / enable / disable
- 触发词、功能开关、管理员限制均在命中时校验；Bot 端缓存 10 秒
"""

from __future__ import annotations

from typing import Any

import structlog

from app.bot.core import Bot, Finished, Message, MessageEvent, on_command, on_message
from app.services import custom_commands as cc
from app.services import output_system as out
from app.services import permissions

logger = structlog.get_logger("bot.custom")


async def _reply_rule(event: MessageEvent) -> bool:
    try:
        cmd, _ = await cc.match_incoming(event.get_plaintext(), kind="reply")
    except Finished:
        raise
    except Exception:  # noqa: BLE001
        return False
    return bool(cmd and cmd.get("is_enabled"))


reply_matcher = on_message(_reply_rule)


@reply_matcher.handle()
async def handle_reply(bot: Bot, event: MessageEvent) -> None:
    cmd, args = await cc.match_incoming(event.get_plaintext(), kind="reply")
    if not cmd:
        return
    if not await permissions.access_allowed(event):
        await reply_matcher.finish()
    qq = str(event.get_user_id())
    if cmd.get("feature") and not await permissions.feature_allowed(event, cmd["feature"]):
        await reply_matcher.finish()
    if cmd.get("require_admin") and not await permissions.is_admin(qq):
        await reply_matcher.finish(await out.render("custom.reply_admin_only"))
    group = str(event.group_id) if event.group_id is not None else ""
    text = cc.render_reply(cmd["target"], args=args, qq=qq, group=group)
    await cc.increment_use(int(cmd["id"]))
    await reply_matcher.finish(text[:4000] or await out.render("custom.reply_empty"))


# ============ /customcmd 管理指令 ============


async def _render_cmd(c: dict[str, Any]) -> str:
    flag = " ⏸禁用" if not c.get("is_enabled") else ""
    kind_text = (
        "缩写→" + str(c.get("target") or "")
        if c.get("kind") == "alias"
        else "回复"
    )
    extra = []
    if c.get("feature"):
        extra.append("功能=" + str(c["feature"]))
    if c.get("require_admin"):
        extra.append("仅管理员")
    return await out.render(
        "customcmd.item",
        id=c["id"],
        trigger=c["trigger"],
        flag=flag,
        kind_text=kind_text,
        extra="，".join(extra),
        use_count=c.get("use_count", 0),
        description=c.get("description") or "",
    )


custom_cmd = on_command("customcmd", aliases={"自定义指令"})


@custom_cmd.handle()
async def handle_customcmd(bot: Bot, event: MessageEvent, arg: Message):
    qq = str(event.get_user_id())
    if not await permissions.is_admin(qq):
        await custom_cmd.finish(await out.render("common.admin_only"))
    tokens = arg.extract_plain_text().strip().split()
    if not tokens:
        await custom_cmd.finish(await out.render("customcmd.help"))
    action = tokens[0].lower()
    try:
        if action in ("list", "ls", "列表"):
            items = await cc.list_commands()
            if not items:
                await custom_cmd.finish(await out.render("customcmd.list_empty"))
            lines = [await _render_cmd(c) for c in items]
            await custom_cmd.finish((await out.render("customcmd.list", lines="\n".join(lines)))[:3900])

        async def _find(ref: str) -> dict[str, Any] | None:
            items = await cc.list_commands()
            if ref.isdigit():
                for c in items:
                    if int(c["id"]) == int(ref):
                        return c
            trig = str(ref).strip().lstrip("/／").lower()
            return next((c for c in items if c["trigger"] == trig), None)

        if action == "add":
            if len(tokens) < 4:
                await custom_cmd.finish(await out.render("customcmd.usage_add"))
            kind = tokens[1].lower()
            trigger = tokens[2]
            rest_raw = arg.extract_plain_text().strip()
            parts = rest_raw.split(None, 3)
            target_text = parts[3] if len(parts) > 3 else ""
            if not target_text:
                await custom_cmd.finish(await out.render("customcmd.empty_target"))
            res = await cc.upsert_command(
                {
                    "trigger": trigger,
                    "kind": kind,
                    "target": target_text,
                    "description": f"由 QQ {qq} 添加",
                    "is_enabled": True,
                },
                username=qq,
            )
            await custom_cmd.finish(
                await out.render("customcmd.saved", item=await _render_cmd(res))
            )

        if action in ("del", "delete", "删除"):
            if len(tokens) < 2:
                await custom_cmd.finish(await out.render("customcmd.usage_del"))
            row = await _find(tokens[1])
            if row is None:
                await custom_cmd.finish(
                    await out.render("customcmd.not_found", ref=tokens[1])
                )
            await cc.delete_command(int(row["id"]))
            await custom_cmd.finish(
                await out.render("customcmd.deleted", trigger=row["trigger"])
            )

        if action in ("enable", "disable", "启用", "禁用"):
            if len(tokens) < 2:
                await custom_cmd.finish(await out.render("customcmd.usage_state"))
            row = await _find(tokens[1])
            if row is None:
                await custom_cmd.finish(
                    await out.render("customcmd.not_found", ref=tokens[1])
                )
            enabled = action in ("enable", "启用")
            await cc.patch_command(int(row["id"]), {"is_enabled": enabled}, username=qq)
            await custom_cmd.finish(
                await out.render(
                    "customcmd.state_changed",
                    trigger=row["trigger"],
                    state="启用" if enabled else "禁用",
                )
            )
            return

        await custom_cmd.finish(await out.render("customcmd.unknown"))
    except ValueError as e:
        await custom_cmd.finish(await out.render("common.error_param", message=str(e)))
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error("customcmd_error", error=repr(e))
        await custom_cmd.finish(await out.render("common.error_op", message=str(e)))

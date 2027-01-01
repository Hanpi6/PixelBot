"""市长 / 选举 / 特殊市长指令。

/mayor                                当前市长 Perks/部长、进行中选举得票、下一位特殊市长与出现时间
/mayor notify on、off、status          新市长当选时是否通知这个群或私聊
/sm                                   接下来几位特殊市长的参选和就任时间
"""

from __future__ import annotations


from app.bot.core import Bot, Finished, Message, MessageEvent, on_command
from app.bot.query import fail, reply, take_text_flag
from app.core.config.settings import settings
from app.services import mayor as mayor_svc
from app.services import output_system as out
from app.services import permissions

mayor_cmd = on_command("mayor", aliases={"市长", "选举"})
sm_cmd = on_command("sm", aliases={"特殊市长", "特殊选举"})

_ON_ACTIONS = {"enable", "on", "开启", "启用", "1", "true", "yes"}
_OFF_ACTIONS = {"disable", "off", "关闭", "禁用", "0", "false", "no"}


def _target_of(event: MessageEvent) -> tuple[str, str, str]:
    if event.group_id is not None:
        return "group", str(event.group_id), "群"
    return "private", str(event.get_user_id()), "私聊"


@mayor_cmd.handle()
async def handle_mayor(bot: Bot, event: MessageEvent, arg: Message):
    text, as_text = take_text_flag(arg.extract_plain_text())
    tokens = text.split()
    try:
        if tokens and tokens[0].lower() in ("notify", "通知", "推送", "提醒"):
            action = tokens[1].lower() if len(tokens) > 1 else "status"
            ttype, tid, label = _target_of(event)
            if action in ("status", "状态", "show", "查看"):
                sub = await mayor_svc.get_subscription(ttype, tid)
                enabled = bool(sub and sub["is_enabled"])
                text = await out.render(
                    "mayor.notify_status",
                    target_label=label,
                    enabled=enabled,
                    global_enabled=bool(settings.mayor_notify_enabled),
                )
                await mayor_cmd.finish(text)
            if action in _ON_ACTIONS or action in _OFF_ACTIONS:
                if not await permissions.can_manage_chat(event):
                    await mayor_cmd.finish(await out.render("mayor.notify_denied"))
                enabled = action in _ON_ACTIONS
                await mayor_svc.set_subscription(
                    ttype,
                    tid,
                    enabled,
                    source="command",
                    note=f"由 QQ {event.get_user_id()} 设置",
                )
                await mayor_cmd.finish(
                    await out.render(
                        "mayor.notify_on" if enabled else "mayor.notify_off",
                        target_label=label,
                    )
                )
            await mayor_cmd.finish(await out.render("mayor.notify_usage"))

        if tokens:
            await mayor_cmd.finish(await out.render("mayor.usage"))
        await reply(mayor_cmd, "mayor.result", await mayor_svc.mayor_context(), as_text=as_text)
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        await fail(mayor_cmd, e)


@sm_cmd.handle()
async def handle_sm(bot: Bot, event: MessageEvent, arg: Message):
    await reply(sm_cmd, "sm.result", mayor_svc.special_context(), as_text=take_text_flag(arg.extract_plain_text())[1])

"""把当前 QQ 绑定到网站账号。

/weblink <验证码>    验证码在网站「账号绑定」页获取，10 分钟内有效
/weblink off        解除绑定

QQ 号由协议端提供、无法伪造，所以“用这个 QQ 发出验证码”就能证明 QQ 属于本人。
"""

from __future__ import annotations

import structlog

from app.bot.core import Message, MessageEvent, on_command
from app.bot.query import OFF_WORDS
from app.services import audit, web_users
from app.services import output_system as out
from app.services.web_guard import RateLimiter

logger = structlog.get_logger("bot.weblink")

weblink_cmd = on_command("weblink", aliases={"网页绑定"})

_attempts = RateLimiter(5, 600)  # 每个 QQ 10 分钟最多试 5 次，防止猜验证码


async def handle_text(qq: str, text: str) -> str:
    arg = text.strip()
    if not arg:
        return await out.render("weblink.usage")
    if arg.lower() in ("解除", "unlink", *OFF_WORDS):
        res = await web_users.unlink_qq(qq=qq)
        if res is None:
            return await out.render("weblink.none")
        user, _ = res
        await audit.write("user.qq_unlink", f"QQ {qq}", "在 QQ 中解除", username=user.username, actor="user", account_id=user.id)
        return await out.render("weblink.unlinked", username=user.username)
    if not _attempts.allow(qq):
        return await out.render("weblink.too_many")
    try:
        user = await web_users.redeem_link_code(qq, arg)
    except ValueError as e:
        return await out.render("weblink.failed", error=str(e))
    logger.info("weblink_done", qq=qq, user_id=user.id)
    return await out.render("weblink.ok", username=user.username, qq=qq)


@weblink_cmd.handle()
async def handle_weblink(event: MessageEvent, arg: Message):
    await weblink_cmd.finish(await handle_text(str(event.get_user_id()), arg.extract_plain_text()))

"""发送前的最后一步：机器人发出的每一条文字都经过敏感内容审查，规则见 app/core/safety.py。

core.Bot 发送任何消息前都会经过这里，所以指令回复、推送和自定义指令不用各自处理，新的平台也不用。
图片在画之前已经审查过，这里不看图片。
"""

from __future__ import annotations

from typing import Any

import structlog

from app.core import safety

logger = structlog.get_logger("bot.safety")
_TEXTS = ("text", "name")  # 文字内容和文件名
BLOCKED = "内容审查出错，未显示"


def clean_text(value: str) -> str:
    try:
        return safety.clean(value)
    except Exception as e:  # noqa: BLE001 - 审查不了的内容不能照原样发出去
        logger.error("review_failed", error=repr(e))
        return BLOCKED


def clean_message(message: Any) -> Any:
    """返回审查过的新消息，不改动原来的。"""
    return type(message)(type(s)(s.type, {k: clean_text(v) if k in _TEXTS and isinstance(v, str) else v for k, v in s.data.items()}) for s in message)

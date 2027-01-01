"""当前请求的来源信息（IP、设备、账号），由 Web 中间件写入，写操作记录时读取。"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any


@dataclass
class RequestInfo:
    ip: str = ""
    user_agent: str = ""
    device: str = ""
    nonce: str = ""
    actor: str = "guest"
    account_id: int | None = None
    username: str = ""
    session_id: int | None = None
    audited: bool = False  # 本次请求是否已写过操作记录
    account: Any = field(default=None, repr=False)


_current: ContextVar[RequestInfo | None] = ContextVar("request_info", default=None)


def current() -> RequestInfo | None:
    return _current.get()


def bind(info: RequestInfo):
    return _current.set(info)


def unbind(token) -> None:
    _current.reset(token)

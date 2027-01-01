"""记录每个指令花了多久，分成取资料、图标、画图、发送。

结果随机器人状态写进数据库，后台「运行状态」可以看；超过 SLOW 秒的另外写进日志。只记指令名，不记后面的内容。
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

import structlog

from app.core import http_client
from app.core.timeutil import utcnow

logger = structlog.get_logger("bot.timing")

SLOW = 3.0
recent: deque[dict[str, Any]] = deque(maxlen=50)  # 重启后重新记录


@dataclass
class _Timer:
    started: float = field(default_factory=time.perf_counter)
    delay: int = 0  # 对方发出消息到机器人开始处理，平台只给到秒
    steps: dict[str, float] = field(default_factory=dict)
    site: tuple[str, float] = ("", 0.0)  # 最慢的一次外部请求


_current: ContextVar[_Timer | None] = ContextVar("timer", default=None)


@contextmanager
def step(name: str) -> Iterator[None]:
    """with step("draw"): 这一段的时间记在 draw 上。不是在处理指令时什么都不做。"""
    timer, start = _current.get(), time.perf_counter()
    try:
        yield
    finally:
        if timer:
            timer.steps[name] = timer.steps.get(name, 0.0) + time.perf_counter() - start


def _requested(site: str, seconds: float) -> None:
    timer = _current.get()
    if timer and seconds > timer.site[1]:
        timer.site = (site, seconds)


http_client.on_request = _requested


@contextmanager
def record(event: Any) -> Iterator[None]:
    """处理一条指令的全程。"""
    timer = _Timer(delay=max(0, int(time.time()) - event.time))
    token = _current.set(timer)
    try:
        yield
    finally:
        _current.reset(token)
        if "send" in timer.steps:  # 没有回复，不是指令
            _finish(timer, event)


def _finish(timer: _Timer, event: Any) -> None:
    total = time.perf_counter() - timer.started
    row = {
        "at": utcnow().isoformat(timespec="seconds"), "command": (event.get_plaintext().split() or [""])[0][:24], "delay": timer.delay, "total": round(total, 2),
        "data": round(max(0.0, total - sum(timer.steps.values())), 2), **{k: round(timer.steps.get(k, 0.0), 2) for k in ("icons", "draw", "send")},
        "site": timer.site[0], "site_seconds": round(timer.site[1], 2),
    }  # fmt: skip
    recent.appendleft(row)
    if total >= SLOW:
        logger.warning("slow_command", **{k: v for k, v in row.items() if k != "at"})

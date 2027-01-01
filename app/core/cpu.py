"""CPU 密集任务的单线程执行器。

NBT 解析、大 JSON 编解码、zlib 压缩、Networth 估价都是同步计算，直接在事件循环里跑会让
Bot 在此期间无法收发任何消息。统一放到「一个」后台线程：事件循环保持响应，同时重任务
仍然排队执行，不会在 2C2G 服务器上叠加内存峰值。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, TypeVar

T = TypeVar("T")

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cpu")


async def run_cpu(func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """在专用线程执行同步函数。func 内不得再调用 run_cpu（单线程会死锁）。"""
    return await asyncio.get_running_loop().run_in_executor(
        _executor, partial(func, *args, **kwargs)
    )

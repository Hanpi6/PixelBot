"""有界 TTL 缓存。

内存占用受控（maxsize 有界），支持按 key 过期（TTL）。
用于 API 响应、玩家查询结果等热点数据的短期缓存。
"""

from __future__ import annotations

import asyncio
import time
import weakref
from collections import OrderedDict
from typing import Any, Generic, TypeVar

T = TypeVar("T")

# 所有 TTLCache 实例；过期条目由 purge_expired_caches() 定期释放
_instances: weakref.WeakSet[TTLCache[Any]] = weakref.WeakSet()


class TTLCache(Generic[T]):
    """线程不安全的异步场景用简单 TTL 缓存（单事件循环内使用）。"""

    def __init__(self, maxsize: int = 512, default_ttl: float = 60.0) -> None:
        self._maxsize = maxsize
        self._default_ttl = default_ttl
        self._data: OrderedDict[str, tuple[float, T]] = OrderedDict()
        _instances.add(self)

    def get(self, key: str) -> T | None:
        """获取缓存值，过期或不存在返回 None。"""
        item = self._data.get(key)
        if item is None:
            return None
        expires_at, value = item
        if time.monotonic() >= expires_at:
            del self._data[key]
            return None
        # 命中后移到末尾（近似 LRU）
        self._data.move_to_end(key)
        return value

    def set(self, key: str, value: T, ttl: float | None = None) -> None:
        """写入缓存。"""
        if ttl is None:
            ttl = self._default_ttl
        if key in self._data:
            del self._data[key]
        self._data[key] = (time.monotonic() + ttl, value)
        self._evict()

    def delete(self, key: str) -> None:
        self._data.pop(key, None)

    def purge_expired(self) -> int:
        now = time.monotonic()
        expired = [k for k, (expires_at, _) in self._data.items() if now >= expires_at]
        for k in expired:
            del self._data[k]
        return len(expired)

    def clear(self) -> None:
        self._data.clear()

    def _evict(self) -> None:
        """超过 maxsize 时淘汰最旧条目。"""
        while len(self._data) > self._maxsize:
            self._data.popitem(last=False)

    def __len__(self) -> int:
        return len(self._data)

    @property
    def maxsize(self) -> int:
        return self._maxsize


class AsyncTTLCache(Generic[T]):
    """带异步锁的 TTL 缓存，供并发协程安全使用。"""

    def __init__(self, maxsize: int = 512, default_ttl: float = 60.0) -> None:
        self._cache = TTLCache[T](maxsize=maxsize, default_ttl=default_ttl)
        self._lock = asyncio.Lock()

    async def get(self, key: str) -> T | None:
        async with self._lock:
            return self._cache.get(key)

    def peek(self, key: str) -> T | None:
        """不等待锁，直接看有没有。"""
        return self._cache.get(key)

    async def set(self, key: str, value: T, ttl: float | None = None) -> None:
        async with self._lock:
            self._cache.set(key, value, ttl)

    async def delete(self, key: str) -> None:
        async with self._lock:
            self._cache.delete(key)

    async def clear(self) -> None:
        async with self._lock:
            self._cache.clear()

    def clear_nowait(self) -> None:
        """同步清空（供非协程的 invalidate_cache 使用；单事件循环内安全）。"""
        self._cache.clear()

    async def size(self) -> int:
        async with self._lock:
            return len(self._cache)


def purge_expired_caches() -> int:
    """释放所有缓存中已过期的条目。

    TTLCache 只在读到某个 key 时才会发现它过期；Bazaar 全量、AH 页面这类几十 MB 的数据
    若之后没人再查，会一直占着内存，因此需要定期主动清理。
    """
    return sum(cache.purge_expired() for cache in list(_instances))

"""SQLite 持久化压缩缓存。

用于跨重启保存体积较大的外部 API 响应（profiles / bazaar / AH 页等），
值是 zlib 压缩后的原始字节，按 TTL 过期。SQLite 单文件 + WAL，适合 2GB 小内存服务器。
"""

from __future__ import annotations

import asyncio
import json
import zlib
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import structlog
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import app.database as db
from app.core.cpu import run_cpu
from app.core.timeutil import utcnow
from app.database.models_business import KVCache


logger = structlog.get_logger("cache")

_OFFLOAD_BYTES = 64 * 1024  # 超过此大小的压缩/解压放到 CPU 线程
_MAX_BYTES = 8 * 1024 * 1024  # 压缩后超过 8MB 不落缓存，防止异常大响应占满磁盘


async def get_raw(key: str) -> bytes | None:
    """读取未过期的原始字节，未命中/过期返回 None。"""
    async with db.async_session_factory() as session:
        row = await session.get(KVCache, key)
        if row is None:
            return None
        if row.expires_at is not None and row.expires_at <= utcnow():
            await session.delete(row)
            await session.commit()
            return None
        value = row.value
    try:
        if len(value) > _OFFLOAD_BYTES:
            return await run_cpu(zlib.decompress, value)
        return zlib.decompress(value)
    except zlib.error:
        return None


async def set_raw(key: str, raw: bytes, ttl: int | None = None) -> None:
    """写入压缩后的原始字节；ttl 为 None 表示永不过期（仍可覆盖）。"""
    if len(raw) > _OFFLOAD_BYTES:
        compressed = await run_cpu(zlib.compress, raw, 6)
    else:
        compressed = zlib.compress(raw, 6)
    if len(compressed) > _MAX_BYTES:
        return
    now = utcnow()
    expires = now + timedelta(seconds=ttl) if ttl and ttl > 0 else None
    async with db.async_session_factory() as session:
        stmt = sqlite_insert(KVCache).values(
            key=key, value=compressed, expires_at=expires, updated_at=now
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[KVCache.key],
            set_={"value": compressed, "expires_at": expires, "updated_at": now},
        )
        await session.execute(stmt)
        await session.commit()


async def get_json(key: str) -> Any | None:
    raw = await get_raw(key)
    if raw is None:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None


async def set_json(key: str, obj: Any, ttl: int | None = None) -> None:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    await set_raw(key, raw, ttl)


# 单飞锁：同一 key 并发未命中时只下载一次；无人持有时自动回收，不会随玩家数增长
_running: dict[tuple[str, bool], asyncio.Task[Any]] = {}  # 正在读取的内容，同时要用的人等同一次的结果


async def _load(key: str) -> Any | None:
    try:
        raw = await get_raw(key)
        if raw is None:
            return None
        return await run_cpu(json.loads, raw) if len(raw) > _OFFLOAD_BYTES else json.loads(raw)
    except Exception as e:  # noqa: BLE001
        logger.debug("cache_read_failed", key=key, error=repr(e))
        return None


async def get_or_fetch(
    key: str,
    ttl: int,
    fetch: Callable[[], Awaitable[tuple[bytes, Any]]],
    *,
    force: bool = False,
) -> Any:
    """读取 JSON 缓存；未命中则调用 fetch() 下载并写回。

    fetch 返回 (写入缓存的 JSON 字节, 解析后的对象)，失败直接抛异常。缓存读写失败不影响结果。
    同时读取同一个 key 时只读取、解析一次，大家拿到的是同一个对象，不能修改它。
    """
    task = _running.get((key, force))
    if task is None:
        task = _running[key, force] = asyncio.create_task(_read_or_fetch(key, ttl, fetch, force))
        task.add_done_callback(lambda t: (_running.pop((key, force), None), t.cancelled() or t.exception()))
    return await asyncio.shield(task)  # 其中一个人等太久放弃时，不影响其他人


async def _read_or_fetch(key: str, ttl: int, fetch: Callable[[], Awaitable[tuple[bytes, Any]]], force: bool) -> Any:
    if not force and (cached := await _load(key)) is not None:
        return cached
    raw, data = await fetch()
    try:
        await set_raw(key, raw, ttl)
    except Exception as e:  # noqa: BLE001
        logger.warning("cache_write_failed", key=key, error=repr(e))
    return data


def dump_json(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


async def cleanup_expired() -> int:
    """清理过期缓存条目，返回删除数量。"""
    async with db.async_session_factory() as session:
        result = await session.execute(
            delete(KVCache).where(
                KVCache.expires_at.is_not(None), KVCache.expires_at <= utcnow()
            )
        )
        await session.commit()
        return int(result.rowcount or 0)


async def cache_stats() -> dict[str, Any]:
    """缓存条目数、过期数与占用字节（压缩后）。"""
    async with db.async_session_factory() as session:
        rows = (
            await session.execute(
                select(KVCache.key, KVCache.expires_at, func.length(KVCache.value))
            )
        ).all()
        now = utcnow()
        prefixes: dict[str, dict[str, int]] = {}
        total_bytes = 0
        expired = 0
        for key, expires_at, nbytes in rows:
            size = int(nbytes or 0)
            total_bytes += size
            if expires_at is not None and expires_at <= now:
                expired += 1
            prefix = key.split(":", 1)[0] if ":" in key else "(other)"
            slot = prefixes.setdefault(prefix, {"keys": 0, "bytes": 0})
            slot["keys"] += 1
            slot["bytes"] += size
        return {
            "keys": len(rows),
            "expired": expired,
            "bytes": total_bytes,
            "mb": round(total_bytes / 1024 / 1024, 2),
            "prefixes": prefixes,
        }


async def purge_prefix(prefix: str) -> int:
    """按前缀删除缓存（如 skyblock: / skycrypt:），返回删除数。"""
    if not prefix:
        return 0
    async with db.async_session_factory() as session:
        result = await session.execute(delete(KVCache).where(KVCache.key.like(f"{prefix}%")))
        await session.commit()
        return int(result.rowcount or 0)


async def purge_all() -> int:
    async with db.async_session_factory() as session:
        result = await session.execute(delete(KVCache))
        await session.commit()
        return int(result.rowcount or 0)

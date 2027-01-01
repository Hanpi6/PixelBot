"""任务控制（Web → Bot 的 SQLite IPC 队列）与 Bot 运行态快照。

Web 进程不能直接操作 Bot 进程内的 APScheduler，因此：
- Web 写入 task_requests（run/pause/resume/remove/interval/restart_bot）
- Bot 每 5 秒轮询并执行，结果写回请求记录
- Bot 每 10 秒把任务列表/流量/心跳写入 bot_runtime，Web 后台读取展示
- 任务间隔/暂停/移除持久化到 job_overrides，重启后恢复
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import structlog
from sqlalchemy import select, update

import app.database as db
from app.core.timeutil import utcnow
from app.database.models_ops import BotRuntime, JobOverride, TaskRequest

logger = structlog.get_logger("task_control")

ALLOWED_KINDS = {"run", "pause", "resume", "remove", "interval", "restart_bot", "request"}
CORE_JOBS = {"ipc_requests", "bot_heartbeat"}


async def enqueue(
    kind: str, job_id: str = "", payload: dict[str, Any] | None = None, *, requested_by: str = "web"
) -> int:
    kind = str(kind or "").strip().lower()
    if kind not in ALLOWED_KINDS:
        raise ValueError(f"未知任务操作：{kind}")
    if kind != "restart_bot" and not str(job_id or "").strip():
        raise ValueError("必须指定任务 ID")
    async with db.async_session_factory() as session:
        row = TaskRequest(
            kind=kind,
            job_id=str(job_id or "").strip()[:64],
            payload_json=json.dumps(payload or {}, ensure_ascii=False),
            status="pending",
            requested_by=str(requested_by or "web")[:64],
            created_at=utcnow(),
        )
        session.add(row)
        await session.commit()
        return int(row.id)


def _request_dict(r: TaskRequest) -> dict[str, Any]:
    try:
        payload = json.loads(r.payload_json or "{}")
    except ValueError:
        payload = {}
    return {
        "id": r.id,
        "kind": r.kind,
        "job_id": r.job_id,
        "payload": payload,
        "status": r.status,
        "requested_by": r.requested_by,
        "created_at": r.created_at,
        "processed_at": r.processed_at,
        "result": r.result or "",
        "error": r.error or "",
    }


async def list_requests(limit: int = 50) -> list[dict[str, Any]]:
    async with db.async_session_factory() as session:
        rows = (
            await session.execute(select(TaskRequest).order_by(TaskRequest.id.desc()).limit(max(1, min(limit, 200))))
        ).scalars().all()
    return [_request_dict(r) for r in rows]


async def pending_requests(limit: int = 10) -> list[dict[str, Any]]:
    async with db.async_session_factory() as session:
        rows = (
            await session.execute(
                select(TaskRequest)
                .where(TaskRequest.status == "pending")
                .order_by(TaskRequest.id.asc())
                .limit(limit)
            )
        ).scalars().all()
        out = []
        for r in rows:
            r.status = "processing"
            r.processed_at = utcnow()
            out.append(_request_dict(r))
        await session.commit()
    return out


async def fail_interrupted() -> None:
    """机器人启动时：上次执行到一半的操作标为失败。不自动重做，因为可能已经生效。"""
    async with db.async_session_factory() as session:
        await session.execute(
            update(TaskRequest).where(TaskRequest.status == "processing").values(status="error", error="机器人重启，没有执行完。请确认结果，需要时重新操作", processed_at=utcnow())
        )
        await session.commit()


async def wait_request(request_id: int, seconds: float = 12) -> dict[str, Any] | None:
    """等机器人执行完一个请求并返回结果；机器人没有响应时返回 None。"""
    for _ in range(int(seconds * 2)):
        async with db.async_session_factory() as session:
            row = await session.get(TaskRequest, request_id)
            if row is not None and row.status in ("done", "error"):
                return _request_dict(row)
        await asyncio.sleep(0.5)
    return None


async def finish_request(request_id: int, *, result: Any = "", error: str = "") -> None:
    async with db.async_session_factory() as session:
        row = await session.get(TaskRequest, request_id)
        if row is None:
            return
        row.status = "error" if error else "done"
        if isinstance(result, str):
            row.result = result[:4000]
        else:
            row.result = json.dumps(result, ensure_ascii=False, default=str)[:4000]
        row.error = str(error or "")[:2000]
        row.processed_at = utcnow()
        await session.commit()


async def set_runtime(key: str, value: Any) -> None:
    raw = json.dumps(value, ensure_ascii=False, default=str)
    now = utcnow()
    async with db.async_session_factory() as session:
        row = await session.get(BotRuntime, key)
        if row is None:
            session.add(BotRuntime(key=key, value=raw, updated_at=now))
        else:
            row.value = raw
            row.updated_at = now
        await session.commit()


async def get_runtime(key: str | None = None) -> Any:
    async with db.async_session_factory() as session:
        if key is not None:
            row = await session.get(BotRuntime, key)
            if row is None:
                return None
            try:
                return json.loads(row.value or "null")
            except ValueError:
                return None
        rows = (await session.execute(select(BotRuntime))).scalars().all()
        out: dict[str, Any] = {}
        for r in rows:
            try:
                out[r.key] = {"value": json.loads(r.value or "null"), "updated_at": r.updated_at}
            except ValueError:
                out[r.key] = {"value": r.value, "updated_at": r.updated_at}
        return out


def _override_dict(r: JobOverride) -> dict[str, Any]:
    return {
        "job_id": r.job_id,
        "interval_seconds": r.interval_seconds,
        "is_paused": bool(r.is_paused),
        "is_removed": bool(r.is_removed),
        "updated_by": r.updated_by or "",
        "updated_at": r.updated_at,
    }


async def list_overrides() -> list[dict[str, Any]]:
    async with db.async_session_factory() as session:
        rows = (await session.execute(select(JobOverride))).scalars().all()
    return [_override_dict(r) for r in rows]


async def save_override(
    job_id: str,
    *,
    interval_seconds: int | None = None,
    is_paused: bool | None = None,
    is_removed: bool | None = None,
    clear_interval: bool = False,
    updated_by: str = "web",
) -> dict[str, Any]:
    async with db.async_session_factory() as session:
        row = (await session.execute(select(JobOverride).where(JobOverride.job_id == job_id))).scalars().first()
        if row is None:
            row = JobOverride(job_id=job_id, updated_by=updated_by[:64])
            session.add(row)
        if clear_interval:
            row.interval_seconds = None
        elif interval_seconds is not None:
            row.interval_seconds = int(interval_seconds)
        if is_paused is not None:
            row.is_paused = bool(is_paused)
        if is_removed is not None:
            row.is_removed = bool(is_removed)
        row.updated_by = str(updated_by or "web")[:64]
        await session.commit()
        await session.refresh(row)
        out = _override_dict(row)
    logger.info("job_override_saved", **{k: out[k] for k in ("job_id", "interval_seconds", "is_paused", "is_removed")})
    return out

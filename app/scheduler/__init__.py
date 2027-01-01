"""统一任务调度系统（基于 APScheduler AsyncIO）。

所有后台任务（监控检查、订阅抓取、价格刷新等）统一在此注册。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.core.timeutil import utcnow

logger = structlog.get_logger("scheduler")

# 全局调度器单例
scheduler = AsyncIOScheduler(timezone="UTC")

# 已注册任务的元数据：job_id -> 描述
_job_registry: dict[str, str] = {}


def register_interval_job(
    func: Callable[..., Awaitable[None]],
    job_id: str,
    seconds: int,
    *,
    description: str = "",
    jitter: int | None = None,
) -> None:
    """注册一个定时任务（幂等：已存在则更新）。"""
    trigger = IntervalTrigger(seconds=seconds, jitter=jitter)
    scheduler.add_job(
        func,
        trigger=trigger,
        id=job_id,
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    _job_registry[job_id] = description
    logger.info("job_registered", job_id=job_id, seconds=seconds, desc=description)


def remove_job(job_id: str) -> None:
    """移除任务。"""
    if scheduler.get_job(job_id):
        scheduler.remove_job(job_id)
        _job_registry.pop(job_id, None)
        logger.info("job_removed", job_id=job_id)


def list_jobs() -> list[dict]:
    """列出所有任务及状态（时间为 ISO 字符串，供后台/JSON 使用）。"""
    result = []
    for job in scheduler.get_jobs():
        nrt = job.next_run_time
        interval = None
        try:
            interval = int(job.trigger.interval.total_seconds())  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            interval = None
        result.append(
            {
                "id": job.id,
                "description": _job_registry.get(job.id, ""),
                "next_run_time": nrt.isoformat() if hasattr(nrt, "isoformat") else (str(nrt) if nrt else None),
                "interval_seconds": interval,
                "paused": nrt is None,
            }
        )
    return result


def pause_job(job_id: str) -> bool:
    job = scheduler.get_job(job_id)
    if job is None:
        return False
    if job.next_run_time is None:
        return True
    job.pause()
    logger.info("job_paused", job_id=job_id)
    return True


def resume_job(job_id: str) -> bool:
    job = scheduler.get_job(job_id)
    if job is None:
        return False
    if job.next_run_time is not None:
        return True
    job.resume()
    logger.info("job_resumed", job_id=job_id)
    return True


def reschedule_job(job_id: str, seconds: int) -> bool:
    """修改任务运行间隔（保留暂停状态：如原为暂停则改完仍暂停）。"""
    job = scheduler.get_job(job_id)
    if job is None:
        return False
    was_paused = job.next_run_time is None
    scheduler.reschedule_job(job_id, trigger=IntervalTrigger(seconds=max(1, int(seconds))))
    if was_paused:
        scheduler.get_job(job_id).pause()
    logger.info("job_rescheduled", job_id=job_id, seconds=seconds)
    return True


async def start_scheduler() -> None:
    """启动调度器。"""
    if not scheduler.running:
        scheduler.start()
        logger.info("scheduler_started", jobs=len(scheduler.get_jobs()))


async def shutdown_scheduler() -> None:
    """关闭调度器。"""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("scheduler_stopped")


async def run_logged_task(
    job_id: str, factory: Callable[[], Awaitable[Any]]
) -> Any:
    """执行后台任务并把执行结果写入 task_run_logs（失败不抛出，避免任务被移除）。"""
    import app.database as db
    from app.database.models_business import TaskRunLog

    started = utcnow()
    status = "ok"
    summary: Any = ""
    error = ""
    result: Any = None
    try:
        result = await factory()
        summary = result
    except Exception as e:  # noqa: BLE001
        status = "error"
        error = repr(e)
        logger.error("scheduled_task_failed", job_id=job_id, error=error)
    finished = utcnow()
    try:
        async with db.async_session_factory() as session:
            session.add(
                TaskRunLog(
                    job_id=job_id,
                    started_at=started,
                    finished_at=finished,
                    status=status,
                    summary=json.dumps(summary, ensure_ascii=False, default=str)[:2000]
                    if not isinstance(summary, str)
                    else summary[:2000],
                    error=error[:1000],
                )
            )
            await session.commit()
    except Exception as e:  # noqa: BLE001
        logger.debug("task_log_write_failed", job_id=job_id, error=repr(e))
    return result

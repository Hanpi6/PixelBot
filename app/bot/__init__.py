"""机器人入口：启动数据库、定时任务和各个平台。平台的说明见 app/bot/adapters/__init__.py。"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Any

from app.core.logging.setup import setup_logging


def main() -> None:
    setup_logging()
    import structlog

    logger = structlog.get_logger("bot")

    from app.core.config.settings import settings
    from app.core.cache import purge_expired_caches
    from app.core.http_client import http_manager
    from app.core.timeutil import utcnow
    from app.database import init_db
    from app.renderer import assets
    from app.scheduler import (
        list_jobs,
        pause_job,
        register_interval_job,
        remove_job,
        reschedule_job,
        resume_job,
        run_logged_task,
        scheduler,
        shutdown_scheduler,
        start_scheduler,
    )
    from app.services import app_settings as app_settings_svc
    from app.services import bazaar as bazaar_svc
    from app.services import bot_requests
    from app.services import monitoring
    from app.bot import core, timing
    from app.services import skycrypt
    from app.services import subscriptions as subscription_svc
    from app.services import task_control
    from app.services.notifications import notifier

    started_at = utcnow().isoformat()
    job_specs: dict[str, dict[str, Any]] = {}
    background_tasks: set[asyncio.Task[None]] = set()

    async def _job_monitor_tick():
        return await run_logged_task("monitor_tick", monitoring.run_due_checks)

    async def _job_notification_retry():
        # 高频轮询（30s）：直接投递待发/重试通知，避免每次空跑写 task_run_logs
        return await notifier.retry_failed()

    async def _job_bazaar_history():
        if http_manager.budget_exceeded():
            return {"skipped": True, "reason": "budget_exceeded"}
        return await run_logged_task("bazaar_history", bazaar_svc.record_bazaar_snapshot)

    async def _job_ah_ended_poll():
        from app.services import auction as auction_svc

        if http_manager.budget_exceeded():
            return {"skipped": True, "reason": "budget_exceeded"}
        return await run_logged_task("ah_ended_poll", auction_svc.ingest_auctions_ended)

    async def _job_sold_prices():
        from app.services import market_prices
        from app.services.bazaar import get_bazaar_all
        from app.services.skyblock import accessories

        if http_manager.budget_exceeded():
            return {"skipped": True, "reason": "budget_exceeded"}

        async def run():
            products = (await get_bazaar_all()).get("products") or {}
            return await market_prices.refresh_sold_prices(accessories.wanted(products))

        return await run_logged_task("sold_prices", run)

    async def _job_neu():
        from app.services import neu

        if http_manager.budget_exceeded() or not await neu.due():
            return {"skipped": True}
        return await run_logged_task("neu_update", neu.refresh)

    async def _run_neu():  # 后台点「立即执行」：不管到没到时间都检查。可能要几分钟，不能让其他操作等它
        from app.services import neu

        task = asyncio.create_task(run_logged_task("neu_update", lambda: neu.refresh(force=True)))
        background_tasks.add(task)
        task.add_done_callback(background_tasks.discard)
        return "已开始，结果见执行记录"

    async def _job_subscription_check():
        return await run_logged_task("subscription_check", subscription_svc.run_due_subscriptions)

    async def _job_player_watch():
        # 每分钟一次，不写 task_run_logs；没有到时间的不会读取任何接口
        return await subscription_svc.run_due_subscriptions(players=True)

    async def _job_runtime_config():
        # 同步 Web 后台修改的运行时配置（API Key/访问策略/开关/日志级别）；不写 task_run_logs
        return await app_settings_svc.refresh_from_db()

    async def _job_ah_index_refresh():
        from app.services import auction as auction_svc

        if http_manager.budget_exceeded():
            return {"skipped": True, "reason": "budget_exceeded"}
        return await run_logged_task(
            "ah_index_refresh",
            lambda: auction_svc.update_price_index(
                pages=settings.ah_index_refresh_pages, force=True
            ),
        )

    async def _job_mayor_watch():
        from app.services import mayor as mayor_svc

        if http_manager.budget_exceeded():
            return {"skipped": True, "reason": "budget_exceeded"}
        return await run_logged_task("mayor_election_watch", mayor_svc.check_and_notify)

    async def _job_housekeeping():
        from app.services import housekeeping

        return await run_logged_task("housekeeping", housekeeping.run)

    async def _write_heartbeat() -> None:
        try:
            status = {
                "ts": utcnow().isoformat(),
                "pid": os.getpid(),
                "self_id": next((b.self_id for b in core.bots if b.platform == "qq"), ""),
                "platforms": {b.platform: b.self_id for b in core.bots},
                "started_at": started_at,
                "app_env": settings.app_env,
                "systemd": bool(os.environ.get("INVOCATION_ID")),
                "jobs": list_jobs(),
                "traffic": http_manager.traffic_snapshot(),
                "skycrypt": skycrypt.status(),
                "commands": list(timing.recent),
                "core_jobs": sorted(task_control.CORE_JOBS),
            }
            await task_control.set_runtime("status", status)
        except Exception as e:  # noqa: BLE001
            logger.debug("heartbeat_write_failed", error=repr(e))

    async def _job_bot_heartbeat():
        purge_expired_caches()
        await _write_heartbeat()
        return None

    async def _execute_request(req: dict[str, Any]) -> dict[str, Any]:
        kind = str(req.get("kind") or "")
        jid = str(req.get("job_id") or "")
        payload = req.get("payload") or {}
        by = str(req.get("requested_by") or "web")
        if kind == "restart_bot":
            if not os.environ.get("INVOCATION_ID"):
                raise ValueError("Bot 非 systemd 服务环境（缺少 INVOCATION_ID），拒绝重启")
            loop = asyncio.get_running_loop()
            loop.call_later(2.0, os._exit, 0)
            return {"restarting": True, "delay_seconds": 2}
        if kind == "request":
            return await bot_requests.run(payload, by)
        spec = job_specs.get(jid)
        if spec is None:
            raise ValueError(f"未知任务：{jid}（可能未启用或不在本进程注册）")
        if kind == "run":
            result = await (spec.get("run") or spec["factory"])()
            if isinstance(result, (dict, list, str, int, float, bool)) or result is None:
                out: Any = result
            else:
                out = str(result)
            return {"job_id": jid, "ran": True, "result": out}
        if jid in task_control.CORE_JOBS and kind in ("pause", "remove"):
            raise ValueError("核心任务不可暂停或移除")
        if kind == "pause":
            if scheduler.get_job(jid) is None:
                raise ValueError("任务当前未注册（可能已移除），请先恢复")
            pause_job(jid)
            await task_control.save_override(jid, is_paused=True, updated_by=by)
            return {"job_id": jid, "paused": True}
        if kind == "resume":
            if scheduler.get_job(jid) is None:
                register_interval_job(
                    spec["factory"], jid, spec["seconds"], description=spec["description"]
                )
            resume_job(jid)
            await task_control.save_override(jid, is_paused=False, is_removed=False, updated_by=by)
            return {"job_id": jid, "resumed": True}
        if kind == "remove":
            if jid in task_control.CORE_JOBS:
                raise ValueError("核心任务不可移除")
            remove_job(jid)
            await task_control.save_override(jid, is_removed=True, updated_by=by)
            return {"job_id": jid, "removed": True}
        if kind == "interval":
            try:
                sec = int(payload.get("interval") or payload.get("seconds") or 0)
            except (TypeError, ValueError):
                raise ValueError("间隔必须为整数秒") from None
            min_sec = int(spec.get("min", 30))
            if sec < min_sec:
                raise ValueError(f"该任务最小间隔为 {min_sec} 秒")
            if sec > 7 * 86400:
                raise ValueError("间隔不能超过 7 天（604800 秒）")
            if scheduler.get_job(jid) is None:
                raise ValueError("任务已移除，请先恢复后再修改间隔")
            await task_control.save_override(jid, interval_seconds=sec, updated_by=by)
            reschedule_job(jid, sec)
            return {"job_id": jid, "interval_seconds": sec}
        raise ValueError(f"未知任务操作：{kind}")

    async def _apply_overrides() -> None:
        rows = await task_control.list_overrides()
        for row in rows:
            jid = str(row.get("job_id") or "")
            spec = job_specs.get(jid)
            if spec is None:
                continue
            if row.get("is_removed"):
                remove_job(jid)
                continue
            if scheduler.get_job(jid) is None:
                register_interval_job(
                    spec["factory"], jid, spec["seconds"], description=spec["description"]
                )
            if row.get("interval_seconds"):
                reschedule_job(jid, max(int(spec.get("min", 30)), int(row["interval_seconds"])))
            if row.get("is_paused"):
                pause_job(jid)
        if rows:
            logger.info("job_overrides_applied", count=len(rows))

    async def _job_ipc_requests():
        try:
            reqs = await task_control.pending_requests(limit=10)
        except Exception as e:  # noqa: BLE001
            logger.debug("ipc_poll_failed", error=repr(e))
            return None
        if not reqs:
            return None
        for req in reqs:
            try:
                result = await _execute_request(req)
                await task_control.finish_request(int(req["id"]), result=result)
                logger.info("ipc_request_done", id=req["id"], kind=req["kind"], job_id=req["job_id"])
            except Exception as e:  # noqa: BLE001
                logger.warning("ipc_request_failed", id=req["id"], kind=req["kind"], error=repr(e))
                await task_control.finish_request(int(req["id"]), error=str(e) if isinstance(e, ValueError) else repr(e))
        await _write_heartbeat()
        return None

    # ---------------- 任务注册表（默认间隔；后台可通过 IPC 持久化覆盖） ----------------
    job_specs["monitor_tick"] = {
        "factory": _job_monitor_tick,
        "seconds": max(30, settings.monitor_tick_seconds),
        "min": 30,
        "description": "价格监控到期检查",
    }
    job_specs["notification_retry"] = {
        "factory": _job_notification_retry,
        "seconds": 30,
        "min": 10,
        "description": "通知队列投递/失败重试",
    }
    job_specs["runtime_config_refresh"] = {
        "factory": _job_runtime_config,
        "seconds": 60,
        "min": 30,
        "description": "同步 Web 运行时配置/访问策略/日志级别",
    }
    job_specs["ipc_requests"] = {
        "factory": _job_ipc_requests,
        "seconds": 5,
        "min": 5,
        "description": "处理 Web 任务控制请求（暂停/恢复/改间隔/立即执行/重启）",
    }
    job_specs["bot_heartbeat"] = {
        "factory": _job_bot_heartbeat,
        "seconds": 10,
        "min": 10,
        "description": "上报运行状态/任务列表/流量快照",
    }
    job_specs["housekeeping"] = {
        "factory": _job_housekeeping,
        "seconds": 6 * 3600,
        "min": 3600,
        "description": "清理过期的缓存和运行记录",
    }
    job_specs["player_watch"] = {
        "factory": _job_player_watch,
        "seconds": 60,
        "min": 60,
        "description": "玩家上下线和锻造监控检查",
    }
    job_specs["sold_prices"] = {
        "factory": _job_sold_prices,
        "seconds": 3600,
        "min": 1800,
        "description": "护符成交价更新（/missing 使用，每件 12 小时一次）",
    }
    job_specs["neu_update"] = {
        "factory": _job_neu,
        "run": _run_neu,
        "seconds": 3 * 3600,
        "min": 3600,
        "description": "NEU 游戏资料自动更新（每 7 天检查一次，没有新版本时不下载）",
    }
    if settings.updates_check_interval > 0:
        job_specs["subscription_check"] = {
            "factory": _job_subscription_check,
            "seconds": max(60, settings.updates_check_interval),
            "min": 60,
            "description": "更新订阅到期检查（Hypixel/MC/Modrinth/GitHub）",
        }
    if settings.bazaar_history_interval > 0:
        job_specs["bazaar_history"] = {
            "factory": _job_bazaar_history,
            "seconds": max(600, settings.bazaar_history_interval),
            "min": 600,
            "description": "Bazaar 价格历史采样",
        }
    if settings.ah_ended_poll_interval > 0:
        job_specs["ah_ended_poll"] = {
            "factory": _job_ah_ended_poll,
            "seconds": max(120, settings.ah_ended_poll_interval),
            "min": 120,
            "description": "AH 近期成交价采样（约 130KB/次）",
        }
    if settings.ah_index_refresh_interval > 0:
        job_specs["ah_index_refresh"] = {
            "factory": _job_ah_index_refresh,
            "seconds": max(3600, settings.ah_index_refresh_interval),
            "min": 3600,
            "description": "AH 全量最低 BIN 索引刷新",
        }

    if settings.mayor_poll_interval > 0:
        job_specs["mayor_election_watch"] = {
            "factory": _job_mayor_watch,
            "seconds": max(120, int(settings.mayor_poll_interval)),
            "min": 120,
            "description": "市长选举结果检测与推送（Hypixel 选举接口约 3KB/次）",
        }

    async def _startup() -> None:
        await http_manager.start()
        # 全新的数据库才会建表，其余由 Alembic 迁移
        try:
            await init_db()
        except Exception as e:  # noqa: BLE001
            logger.warning("init_db_failed", error=repr(e))
        try:
            await app_settings_svc.refresh_from_db()
        except Exception as e:  # noqa: BLE001
            logger.warning("runtime_config_load_failed", error=repr(e))

        for kind in ("private", "group"):
            notifier.register_sender(kind, partial(core.push, kind))
        notifier.reachable = core.reachable
        try:
            await task_control.fail_interrupted()
            await bot_requests.reopen_interrupted()
        except Exception as e:  # noqa: BLE001
            logger.warning("interrupted_cleanup_failed", error=repr(e))

        for jid, spec in job_specs.items():
            register_interval_job(
                spec["factory"],
                jid,
                int(spec["seconds"]),
                description=str(spec["description"]),
            )
        await start_scheduler()
        for platform in core.bots:  # QQ 由 NoneBot2 自己启动
            if work := getattr(platform, "run", None):
                core.spawn(work())
        try:
            await _apply_overrides()
        except Exception as e:  # noqa: BLE001
            logger.warning("job_overrides_apply_failed", error=repr(e))
        if (sold := scheduler.get_job("sold_prices")) and sold.next_run_time:  # 已暂停的不动；其他的启动后先更新一次，不等一小时
            sold.modify(next_run_time=datetime.now(timezone.utc) + timedelta(seconds=90))
        await _write_heartbeat()

        async def _icons() -> None:
            await asyncio.sleep(30)
            await assets.preload()

        icons = asyncio.create_task(_icons())
        background_tasks.add(icons)
        icons.add_done_callback(background_tasks.discard)
        if "mayor_election_watch" in job_specs and settings.mayor_notify_enabled:

            async def _first_mayor_watch() -> None:
                await asyncio.sleep(15)
                try:
                    await _job_mayor_watch()
                except Exception as e:  # noqa: BLE001
                    logger.warning("mayor_watch_initial_failed", error=repr(e))

            task = asyncio.create_task(_first_mayor_watch())
            background_tasks.add(task)  # 保留引用，否则任务可能在执行前被垃圾回收
            task.add_done_callback(background_tasks.discard)

    async def _shutdown() -> None:
        try:
            await shutdown_scheduler()
        finally:
            await http_manager.close()

    core.load_commands()
    if settings.discord_token:
        try:
            from app.bot.adapters.discord import DiscordBot

            core.bots.append(DiscordBot())
        except ImportError:
            logger.error("discord_not_installed", hint="执行 pip install discord.py 后重启")
    if settings.bridge_token:
        from app.bot.adapters.bridge import BridgeBot

        core.bots.append(BridgeBot())
    if settings.qq_enabled:
        from app.bot.adapters import qq

        qq.run(_startup, _shutdown)
        return

    async def _serve() -> None:
        stop = asyncio.Event()
        for name in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):  # Windows 不支持，直接按 Ctrl+C
                asyncio.get_running_loop().add_signal_handler(name, stop.set)
        try:
            await _startup()
            await stop.wait()
        finally:
            await _shutdown()

    asyncio.run(_serve())


if __name__ == "__main__":
    main()

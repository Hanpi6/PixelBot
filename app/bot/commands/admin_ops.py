"""QQ 后台管理指令（管理员，Web 后台的聊天入口补充）；输出文本由通用输出模板渲染。"""

from __future__ import annotations


import structlog
from sqlalchemy import select

import app.database as db
from app.bot.core import Bot, Finished, Message, MessageEvent, on_command
from app.core.config.settings import settings
from app.core.http_client import http_manager
from app.core.timeutil import fmt_time
from app.database.models_auth import GroupConfig
from app.services import auction as auction_svc
from app.services import app_settings
from app.services import bazaar as bazaar_svc
from app.services import market_prices, monitoring, output_system as out, permissions, player_bindings, skycrypt
from app.services import subscriptions
from app.services.notifications import notifier
from app.scheduler import list_jobs

logger = structlog.get_logger("bot.admin_ops")

qqadmin_cmd = on_command("qqadmin", aliases={"后台管理", "bot管理"})


async def _render_binding(b: dict) -> str:
    return await out.render(
        "qqadmin.bind_item",
        id=b["id"],
        qq_id=b["qq_id"],
        name=b["minecraft_name"],
        uuid=b["minecraft_uuid"],
        default_mark="（默认）" if b["is_default"] else "",
    )


async def do_binding(tokens: list[str]) -> str:
    """管理员管理所有人的玩家绑定。"""
    if not tokens:
        return await out.render("qqadmin.bind_usage")
    op = tokens[0].lower()
    if op in ("list", "ls", "列表"):
        rows = await player_bindings.list_bindings(tokens[1] if len(tokens) > 1 else None, limit=50)
        if not rows:
            return await out.render("qqadmin.bind_none")
        return await out.render("qqadmin.bind_list", lines="\n".join([await _render_binding(b) for b in rows]))
    if op in ("add", "添加"):
        if len(tokens) < 3:
            return await out.render("qqadmin.bind_usage_add")
        if not tokens[1].isdigit():
            return await out.render("qqadmin.bind_bad_qq")
        try:
            row = await player_bindings.add(tokens[1], tokens[2])
        except ValueError as e:
            return await out.render("qqadmin.bind_resolve_failed", error=str(e))
        return await out.render("qqadmin.bind_added", item=await _render_binding(row))
    if op in ("del", "delete", "删除"):
        if len(tokens) < 2 or not tokens[1].isdigit():
            return await out.render("qqadmin.bind_usage_del")
        gone = await player_bindings.delete(int(tokens[1]))
        if gone is None:
            return await out.render("qqadmin.bind_not_found", id=tokens[1])
        return await out.render("qqadmin.bind_deleted", item=await _render_binding(gone))
    return await out.render("qqadmin.bind_unknown")


async def _do_group(tokens: list[str]) -> str:
    if len(tokens) < 2 or not tokens[0].isdigit():
        return await out.render("qqadmin.group_usage")
    gid = tokens[0]
    action = tokens[1].lower()
    async with db.async_session_factory() as session:
        row = (
            await session.execute(select(GroupConfig).where(GroupConfig.group_id == gid))
        ).scalars().first()
        if action == "show":
            if row is None:
                return await out.render("qqadmin.group_none", gid=gid)
            return await out.render(
                "qqadmin.group_show",
                gid=gid,
                name=row.group_name or "未命名",
                whitelisted=bool(row.is_whitelisted),
                blacklisted=bool(row.is_blacklisted),
                features=row.features_enabled or "",
                note=row.note or "",
            )
        if row is None:
            row = GroupConfig(group_id=gid)
            session.add(row)
        if action in ("white", "whitelist", "白名单"):
            if len(tokens) < 3 or tokens[2].lower() not in ("on", "off", "true", "false", "1", "0"):
                return await out.render("qqadmin.group_white_usage")
            row.is_whitelisted = tokens[2].lower() in ("on", "true", "1")
            result = await out.render(
                "qqadmin.group_white", gid=gid, state="开" if row.is_whitelisted else "关"
            )
        elif action in ("black", "blacklist", "黑名单"):
            if len(tokens) < 3 or tokens[2].lower() not in ("on", "off", "true", "false", "1", "0"):
                return await out.render("qqadmin.group_black_usage")
            row.is_blacklisted = tokens[2].lower() in ("on", "true", "1")
            result = await out.render(
                "qqadmin.group_black", gid=gid, state="开" if row.is_blacklisted else "关"
            )
        elif action in ("features", "功能"):
            raw = tokens[2] if len(tokens) > 2 else ""
            if not raw:
                return await out.render("qqadmin.group_features_usage")
            if raw.lower() == "clear":
                row.features_enabled = ""
                result = await out.render("qqadmin.group_features_clear", gid=gid)
            else:
                items = [x.strip().lower() for x in raw.replace(";", ",").split(",") if x.strip()]
                valid = {f["key"] for f in permissions.FEATURES} | {"all"}
                bad = [x for x in items if x not in valid]
                if bad:
                    return await out.render(
                        "qqadmin.group_bad_features",
                        bad=", ".join(bad),
                        valid=", ".join(sorted(valid)),
                    )
                row.features_enabled = ",".join(dict.fromkeys(items))
                result = await out.render(
                    "qqadmin.group_features", gid=gid, features=row.features_enabled
                )
        else:
            return await out.render("qqadmin.group_unknown")
        await session.commit()
    await permissions.invalidate_cache()
    return result


async def _do_ban(tokens: list[str], qq: str) -> str:
    """QQ 黑名单，和后台「QQ 用户」是同一份。"""
    action, target = tokens[0].lower() if tokens else "list", tokens[1] if len(tokens) > 1 else ""
    if action == "list":
        return await out.render("qqadmin.ban_list", users=await permissions.banned_users(), notify=settings.blacklist_notify)
    if action == "notify" and target.lower() in ("on", "off", "开", "关"):
        if not permissions.is_superuser(qq):
            return await out.render("common.super_only")
        on = target.lower() in ("on", "开")
        await app_settings.set_setting("blacklist_notify", on, username=f"QQ:{qq}")
        return await out.render("qqadmin.ban_notify", on=on)
    if action in ("add", "del") and target.isdigit() and 5 <= len(target) <= 20:
        try:
            changed = await permissions.set_banned(target, action == "add")
        except ValueError as e:
            return await out.render("common.error_op", message=str(e))
        return await out.render("qqadmin.ban_done", qq=target, banned=action == "add", changed=changed)
    return await out.render("qqadmin.ban_usage")


async def _do_refresh(tokens: list[str]) -> str:
    if not tokens:
        return await out.render("qqadmin.refresh_usage")
    what = tokens[0].lower()
    try:
        if what == "bazaar":
            if http_manager.budget_exceeded():
                return await out.render("qqadmin.budget_exceeded")
            data = await bazaar_svc.get_bazaar_all(force=True)
            return await out.render(
                "qqadmin.refresh_bazaar", count=len(data.get("products") or {})
            )
        if what == "ah":
            pages = int(tokens[1]) if len(tokens) > 1 and tokens[1].isdigit() else 2
            pages = max(1, min(pages, 60))
            res = await auction_svc.update_price_index(pages=pages, force=True)
            return await out.render("qqadmin.refresh_ah", pages=pages, res=res)
        if what in ("prices", "skyhelper", "price"):
            data = await market_prices.get_skyhelper_prices(force=True)
            return await out.render("qqadmin.refresh_prices", count=len(data))
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        logger.warning("qqadmin_refresh_failed", what=what, error=repr(e))
        return await out.render("qqadmin.refresh_failed", error=str(e))
    return await out.render("qqadmin.refresh_unknown")


async def _do_status() -> str:
    rules = await monitoring.list_rules()
    sub_stats = await subscriptions.stats()
    jobs = list_jobs()
    traffic = http_manager.traffic_snapshot()
    recent = await notifier.history(limit=200)
    counts = {"sent": 0, "failed": 0, "pending": 0}
    for r in recent:
        st = r.get("status") or "pending"
        counts[st] = counts.get(st, 0) + 1
    skycrypt_text = (
        "✅"
        if skycrypt.enabled()
        else ("Key未配置" if not skycrypt.is_configured() else "已关闭")
    )
    return await out.render(
        "qqadmin.status",
        sub_count=sub_stats.get("subscriptions", 0),
        sub_active=sub_stats.get("active", 0),
        rule_count=len(rules),
        job_count=len(jobs),
        sent=counts.get("sent", 0),
        failed=counts.get("failed", 0),
        pending=counts.get("pending", 0),
        traffic_mb=traffic.get("total_mb", 0),
        events=sub_stats.get("events", 0),
        hypixel_icon="✅" if settings.hypixel_api_key else "❌",
        github_icon="✅" if settings.github_token else "—",
        skycrypt_text=skycrypt_text,
    )


async def _do_tasks() -> str:
    jobs = list_jobs()
    if not jobs:
        return await out.render("qqadmin.tasks_empty")
    lines = []
    for j in sorted(jobs, key=lambda x: str(x.get("next_run_time") or "z")):
        status = "⏸暂停" if j.get("paused") else "运行"
        lines.append(
            await out.render(
                "qqadmin.task_item",
                id=j["id"],
                interval=j.get("interval_seconds") or "?",
                status=status,
                description=j.get("description") or "",
                next_run_time=fmt_time(j["next_run_time"]) if j.get("next_run_time") else "—",
            )
        )
    return await out.render("qqadmin.tasks", lines="\n".join(lines))


async def _do_api() -> str:
    traffic = http_manager.traffic_snapshot()
    traffic_lines = [
        f"  - {k}: {v.get('requests')} 次 / {v.get('mb')} MB"
        for k, v in (traffic.get("by_api") or {}).items()
    ]
    skycrypt_text = (
        "可用"
        if skycrypt.enabled()
        else ("Key 已配置但关闭" if skycrypt.is_configured() else "未配置 Key")
    )
    return await out.render(
        "qqadmin.api",
        hypixel_status="已配置" if settings.hypixel_api_key else "未配置",
        github_status="已配置" if settings.github_token else "未配置（共享限额 60/h）",
        modrinth_ua=settings.modrinth_user_agent,
        skycrypt_text=skycrypt_text,
        skycrypt_base=skycrypt.status().get("base"),
        traffic_mb=traffic.get("total_mb", 0),
        traffic_text=("\n" + "\n".join(traffic_lines)) if traffic_lines else "",
    )


@qqadmin_cmd.handle()
async def handle_qqadmin(bot: Bot, event: MessageEvent, arg: Message):
    if not await permissions.is_admin(str(event.get_user_id())):
        await qqadmin_cmd.finish(await out.render("common.admin_only"))
    tokens = arg.extract_plain_text().strip().split()
    if not tokens:
        await qqadmin_cmd.finish(await out.render("qqadmin.help"))
    sub = tokens[0].lower()
    rest = tokens[1:]
    try:
        if sub in ("status", "状态", "overview"):
            text = await _do_status()
        elif sub in ("api", "apistatus", "api状态"):
            text = await _do_api()
        elif sub in ("tasks", "任务", "jobs"):
            text = await _do_tasks()
        elif sub in ("notify", "notifications", "通知", "通知记录"):
            n = int(rest[0]) if rest and rest[0].isdigit() else 10
            n = max(1, min(n, 30))
            items = await notifier.history(limit=n)
            if not items:
                text = await out.render("qqadmin.notify_empty")
            else:
                lines = []
                for it in items:
                    lines.append(
                        await out.render(
                            "qqadmin.notify_item",
                            id=it["id"],
                            status=it["status"],
                            target_type=it["target_type"],
                            target_id=it["target_id"],
                            time=fmt_time(it.get("sent_at") or it.get("created_at")),
                            error=str(it.get("error") or "")[:60],
                        )
                    )
                text = await out.render(
                    "qqadmin.notify", count=len(items), lines="\n".join(lines)
                )
        elif sub in ("group", "群", "群聊"):
            text = await _do_group(rest)
        elif sub in ("ban", "黑名单"):
            text = await _do_ban(rest, str(event.get_user_id()))
        elif sub in ("bind", "绑定"):
            text = await do_binding(rest)
        elif sub in ("refresh", "刷新"):
            text = await _do_refresh(rest)
        else:
            text = await out.render("qqadmin.help")
        await qqadmin_cmd.finish(text[:3900])
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error("qqadmin_error", error=repr(e))
        await qqadmin_cmd.finish(await out.render("common.error_op", message=str(e)))

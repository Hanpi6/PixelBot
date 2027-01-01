"""Phase 8/11：更新订阅与查询指令（输出文本由通用输出模板渲染）。

/sub 管理订阅　/watch 玩家上下线　/updates 查看更新　/notify 测试推送　/adminstatus 运行状态
写法见 /help sub 和 /help updates。
"""

from __future__ import annotations

import time

import structlog

from app.bot.core import Bot, Finished, Message, MessageEvent, on_command
from app.bot.query import OFF_WORDS, reply, split_args
from app.core.timeutil import fmt_published, fmt_time, from_ms, parse_dt
from app.core.config.settings import settings
from app.services import monitoring, output_system as out, permissions, subscriptions
from app.services.hypixel import watch
from app.services.subscriptions import latest
from app.bot.query import fail
from app.bot.commands.market import _paged
from app.bot.commands.monitor import _default_targets, _is_admin, target_label
from app.services.notifications import notifier
from app.services.notifications.templates import ICONS, event_label, push_ctx
from app.services.updates import github as gh_svc
from app.services.updates import hypixel as hypixel_svc
from app.services.updates import minecraft as mc_svc
from app.services.updates import modrinth as mr_svc
from app.services.updates.common import UpdateItem, clip

logger = structlog.get_logger("bot.subscriptions")

sub_cmd = on_command("sub", aliases={"subscribe", "订阅"})
watch_cmd = on_command("watch", aliases={"监控玩家", "上下线"})
updates_cmd = on_command("updates", aliases={"更新"})
latest_cmd = on_command("latest", aliases={"最新版本"})
notify_cmd = on_command("notify", aliases={"推送测试"})
admin_status_cmd = on_command("adminstatus", aliases={"运行状态", "sysstatus"})


def _events_text(source: str, events: str | None) -> str:
    return "、".join(event_label(source, e) for e in (events or "").split(",") if e)


async def _render_sub(s: dict) -> str:
    targets = "、".join(target_label(t["target_type"], t["target_id"]) for t in s.get("targets") or []) or "未设置"
    ctx = {
        "id": s["id"],
        "source": s["source"],
        "ref_name": s["ref_name"],
        "ref_id": s["ref_id"],
        "flags": "⏸暂停" if s.get("is_paused") else "",
        "events": _events_text(s["source"], s.get("events")),
        "interval": s.get("interval"),
        "targets_text": targets,
        "last_checked_at": fmt_time(s.get("last_checked_at")),
        "last_event_at": fmt_time(s.get("last_event_at")),
        "owner_qq": s.get("owner_qq") or "—",
        "last_error": clip(str(s["last_error"]), 100) if s.get("last_error") else "",
    }
    return await out.render("sub.item", **ctx)


async def _render_event(e: dict) -> str:
    ctx = {
        "id": e["id"],
        "source": e["source"],
        "category": e.get("category") or "-",
        "title": e.get("title") or "",
        "published_at": fmt_published(e.get("published_at")) if e.get("published_at") else "",
        "summary": clip(str(e["summary"]), 140) if e.get("summary") else "",
        "url": e.get("url") or "",
    }
    return await out.render("sub.event_item", **ctx)


def _update_row(it: UpdateItem) -> dict:
    ctx = push_ctx({"source": it.source, "category": it.category, "title": it.title, "summary": it.summary, "url": it.url, "published_at": it.published_at, "details": it.details})
    return {"tag": ctx["kind"], "title": ctx["title"], "date": ctx["date"], "meta": ctx["note"], "summary": clip(it.summary, 130), "url": it.url}


async def _reply_guard(handler, text: str) -> None:
    await handler.finish(text[:1900])


@sub_cmd.handle()
async def handle_sub(bot: Bot, event: MessageEvent, arg: Message):
    if not await _is_admin(event):
        await sub_cmd.finish(await out.render("common.admin_only"))
    tokens = arg.extract_plain_text().strip().split()
    if not tokens:
        await sub_cmd.finish(await out.render("sub.help"))
    action = tokens[0].lower()
    try:
        if action in ("list", "ls", "列表"):
            subs = await subscriptions.list_subscriptions()
            if not subs:
                await _reply_guard(sub_cmd, await out.render("sub.empty"))
            lines = [await _render_sub(s) for s in subs]
            await _reply_guard(sub_cmd, await out.render("sub.list", lines="\n".join(lines)))

        if action == "sources":
            srcs = []
            for m in (s for s in subscriptions.sources_meta() if not s["admin_only"]):
                srcs.append(
                    {
                        "source": m["source"],
                        "label": m["label"],
                        "events_text": ", ".join(m["events"]),
                        "default_text": ", ".join(m["default_events"]),
                        "note": m["note"],
                    }
                )
            await _reply_guard(sub_cmd, await out.render("sub.sources", sources=srcs))

        if action == "add":
            if len(tokens) < 2:
                await sub_cmd.finish(await out.render("sub.usage_add"))
            source_in = tokens[1]
            rest = tokens[2:]
            kv: dict[str, str] = {}
            positional: list[str] = []
            for tok in rest:
                if "=" in tok and not tok.startswith(("http://", "https://")):
                    k, _, v = tok.partition("=")
                    kv[k.lower()] = v
                else:
                    positional.append(tok)
            src_norm = subscriptions.normalize_source(source_in)
            ref = positional[0] if positional else ""
            if subscriptions.SOURCE_CONFIG[src_norm].get("needs_ref") and not ref:
                await sub_cmd.finish(await out.render("sub.need_ref", source=src_norm))
            targets = None
            if kv.get("targets"):
                targets = []
                for part in kv["targets"].split(","):
                    if ":" not in part:
                        raise ValueError("targets 的格式为 group:群号 或 private:QQ号")
                    tt, _, ti = part.partition(":")
                    targets.append((tt, ti))
            else:
                targets = _default_targets(event)
            events = kv.get("events")
            config = {}
            if kv.get("interval"):
                config["interval"] = int(kv["interval"])
            if kv.get("limit"):
                config["limit"] = max(1, min(30, int(kv["limit"])))
            res = await subscriptions.add_subscription(
                src_norm,
                ref,
                owner_qq=str(event.get_user_id()),
                targets=targets,
                events=events,
                config=config,
            )
            base = res.get("baseline") or {}
            note = ""
            if base and not base.get("ok"):
                note = (
                    "\n⚠️ 第一次读取失败，稍后会自动重试。原因：" + clip(str(base.get("error")), 120)
                )
            sub_row = await subscriptions.get_subscription(res["id"])
            item_text = await _render_sub(sub_row) if sub_row else ""
            await _reply_guard(
                sub_cmd,
                await out.render(
                    "sub.add_ok",
                    id=res["id"],
                    ref_name=res["ref_name"],
                    events=res.get("events"),
                    interval=res.get("interval"),
                    note=note,
                    item_text=item_text,
                ),
            )

        if action in ("del", "delete", "删除"):
            if len(tokens) < 2:
                await sub_cmd.finish(await out.render("sub.usage_del"))
            sid = int(tokens[1])
            ok = await subscriptions.delete_subscription(sid)
            await _reply_guard(
                sub_cmd, await out.render("sub.deleted" if ok else "sub.not_found", id=sid)
            )

        if action in ("pause", "暂停", "resume", "恢复"):
            if len(tokens) < 2:
                await sub_cmd.finish(await out.render("sub.usage_state", action=action))
            sid = int(tokens[1])
            paused = action in ("pause", "暂停")
            ok = await subscriptions.pause_subscription(sid, paused)
            key = ("sub.paused" if paused else "sub.resumed") if ok else "sub.not_found"
            await _reply_guard(sub_cmd, await out.render(key, id=sid))

        if action == "events":
            if len(tokens) < 2:
                await sub_cmd.finish(await out.render("sub.usage_events"))
            sid = int(tokens[1])
            ev_arg = tokens[2] if len(tokens) > 2 else ""
            res = await subscriptions.update_subscription(sid, events=ev_arg)
            if res is None:
                await sub_cmd.finish(await out.render("sub.not_found", id=sid))
            await _reply_guard(
                sub_cmd, await out.render("sub.events_set", id=sid, events=_events_text(res["source"], res["events"]))
            )

        if action == "interval":
            if len(tokens) < 3:
                await sub_cmd.finish(await out.render("sub.usage_interval"))
            sid = int(tokens[1])
            sec = int(tokens[2])
            res = await subscriptions.update_subscription(sid, interval=sec)
            if res is None:
                await sub_cmd.finish(await out.render("sub.not_found", id=sid))
            await _reply_guard(
                sub_cmd,
                await out.render("sub.interval_set", id=sid, interval=res["interval"]),
            )

        if action == "target":
            if len(tokens) < 5:
                await sub_cmd.finish(await out.render("sub.usage_target"))
            op, sid, tt, ti = tokens[1].lower(), int(tokens[2]), tokens[3], tokens[4]
            if op == "add":
                targets = await subscriptions.add_target(sid, tt, ti)
            elif op in ("del", "remove"):
                targets = await subscriptions.remove_target(sid, tt, ti)
            else:
                raise ValueError("此处应为 add 或 del")
            if targets is None:
                await sub_cmd.finish(await out.render("sub.not_found", id=sid))
            text = (
                "、".join(target_label(t["target_type"], t["target_id"]) for t in targets) or "没有目标，不会推送"
            )
            await _reply_guard(
                sub_cmd, await out.render("sub.target_updated", id=sid, targets_text=text)
            )

        if action == "check":
            if len(tokens) < 2:
                await sub_cmd.finish(await out.render("sub.usage_check"))
            sid = int(tokens[1])
            res = await subscriptions.check_subscription(sid, force=True, notify=True)
            if not res.get("ok"):
                await _reply_guard(
                    sub_cmd,
                    await out.render(
                        "sub.check_failed", id=sid, error=clip(str(res.get("error")), 300)
                    ),
                )
            await _reply_guard(
                sub_cmd,
                await out.render(
                    "sub.check_ok",
                    id=sid,
                    fetched=res.get("fetched"),
                    new_events=res.get("new_events"),
                    matched_events=res.get("matched_events"),
                    notified=res.get("notified"),
                    duration_ms=res.get("duration_ms"),
                ),
            )

        if action in ("history", "历史"):
            if len(tokens) < 2:
                await sub_cmd.finish(await out.render("sub.usage_history"))
            sid = int(tokens[1])
            limit = min(10, int(tokens[2])) if len(tokens) > 2 else 5
            sub = await subscriptions.get_subscription(sid)
            if sub is None:
                await sub_cmd.finish(await out.render("sub.not_found", id=sid))
            evs = await subscriptions.history_events(subscription_id=sid, limit=limit)
            lines = (
                "\n".join([await _render_event(e) for e in evs]) if evs else "暂无历史事件"
            )
            await _reply_guard(
                sub_cmd,
                await out.render(
                    "sub.history",
                    id=sid,
                    ref_name=sub["ref_name"],
                    count=len(evs),
                    lines=lines,
                ),
            )

        if action in ("log", "logs", "日志"):
            if len(tokens) < 2:
                await sub_cmd.finish(await out.render("sub.usage_log"))
            sid = int(tokens[1])
            limit = min(10, int(tokens[2])) if len(tokens) > 2 else 5
            logs = await subscriptions.fetch_logs(subscription_id=sid, limit=limit)
            if not logs:
                await _reply_guard(
                    sub_cmd, await out.render("sub.log_empty", id=sid)
                )
            lines = []
            for r in logs:
                lines.append(
                    await out.render(
                        "sub.log_item",
                        checked_at=fmt_time(r["checked_at"]),
                        status=r["status"],
                        fetched_count=r["fetched_count"],
                        new_events=r["new_events"],
                        duration_ms=r["duration_ms"],
                        error=clip(r["error"], 80) if r.get("error") else "",
                    )
                )
            await _reply_guard(
                sub_cmd, await out.render("sub.log", id=sid, lines="\n".join(lines))
            )

        if action == "resend":
            if len(tokens) < 2:
                await sub_cmd.finish(await out.render("sub.usage_resend"))
            eid = int(tokens[1])
            sid = int(tokens[2]) if len(tokens) > 2 else None
            res = await subscriptions.resend_event(eid, subscription_id=sid)
            if not res.get("ok"):
                await _reply_guard(
                    sub_cmd,
                    await out.render("sub.resend_failed", error=res.get("error")),
                )
            await _reply_guard(
                sub_cmd,
                await out.render(
                    "sub.resend_ok",
                    eid=eid,
                    sent=res.get("sent"),
                    targets=res.get("targets"),
                ),
            )

        help_text = await out.render("sub.help")
        await sub_cmd.finish(await out.render("sub.unknown", help=help_text))
    except ValueError as e:
        await _reply_guard(sub_cmd, await out.render("common.error_param", message=str(e)))
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error("sub_command_error", error=repr(e))
        await _reply_guard(
            sub_cmd, await out.render("common.error_op", message=clip(str(e), 200))
        )


async def _watch_state(uuid: str) -> str:
    s = await watch.state(uuid)
    if not s:
        return "尚未检查"
    when = fmt_time(from_ms(s["at"]))
    return f"在线，{when} 登录" if s["online"] else f"离线，{when} 退出"


@watch_cmd.handle()
async def handle_watch(event: MessageEvent, arg: Message):
    """/watch 列表　/watch 玩家名 添加　/watch 玩家名 off 取消。只管这个群或这个私聊。"""
    here = _default_targets(event)[0]
    target = {"target_type": here[0], "target_id": here[1]}
    words = arg.extract_plain_text().split()
    try:
        mine = [s for s in await subscriptions.list_subscriptions() if s["source"] == "player" and target in s["targets"]]
        if not words:
            await watch_cmd.finish(await out.render("watch.list", players=[{"name": s["ref_name"], "state": await _watch_state(s["ref_id"])} for s in mine], enabled=subscriptions.enabled("player")))
        if not await permissions.can_manage_chat(event):
            await watch_cmd.finish(await out.render("watch.denied"))
        off = len(words) > 1 and words[-1].lower() in OFF_WORDS
        removing = off or len(words) > 1 and words[0].lower() in ("del", "remove", "取消", "删除")
        name = words[0] if off or not removing else words[-1]
        found = [s for s in mine if s["ref_name"].lower() == name.lower()]
        if removing:
            for s in found:
                if not await subscriptions.remove_target(s["id"], *here):
                    await subscriptions.delete_subscription(s["id"])
            await watch_cmd.finish(await out.render("watch.removed" if found else "watch.not_found", name=found[0]["ref_name"] if found else name))
        subscriptions.require_enabled("player")
        if found:
            await watch_cmd.finish(await out.render("watch.exists", name=found[0]["ref_name"]))
        if len(mine) >= settings.web_max_subscriptions:
            await watch_cmd.finish(await out.render("watch.full", max=settings.web_max_subscriptions))
        qq = str(event.get_user_id())
        own = next((s for s in await subscriptions.list_subscriptions(owner_qq=qq) if s["source"] == "player" and s["ref_name"].lower() == name.lower()), None)
        if own:  # 自己在别处已经监控了同一个人，加一个推送目标就可以
            await subscriptions.add_target(own["id"], *here)
        else:
            own = await subscriptions.add_subscription("player", name, owner_qq=qq, targets=[here])
        await watch_cmd.finish(await out.render("watch.added", name=own["ref_name"]))
    except Finished:
        raise
    except ValueError as e:  # 未启用、未公开在线状态、人数已满，要让使用者看到原因
        await watch_cmd.finish(await out.render("watch.failed", message=str(e)))
    except Exception as e:  # noqa: BLE001
        await fail(watch_cmd, e)


@updates_cmd.handle()
async def handle_updates(bot: Bot, event: MessageEvent, arg: Message):
    tokens = arg.extract_plain_text().strip().split()
    if not tokens:
        await updates_cmd.finish(await out.render("updates.help"))
    try:
        src = {"status": "hypixel_status", "mc": "minecraft", "hypixel": "hypixel"}.get(tokens[0].lower()) or subscriptions.normalize_source(tokens[0])
        if src in ("hypixel", "skyblock_version", "hypixel_status", "minecraft"):
            n = min(5, int(tokens[1])) if len(tokens) > 1 and tokens[1].isdigit() else 3
            icon = ICONS[src]
            if src == "hypixel":
                items = await hypixel_svc.fetch_news(force=True)
                label = "SkyBlock 更新"
            elif src == "skyblock_version":
                items = await hypixel_svc.fetch_version()
                label = "SkyBlock 版本号"
            elif src == "hypixel_status":
                items = await hypixel_svc.fetch_status(force=True)
                label = "Hypixel 服务器状态"
                n = min(5, int(tokens[1])) if len(tokens) > 1 and tokens[1].isdigit() else 5
            else:
                items = await mc_svc.fetch_versions(force=False, limit=max(3, n))
                label = "Minecraft 更新"
            if not items:
                if src == "hypixel_status":
                    await updates_cmd.finish(
                        await out.render("updates.status_ok", label=label)
                    )
                await updates_cmd.finish(await out.render("updates.no_data", label=label))
            rows = [_update_row(it) for it in items[:n]]
            await _reply_guard(
                updates_cmd,
                (
                    await out.render(
                        "updates.list",
                        icon=icon,
                        label=label,
                        count=min(n, len(items)),
                        note="",
                        items=rows,
                    )
                ).rstrip(),
            )

        if src == "modrinth":
            if len(tokens) < 2:
                await updates_cmd.finish(await out.render("updates.usage_modrinth"))
            ref = tokens[1]
            n = min(5, int(tokens[2])) if len(tokens) > 2 and tokens[2].isdigit() else 3
            items = await mr_svc.fetch_versions(ref, limit=max(3, n), force=True)
            project = await mr_svc.resolve_project(ref)
            rows = [_update_row(it) for it in items[:n]]
            await _reply_guard(
                updates_cmd,
                (
                    await out.render(
                        "updates.list",
                        icon="🧩",
                        label=f"Modrinth · {project['title']}",
                        count=min(n, len(items)),
                        note="",
                        items=rows,
                    )
                ).rstrip(),
            )

        if src == "github":
            if len(tokens) < 2:
                await updates_cmd.finish(await out.render("updates.usage_github"))
            ref = tokens[1]
            n = min(5, int(tokens[2])) if len(tokens) > 2 and tokens[2].isdigit() else 3
            items = await gh_svc.fetch_releases(ref, limit=max(3, n), force=True)
            if not items:
                await updates_cmd.finish(
                    await out.render("updates.no_github_releases", ref=ref)
                )
            rows = [_update_row(it) for it in items[:n]]
            await _reply_guard(
                updates_cmd,
                (
                    await out.render(
                        "updates.list",
                        icon="🐙",
                        label="GitHub 最新 Release",
                        count=min(n, len(items)),
                        note="",
                        items=rows,
                    )
                ).rstrip(),
            )
    except ValueError as e:
        await _reply_guard(
            updates_cmd, await out.render("common.error_param", message=str(e))
        )
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        await _reply_guard(
            updates_cmd,
            await out.render("common.error_failed", message=clip(str(e), 200)),
        )


@latest_cmd.handle()
async def handle_latest(event: MessageEvent, arg: Message):
    words, page, _ = split_args(arg.extract_plain_text())
    if len(words) > 1 or (words and words[0].lower() not in ("mod", "mods", "模组")):
        await latest_cmd.finish(await out.render("latest.usage"))
    target = _default_targets(event)[0]
    try:
        found = await latest.projects(target, every=target[0] == "private" and permissions.is_superuser(target[1]))
        if not found:
            await latest_cmd.finish(await out.render("latest.empty", group=target[0] == "group"))
        ctx = await _paged(found, page, "latest", "mod", size=8)  # 一条文字消息放得下的数量
        await reply(latest_cmd, "latest.mod", {**ctx, "rows": await latest.read(ctx["rows"])})
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        await fail(latest_cmd, e)


@notify_cmd.handle()
async def handle_notify(bot: Bot, event: MessageEvent, arg: Message):
    if not await _is_admin(event):
        await notify_cmd.finish(await out.render("common.admin_only"))
    tokens = arg.extract_plain_text().strip().split()
    if len(tokens) < 2 or tokens[0].lower() not in ("test", "测试"):
        await notify_cmd.finish(await out.render("notify.usage"))
    text = arg.extract_plain_text().strip()[len(tokens[0]):].strip() or "这是一条测试推送，通知通道正常。"
    ttype, tid = _default_targets(event)[0]
    ok = await notifier.send(
        f"manual:test:{event.get_user_id()}:{int(time.time())}",
        ttype,
        tid,
        await out.render("notify.push", text=text),
        priority="high",
        force=True,
    )
    await notify_cmd.finish(await out.render("notify.sent" if ok else "notify.failed"))


@admin_status_cmd.handle()
async def handle_admin_status(bot: Bot, event: MessageEvent):
    if not await _is_admin(event):
        await admin_status_cmd.finish(await out.render("common.admin_only"))
    from app.core.http_client import http_manager
    from app.scheduler import list_jobs

    try:
        jobs = list_jobs()
        rules = await monitoring.list_rules()
        sub_stats = await subscriptions.stats()
        traffic = http_manager.traffic_snapshot()
        recent = await notifier.history(limit=200)
        by_status = {"sent": 0, "failed": 0, "pending": 0}
        for r in recent:
            st = r.get("status") or "pending"
            by_status[st] = by_status.get(st, 0) + 1
        jobs_due = sorted(
            (j for j in jobs if j.get("next_run_time")),
            key=lambda j: j["next_run_time"],
        )
        jobs_lines = []
        for j in jobs_due[:8]:
            nrt = j["next_run_time"]
            parsed_nrt = parse_dt(nrt)
            nrt_s = fmt_time(parsed_nrt) if parsed_nrt is not None else str(nrt)
            jobs_lines.append(
                f"  · {j['id']}：{j.get('description') or ''} · 下次 {nrt_s}"
            )
        text = await out.render(
            "adminstatus.result",
            job_count=len(jobs),
            sub_count=sub_stats.get("subscriptions", 0),
            sub_active=sub_stats.get("active", 0),
            rule_count=len(rules),
            sent=by_status.get("sent", 0),
            failed=by_status.get("failed", 0),
            pending=by_status.get("pending", 0),
            events=sub_stats.get("events", 0),
            traffic_mb=traffic.get("total_mb", 0),
            jobs_text="\n".join(jobs_lines),
        )
        await _reply_guard(admin_status_cmd, text.rstrip())
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error("adminstatus_error", error=repr(e))
        await _reply_guard(
            admin_status_cmd,
            await out.render("common.error_op", message=clip(str(e), 200)),
        )

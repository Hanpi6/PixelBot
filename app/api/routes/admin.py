"""Phase 8/9 管理后台 API：订阅、监控、通知、玩家绑定、任务记录、概览。

所有写操作要求管理员及以上角色；敏感配置不在此暴露。
"""

from __future__ import annotations

import asyncio
import os
import time
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import psutil
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update

import app.database as db
from app.api.dependencies import require_admin, require_readonly, require_super_admin, verify_csrf
from app.core.config.settings import settings
from app.core import persistent_cache as pc
from app.core import request_ctx
from app.core.timeutil import utcnow
from app.database.models_auth import GroupConfig, QQUser
from app.database.models_business import (
    MonitorRule,
    NotificationLog,
    PlayerBinding,
    Subscription,
    TaskRunLog,
    UpdateEvent,
)
from app.services import accounts as account_svc
from app.services import app_settings, audit, bot_requests, command_registry, custom_commands, db_admin, monitoring, permissions
from app.services import mayor as mayor_svc
from app.services import output_system
from app.services import player_bindings, portal, skyblock_admin, skycrypt, task_control, web_guard, web_sessions
from app.services import subscriptions as sub_svc
from app.services.notifications import notifier
from app.services.skyblock import sbxp

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(verify_csrf)])


def _bad(e: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


def _safe_targets(raw: list[Any] | None) -> list[Any]:
    out: list[Any] = []
    for t in raw or []:
        if isinstance(t, str) and ":" in t:
            tt, _, ti = t.partition(":")
            out.append((tt, ti))
        elif isinstance(t, dict):
            out.append((t.get("target_type"), t.get("target_id")))
        else:
            raise ValueError("推送目标格式应为 private:QQ 或 group:群号")
    return out


# ============================================================
# 概览
# ============================================================


@router.get("/overview")
async def overview(user=Depends(require_readonly)) -> dict[str, Any]:
    async with db.async_session_factory() as session:
        monitor_count = (await session.execute(select(func.count(MonitorRule.id)))).scalar() or 0
        monitor_paused = (
            await session.execute(select(func.count(MonitorRule.id)).where(MonitorRule.is_paused.is_(True)))
        ).scalar() or 0
        sub_count = (await session.execute(select(func.count(Subscription.id)))).scalar() or 0
        sub_paused = (
            await session.execute(select(func.count(Subscription.id)).where(Subscription.is_paused.is_(True)))
        ).scalar() or 0
        event_count = (await session.execute(select(func.count(UpdateEvent.id)))).scalar() or 0
        bind_count = (await session.execute(select(func.count(PlayerBinding.id)))).scalar() or 0
        notif_rows = (
            await session.execute(select(NotificationLog.status, func.count(NotificationLog.id)).group_by(NotificationLog.status))
        ).all()
        notif = {str(k): int(v) for k, v in notif_rows}
        recent_tasks = (
            await session.execute(select(TaskRunLog).order_by(TaskRunLog.id.desc()).limit(8))
        ).scalars().all()
        active_subs = (
            await session.execute(select(func.count(Subscription.id)).where(Subscription.is_paused.is_(False)))
        ).scalar() or 0
    return {
        "monitor": {"total": int(monitor_count), "paused": int(monitor_paused)},
        "subscriptions": {"total": int(sub_count), "active": int(active_subs), "paused": int(sub_paused)},
        "update_events": int(event_count),
        "player_bindings": int(bind_count),
        "notifications": {
            "sent": notif.get("sent", 0),
            "failed": notif.get("failed", 0),
            "pending": notif.get("pending", 0),
            "total": sum(notif.values()),
        },
        "recent_tasks": [
            {
                "id": r.id,
                "job_id": r.job_id,
                "status": r.status,
                "started_at": r.started_at,
                "finished_at": r.finished_at,
                "summary": r.summary,
                "error": r.error,
            }
            for r in recent_tasks
        ],
    }


# ============================================================
# 更新订阅
# ============================================================


class SubCreate(BaseModel):
    source: str
    ref: str = ""
    events: str | None = None
    interval: int | None = None
    targets: list[Any] = Field(default_factory=list)
    owner_qq: str = "web"


class SubPatch(BaseModel):
    events: str | None = None
    interval: int | None = None
    paused: bool | None = None


class TargetBody(BaseModel):
    target_type: str
    target_id: str


def _targets_text(targets: list[dict[str, Any]]) -> str:
    return "、".join(f"{'群' if t['target_type'] == 'group' else 'QQ'} {t['target_id']}" for t in targets) or "无"


@router.get("/subscriptions")
async def list_subs(user=Depends(require_readonly)) -> dict[str, Any]:
    subs = await sub_svc.list_subscriptions()
    return {"items": subs, "total": len(subs)}


@router.post("/subscriptions")
async def create_sub(body: SubCreate, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        conf = {}
        if body.interval:
            conf["interval"] = int(body.interval)
        res = await sub_svc.add_subscription(
            body.source,
            body.ref,
            owner_qq=body.owner_qq,
            targets=_safe_targets(body.targets),
            events=body.events,
            config=conf,
            admin=True,
        )
        await _audit(user, "subscription.create", f"#{res['id']} {res['ref_name']}", f"来源 {body.source}，内容 {res['events']}，推送到 {_targets_text(res['targets'])}")
        return res
    except Exception as e:  # noqa: BLE001
        raise _bad(e) from e


@router.patch("/subscriptions/{sub_id}")
async def patch_sub(sub_id: int, body: SubPatch, user=Depends(require_admin)) -> dict[str, Any]:
    before = await sub_svc.get_subscription(sub_id)
    try:
        res = await sub_svc.update_subscription(
            sub_id, events=body.events, interval=body.interval or (0 if "interval" in body.model_fields_set else None), paused=body.paused
        )
    except ValueError as e:
        raise _bad(e) from e
    if res is None or before is None:
        raise HTTPException(status_code=404, detail="订阅不存在")
    change = audit.describe_changes(before, res, {"events": "内容", "interval": "间隔（秒）", "is_paused": "暂停"})
    await _audit(user, "subscription.update", f"#{sub_id} {res['ref_name']}", change)
    return res


@router.delete("/subscriptions/{sub_id}")
async def delete_sub(sub_id: int, user=Depends(require_admin)) -> dict[str, Any]:
    before = await sub_svc.get_subscription(sub_id)
    if before is None or not await sub_svc.delete_subscription(sub_id):
        raise HTTPException(status_code=404, detail="订阅不存在")
    await _audit(user, "subscription.delete", f"#{sub_id} {before['ref_name']}", f"推送到 {_targets_text(before['targets'])}")
    return {"ok": True}


@router.post("/subscriptions/{sub_id}/check")
async def check_sub(sub_id: int, user=Depends(require_admin)) -> dict[str, Any]:
    if await sub_svc.get_subscription(sub_id) is None:
        raise HTTPException(status_code=404, detail="订阅不存在")
    # Web 进程无法直接发 QQ：检查后把新事件写入通知待发队列，由 Bot 进程投递
    return await sub_svc.check_subscription(sub_id, force=True, notify=True, deliver=False)


async def _pushed(user: Any, action: str, target: str, res: dict[str, Any] | None) -> dict[str, Any]:
    if res is None:
        raise HTTPException(status_code=404, detail="找不到，可能已经删除")
    if not res["targets"]:
        raise HTTPException(status_code=400, detail="还没有选择推送到哪里")
    await _audit(user, action, target, f"发给 {res['queued']} 个目标")
    return res


@router.post("/subscriptions/{sub_id}/test")
async def test_sub(sub_id: int, user=Depends(require_admin)) -> dict[str, Any]:
    return await _pushed(user, "subscription.test", f"#{sub_id}", await sub_svc.test_push(sub_id))


@router.post("/subscriptions/{sub_id}/targets")
async def add_sub_target(sub_id: int, body: TargetBody, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        res = await sub_svc.add_target(sub_id, body.target_type, body.target_id)
    except ValueError as e:
        raise _bad(e) from e
    if res is None:
        raise HTTPException(status_code=404, detail="订阅不存在")
    await _audit(user, "subscription.targets", f"#{sub_id}", f"推送目标改为 {_targets_text(res)}")
    return {"targets": res}


@router.delete("/subscriptions/{sub_id}/targets/{target_type}/{target_id}")
async def del_sub_target(sub_id: int, target_type: str, target_id: str, user=Depends(require_admin)) -> dict[str, Any]:
    res = await sub_svc.remove_target(sub_id, target_type, target_id)
    if res is None:
        raise HTTPException(status_code=404, detail="订阅不存在")
    await _audit(user, "subscription.targets", f"#{sub_id}", f"推送目标改为 {_targets_text(res)}")
    return {"targets": res}


@router.get("/subscriptions/{sub_id}/history")
async def sub_history(sub_id: int, limit: int = Query(20, ge=1, le=100), user=Depends(require_readonly)) -> dict[str, Any]:
    if await sub_svc.get_subscription(sub_id) is None:
        raise HTTPException(status_code=404, detail="订阅不存在")
    evs = await sub_svc.history_events(subscription_id=sub_id, limit=limit)
    return {"items": evs, "total": len(evs)}


@router.get("/subscriptions/{sub_id}/logs")
async def sub_logs(sub_id: int, limit: int = Query(20, ge=1, le=100), user=Depends(require_readonly)) -> dict[str, Any]:
    logs = await sub_svc.fetch_logs(subscription_id=sub_id, limit=limit)
    return {"items": logs, "total": len(logs)}


@router.get("/update-sources")
async def update_sources(user=Depends(require_readonly)) -> dict[str, Any]:
    return {"items": sub_svc.sources_meta()}


@router.get("/update-events")
async def update_events(
    source: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    user=Depends(require_readonly),
) -> dict[str, Any]:
    evs = await sub_svc.history_events(source=source, limit=limit)
    return {"items": evs, "total": len(evs)}


@router.post("/update-events/{event_id}/resend")
async def resend_update_event(event_id: int, subscription_id: int | None = None, user=Depends(require_admin)) -> dict[str, Any]:
    res = await sub_svc.resend_event(event_id, subscription_id=subscription_id, deliver=False)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error"))
    return res


# ============================================================
# 价格监控
# ============================================================


class MonitorCreate(BaseModel):
    monitor_type: str
    item_id: str
    condition: str
    threshold: float
    threshold_max: float | None = None
    item_name: str = ""
    metric: str | None = None
    check_interval: int | None = None
    cooldown: int | None = None
    targets: list[Any] = Field(default_factory=list)
    note: str = ""


class MonitorPatch(BaseModel):
    condition: str | None = None
    threshold: float | None = None
    threshold_max: float | None = None
    is_paused: bool | None = None
    check_interval: int | None = None
    cooldown: int | None = None
    item_id: str | None = None
    item_name: str | None = None
    note: str | None = None
    metric: str | None = None


@router.get("/monitor/rules")
async def list_rules(user=Depends(require_readonly)) -> dict[str, Any]:
    rules = await monitoring.list_rules()
    out = []
    for r in rules:
        r2 = dict(r)
        r2["targets"] = await monitoring.list_targets(int(r["id"]))
        out.append(r2)
    return {"items": out, "total": len(out)}


@router.post("/monitor/rules")
async def create_rule(body: MonitorCreate, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        filters = {}
        if body.metric:
            filters["metric"] = body.metric
        rid = await monitoring.create_rule(
            body.monitor_type,
            body.item_id,
            body.condition,
            body.threshold,
            body.threshold_max,
            item_name=body.item_name,
            extra_filters=filters,
            check_interval=body.check_interval,
            cooldown=body.cooldown,
            owner_qq=f"web:{user.username}",  # 加前缀，避免纯数字用户名和某个 QQ 混淆
            note=body.note,
            targets=_safe_targets(body.targets),
        )
        rule = await monitoring.get_rule(rid)
        await _audit(user, "monitor.create", f"#{rid} {body.item_id}", f"条件 {monitoring.describe_rule(rule)}，推送到 {_targets_text(await monitoring.list_targets(rid))}")
        return rule
    except ValueError as e:
        raise _bad(e) from e


@router.patch("/monitor/rules/{rule_id}")
async def patch_rule(rule_id: int, body: MonitorPatch, user=Depends(require_admin)) -> dict[str, Any]:
    sent = body.model_dump(exclude_unset=True)
    fields = {k: v for k, v in sent.items() if v is not None or k in ("check_interval", "cooldown")}  # 这两项送出空值就是恢复默认
    before = await monitoring.get_rule(rule_id)
    metric = fields.pop("metric", None)
    if metric is not None:
        if metric not in monitoring.BAZAAR_METRICS:
            raise HTTPException(status_code=400, detail=f"不支持的指标：{metric}")
        if before is None:
            raise HTTPException(status_code=404, detail="规则不存在")
        fields["extra_filters"] = {**monitoring.parse_filters(before["extra_filters"]), "metric": metric}
    try:
        ok = await monitoring.update_rule(rule_id, **fields)
    except ValueError as e:
        raise _bad(e) from e
    after = await monitoring.get_rule(rule_id)
    if not ok or before is None or after is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    change = audit.describe_changes(
        {**before, "text": monitoring.describe_rule(before)},
        {**after, "text": monitoring.describe_rule(after)},
        {"text": "条件", "extra_filters": "筛选", "check_interval": "间隔（秒）", "cooldown": "冷却（秒）", "is_paused": "暂停", "note": "备注"},
    )
    await _audit(user, "monitor.update", f"#{rule_id} {after['item_id']}", change)
    return after


@router.delete("/monitor/rules/{rule_id}")
async def delete_rule(rule_id: int, user=Depends(require_admin)) -> dict[str, Any]:
    before = await monitoring.get_rule(rule_id)
    if before is None or not await monitoring.delete_rule(rule_id):
        raise HTTPException(status_code=404, detail="规则不存在")
    await _audit(user, "monitor.delete", f"#{rule_id} {before['item_id']}", f"条件 {monitoring.describe_rule(before)}")
    return {"ok": True}


@router.post("/monitor/rules/{rule_id}/check")
async def check_rule(rule_id: int, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        return await monitoring.check_rule(rule_id, manual=True)
    except ValueError as e:
        raise _bad(e) from e


@router.post("/monitor/rules/{rule_id}/test")
async def test_rule(rule_id: int, user=Depends(require_admin)) -> dict[str, Any]:
    return await _pushed(user, "monitor.test", f"#{rule_id}", await monitoring.test_push(rule_id))


@router.post("/monitor/rules/{rule_id}/targets")
async def add_rule_target(rule_id: int, body: TargetBody, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        await monitoring.add_target(rule_id, body.target_type, body.target_id)
    except ValueError as e:
        raise _bad(e) from e
    targets = await monitoring.list_targets(rule_id)
    await _audit(user, "monitor.targets", f"#{rule_id}", f"推送目标改为 {_targets_text(targets)}")
    return {"targets": targets}


@router.delete("/monitor/rules/{rule_id}/targets/{target_type}/{target_id}")
async def del_rule_target(rule_id: int, target_type: str, target_id: str, user=Depends(require_admin)) -> dict[str, Any]:
    await monitoring.remove_target(rule_id, target_type, target_id)
    targets = await monitoring.list_targets(rule_id)
    await _audit(user, "monitor.targets", f"#{rule_id}", f"推送目标改为 {_targets_text(targets)}")
    return {"targets": targets}


@router.get("/monitor/events")
async def monitor_events(rule_id: int | None = None, limit: int = Query(30, ge=1, le=100), user=Depends(require_readonly)) -> dict[str, Any]:
    evs = await monitoring.get_events(rule_id=rule_id, limit=limit)
    return {"items": evs, "total": len(evs)}


# ============================================================
# 通知中心
# ============================================================


class NotifyTest(BaseModel):
    target_type: str = "private"
    target_id: str
    content: str = "这是一条来自 Web 后台的测试通知。"


@router.get("/notifications")
async def list_notifications(
    status: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    user=Depends(require_readonly),
) -> dict[str, Any]:
    items = await notifier.history(limit=limit, status=status)
    return {"items": items, "total": len(items)}


@router.post("/notifications/{log_id}/resend")
async def resend_notification(log_id: int, user=Depends(require_admin)) -> dict[str, Any]:
    if not await notifier.reset_for_resend(log_id):
        raise HTTPException(status_code=404, detail="通知记录不存在")
    return {"ok": True, "queued": True, "note": "已重新入队，Bot 进程会尽快发送"}


@router.post("/notifications/retry-failed")
async def retry_failed_notifications(user=Depends(require_admin)) -> dict[str, Any]:
    """把所有 failed 记录重置为 pending，由 Bot 进程统一投递。"""
    async with db.async_session_factory() as session:
        res = await session.execute(
            update(NotificationLog)
            .where(NotificationLog.status == "failed")
            .values(status="pending", retry_count=0, next_retry_at=None)
        )
        await session.commit()
        count = int(res.rowcount or 0)
    return {"ok": True, "queued": count}


@router.post("/notifications/test")
async def test_notification(body: NotifyTest, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        tt, ti = _safe_targets([f"{body.target_type}:{body.target_id}"])[0]
    except ValueError as e:
        raise _bad(e) from e
    event_id = f"manual:web:test:{int(time.time())}"
    ok = await notifier.enqueue(event_id, tt, ti, f"🔔 Web 后台测试通知\n{body.content}", priority="high", force=True)
    return {"ok": ok, "queued": True, "event_id": event_id}


# ============================================================
# 玩家绑定
# ============================================================


class BindingCreate(BaseModel):
    qq_id: str
    minecraft_uuid: str = ""
    minecraft_name: str = ""


@router.get("/players/bindings")
async def list_bindings(qq: str | None = None, user=Depends(require_readonly)) -> dict[str, Any]:
    return {"items": await player_bindings.list_bindings(qq)}


@router.post("/players/bindings")
async def add_binding(body: BindingCreate, user=Depends(require_admin)) -> dict[str, Any]:
    """添加玩家绑定：UUID 自动通过 Mojang 获取；只填 UUID 时自动补全当前 MC 名。"""
    try:
        res = await player_bindings.add(body.qq_id, body.minecraft_name, body.minecraft_uuid)
    except ValueError as e:
        raise _bad(e) from e
    await _audit(user, "binding.save", f"QQ {res['qq_id']}", f"玩家 {res['minecraft_name']}")
    return res


@router.delete("/players/bindings/{binding_id}")
async def delete_binding(binding_id: int, user=Depends(require_admin)) -> dict[str, Any]:
    res = await player_bindings.delete(binding_id)
    if res is None:
        raise HTTPException(status_code=404, detail="绑定不存在")
    await _audit(user, "binding.delete", f"QQ {res['qq_id']}", f"玩家 {res['minecraft_name']}")
    return {"ok": True}


# ============================================================
# 任务记录
# ============================================================


@router.get("/tasks/logs")
async def task_logs(limit: int = Query(50, ge=1, le=200), user=Depends(require_readonly)) -> dict[str, Any]:
    async with db.async_session_factory() as session:
        rows = (
            await session.execute(select(TaskRunLog).order_by(TaskRunLog.id.desc()).limit(limit))
        ).scalars().all()
    return {
        "note": "调度器运行在 Bot 进程；此处展示最近的执行记录（task_run_logs）",
        "items": [
            {
                "id": r.id,
                "job_id": r.job_id,
                "status": r.status,
                "started_at": r.started_at,
                "finished_at": r.finished_at,
                "summary": r.summary,
                "error": r.error,
            }
            for r in rows
        ],
    }


# ============================================================
# 操作审计
# ============================================================


async def _audit(user: Any, action: str, target: Any, detail: str = "") -> None:
    await audit.write(action, target, detail, username=str(getattr(user, "username", "")), role=str(getattr(user, "role", "")), actor="admin")


# ============================================================
# 系统设置 / API Key（脱敏）
# ============================================================


class SettingWrite(BaseModel):
    value: Any


@router.get("/settings")
async def get_settings(user=Depends(require_readonly)) -> dict[str, Any]:
    await app_settings.refresh_from_db()  # 机器人也会改设置（/alias、/qqadmin），要显示最新的
    items = await app_settings.list_settings_masked()
    cats: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        cats.setdefault(it["category"], []).append(it)
    return {"items": items, "categories": cats}


@router.get("/settings/secrets")
async def reveal_settings_secrets(user=Depends(require_super_admin)) -> dict[str, Any]:
    """返回所有 secret 类型设置的当前明文值（仅超级管理员；用于后台密钥明文显示）。"""
    out: dict[str, str] = {}
    for key, d in app_settings.SETTING_DEFS.items():
        if d.get("type") == "secret":
            out[key] = str(getattr(settings, d["attr"], "") or "")
    await _audit(user, "setting.reveal", "secrets", "keys=" + ",".join(out.keys()))
    return {"items": out}


def _check_allowlist(value: Any) -> None:
    """保存前确认不会把自己锁在外面。"""
    info = request_ctx.current()
    nets = web_guard.parse_networks(str(value or ""))
    if info and nets and not web_guard.is_local(info.ip) and not web_guard.in_networks(web_guard.parse_ip(info.ip), nets):
        raise ValueError(f"列表里没有你现在的 IP（{info.ip}），保存后你会立即无法使用后台")


@router.put("/settings/{key}")
async def update_setting(key: str, body: SettingWrite, user=Depends(require_super_admin)) -> dict[str, Any]:
    try:
        old = app_settings.SETTING_DEFS.get(key, {})
        if key == "admin_ip_allowlist":
            _check_allowlist(body.value)
        old_value = app_settings.get_current(key)
        res = await app_settings.set_setting(key, body.value, username=str(user.username))
    except ValueError as e:
        raise _bad(e) from e
    change = "内容不记录" if old.get("type") in ("secret", "sensitive") else f"{old_value} → {app_settings.get_current(key)}"
    await _audit(user, "setting.update", old.get("label") or key, change)
    if res.get("restart_required"):
        res["note"] = "已保存；该配置的调度间隔需重启 qqbot-bot 后生效"
    else:
        res["note"] = "已保存；Bot 进程最多 60 秒内同步生效"
    return res


@router.delete("/settings/{key}")
async def reset_setting(key: str, user=Depends(require_super_admin)) -> dict[str, Any]:
    try:
        res = await app_settings.reset_setting(key, username=str(user.username))
    except ValueError as e:
        raise _bad(e) from e
    await _audit(user, "setting.reset", app_settings.SETTING_DEFS[key]["label"], "恢复默认值")
    res["note"] = "已恢复默认值（.env / 代码默认）；Bot 进程最多 60 秒内同步"
    return res


@router.delete("/settings/{key}/keys/{key_id}")
async def remove_setting_key(key: str, key_id: str, user=Depends(require_super_admin)) -> dict[str, Any]:
    """删除可以填写多个的密钥中的一个。"""
    try:
        res = await app_settings.remove_key(key, key_id, username=str(user.username))
    except ValueError as e:
        raise _bad(e) from e
    await _audit(user, "setting.update", app_settings.SETTING_DEFS[key]["label"], "删除一个，内容不记录")
    return res


@router.post("/settings/test/{key}")
async def test_setting(key: str, user=Depends(require_super_admin)) -> dict[str, Any]:
    import httpx

    from app.core.config.settings import settings

    if key == "hypixel_api_key":
        api_key = settings.hypixel_api_key
        if not api_key:
            raise HTTPException(status_code=400, detail="未配置 Hypixel API Key")
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                r = await client.get(
                    "https://api.hypixel.net/v2/counts", headers={"API-Key": api_key}
                )
            data = {}
            try:
                data = r.json()
            except Exception:  # noqa: BLE001
                pass
            ok = r.status_code == 200 and bool(data.get("success"))
            return {
                "ok": ok,
                "status": r.status_code,
                "message": "Hypixel API Key 可用" if ok else str(data.get("cause") or r.status_code),
                "players": data.get("playerCount") if ok else None,
            }
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"测试失败：{e}") from e
    if key == "github_token":
        headers = {"Accept": "application/vnd.github+json", "User-Agent": settings.modrinth_user_agent}
        if settings.github_token:
            headers["Authorization"] = f"Bearer {settings.github_token}"
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                r = await client.get("https://api.github.com/rate_limit", headers=headers)
            data = r.json() if r.status_code == 200 else {}
            core = (data.get("resources") or {}).get("core") or {}
            ok = r.status_code == 200
            return {
                "ok": ok,
                "status": r.status_code,
                "message": "GitHub API 可用" if ok else "GitHub API 返回异常",
                "authenticated": bool(settings.github_token),
                "limit": core.get("limit"),
                "remaining": core.get("remaining"),
            }
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"测试失败：{e}") from e
    if key == "skycrypt_api_key":
        res = await skycrypt.test_key()
        return res
    raise HTTPException(status_code=400, detail="该配置项不支持在线测试")


# ============================================================
# QQ 权限 / 群聊管理（分群、分账号）
# ============================================================


_QQ_LABELS = {"is_banned": "黑名单", "is_admin": "管理员", "is_whitelisted": "白名单", "nickname": "昵称", "note": "备注"}


class QQUserBody(BaseModel):
    qq_id: str
    is_admin: bool = False
    is_whitelisted: bool = False
    is_banned: bool = False
    nickname: str = ""
    note: str = ""


class QQUserPatch(BaseModel):
    is_admin: bool | None = None
    is_whitelisted: bool | None = None
    is_banned: bool | None = None
    nickname: str | None = None
    note: str | None = None


def _qq_dict(r: QQUser) -> dict[str, Any]:
    return {**permissions.user_dict(r), "source": "db", "editable": True}


@router.get("/qq-users")
async def list_qq_users(limit: int = Query(200, ge=1, le=1000), user=Depends(require_readonly)) -> dict[str, Any]:
    from app.core.config.settings import settings

    async with db.async_session_factory() as session:
        rows = (
            await session.execute(select(QQUser).order_by(QQUser.last_active_at.desc(), QQUser.id.desc()).limit(limit))
        ).scalars().all()
        marked = select(QQUser).where(or_(QQUser.is_banned, QQUser.is_whitelisted, QQUser.is_admin), QQUser.id.not_in([r.id for r in rows]))
        rows = [*rows, *(await session.execute(marked)).scalars()]  # 设置过的人很久没有活动也要找得到
        count = (await session.execute(select(func.count(QQUser.id)))).scalar_one()
    items = [_qq_dict(r) for r in rows]
    have = {it["qq_id"] for it in items}
    for sq in sorted(settings.superuser_set):
        if sq not in have:
            items.insert(
                0,
                {
                    "id": 0,
                    "qq_id": sq,
                    "is_admin": True,
                    "is_super_admin": True,
                    "is_banned": False,
                    "is_whitelisted": True,
                    "nickname": "",
                    "note": "环境变量 SUPERUSERS 配置的超级管理员",
                    "last_active_at": None,
                    "source": "env",
                    "editable": False,
                },
            )
    return {"items": items, "total": len(items), "hidden": count - len(rows)}


@router.post("/qq-users")
async def upsert_qq_user(body: QQUserBody, user=Depends(require_admin)) -> dict[str, Any]:
    qq = body.qq_id.strip()
    if not qq.isdigit():
        raise HTTPException(status_code=400, detail="QQ 号必须是数字")
    async with db.async_session_factory() as session:
        row = (await session.execute(select(QQUser).where(QQUser.qq_id == qq))).scalars().first()
        if row is None:
            row = QQUser(qq_id=qq)
            session.add(row)
        row.is_admin = bool(body.is_admin)
        row.is_whitelisted = bool(body.is_whitelisted)
        row.is_banned = bool(body.is_banned)
        row.nickname = body.nickname.strip()[:128]
        row.note = body.note.strip()[:255]
        await session.commit()
        out = _qq_dict(row)
    await permissions.invalidate_cache()
    await _audit(user, "qq_user.upsert", qq, f"admin={body.is_admin} white={body.is_whitelisted} banned={body.is_banned}")
    return out


@router.patch("/qq-users/{qq_id}")
async def patch_qq_user(qq_id: str, body: QQUserPatch, user=Depends(require_admin)) -> dict[str, Any]:
    from app.core.config.settings import settings

    if qq_id in settings.superuser_set and any(
        getattr(body, f) is not None for f in ("is_admin", "is_banned")
    ):
        raise HTTPException(status_code=400, detail="环境变量 SUPERUSERS 中的超级管理员不可在后台降权/封禁")
    async with db.async_session_factory() as session:
        row = (await session.execute(select(QQUser).where(QQUser.qq_id == qq_id))).scalars().first()
        if row is None:
            if qq_id in settings.superuser_set:
                raise HTTPException(status_code=400, detail="超级管理员来自 SUPERUSERS 配置，仅可修改备注")
            raise HTTPException(status_code=404, detail="QQ 用户不存在")
        before = _qq_dict(row)
        for field in ("is_admin", "is_whitelisted", "is_banned"):
            val = getattr(body, field)
            if val is not None:
                setattr(row, field, bool(val))
        if body.nickname is not None:
            row.nickname = body.nickname.strip()[:128]
        if body.note is not None:
            row.note = body.note.strip()[:255]
        await session.commit()
        out = _qq_dict(row)
    await permissions.invalidate_cache()
    await _audit(user, "qq_user.patch", qq_id, audit.describe_changes(before, out, _QQ_LABELS))
    return out


@router.delete("/qq-users/{qq_id}")
async def delete_qq_user(qq_id: str, user=Depends(require_admin)) -> dict[str, Any]:
    from app.core.config.settings import settings

    if qq_id in settings.superuser_set:
        raise HTTPException(status_code=400, detail="超级管理员来自 SUPERUSERS 配置，不可删除")
    async with db.async_session_factory() as session:
        row = (await session.execute(select(QQUser).where(QQUser.qq_id == qq_id))).scalars().first()
        if row is None:
            raise HTTPException(status_code=404, detail="QQ 用户不存在")
        await session.delete(row)
        await session.commit()
    await permissions.invalidate_cache()
    await _audit(user, "qq_user.delete", qq_id)
    return {"ok": True}


class GroupBody(BaseModel):
    group_id: str
    group_name: str = ""
    is_whitelisted: bool = False
    is_blacklisted: bool = False
    is_muted: bool = False
    push_muted: bool = False
    join_review: bool = False
    welcome: str = Field("", max_length=500)
    features_enabled: str | list[str] = ""
    note: str = ""


class GroupPatch(BaseModel):
    group_name: str | None = None
    is_whitelisted: bool | None = None
    is_blacklisted: bool | None = None
    is_muted: bool | None = None
    push_muted: bool | None = None
    join_review: bool | None = None
    welcome: str | None = Field(None, max_length=500)
    features_enabled: str | list[str] | None = None
    note: str | None = None


def _features_csv(raw: str | list[str] | None) -> str:
    if isinstance(raw, list):
        items = [str(x).strip().lower() for x in raw if str(x).strip()]
    else:
        items = [x.strip().lower() for x in str(raw or "").replace(";", ",").split(",") if x.strip()]
    valid = {f["key"] for f in permissions.FEATURES} | {"all"}
    bad = [x for x in items if x not in valid]
    if bad:
        raise ValueError(f"未知功能开关：{', '.join(bad)}（可用：{', '.join(sorted(valid))}）")
    return ",".join(dict.fromkeys(items))


def _group_dict(r: GroupConfig) -> dict[str, Any]:
    out = permissions.group_dict(r)
    return {**out, "feature_list": [x for x in out["features_enabled"].split(",") if x]}


@router.get("/features")
async def list_features(user=Depends(require_readonly)) -> dict[str, Any]:
    return {"items": permissions.FEATURES}


@router.get("/groups")
async def list_groups(limit: int = Query(200, ge=1, le=1000), user=Depends(require_readonly)) -> dict[str, Any]:
    async with db.async_session_factory() as session:
        rows = (
            await session.execute(
                select(GroupConfig).order_by(GroupConfig.last_active_at.desc(), GroupConfig.id.desc()).limit(limit)
            )
        ).scalars().all()
        marked = select(GroupConfig).where(or_(GroupConfig.is_blacklisted, GroupConfig.is_whitelisted, GroupConfig.is_muted), GroupConfig.id.not_in([r.id for r in rows]))
        rows = [*rows, *(await session.execute(marked)).scalars()]
        count = (await session.execute(select(func.count(GroupConfig.id)))).scalar_one()
    return {"items": [_group_dict(r) for r in rows], "total": len(rows), "hidden": count - len(rows)}


@router.post("/groups")
async def upsert_group(body: GroupBody, user=Depends(require_admin)) -> dict[str, Any]:
    gid = body.group_id.strip()
    if not gid.isdigit():
        raise HTTPException(status_code=400, detail="群号必须是数字")
    try:
        feats = _features_csv(body.features_enabled)
    except ValueError as e:
        raise _bad(e) from e
    async with db.async_session_factory() as session:
        row = (await session.execute(select(GroupConfig).where(GroupConfig.group_id == gid))).scalars().first()
        if row is None:
            row = GroupConfig(group_id=gid)
            session.add(row)
        row.group_name = body.group_name.strip()[:128]
        row.is_whitelisted = bool(body.is_whitelisted)
        row.is_blacklisted = bool(body.is_blacklisted)
        row.is_muted = bool(body.is_muted)
        row.push_muted = bool(body.push_muted)
        row.join_review = bool(body.join_review)
        row.welcome = body.welcome.strip()
        row.features_enabled = feats
        row.note = body.note.strip()[:255]
        await session.commit()
        out = _group_dict(row)
    await permissions.invalidate_cache()
    await _audit(user, "group.upsert", gid, f"white={body.is_whitelisted} black={body.is_blacklisted} feats={feats}")
    return out


@router.patch("/groups/{group_id}")
async def patch_group(group_id: str, body: GroupPatch, user=Depends(require_admin)) -> dict[str, Any]:
    async with db.async_session_factory() as session:
        row = (await session.execute(select(GroupConfig).where(GroupConfig.group_id == group_id))).scalars().first()
        if row is None:
            raise HTTPException(status_code=404, detail="群配置不存在")
        before = _group_dict(row)
        for field in ("is_whitelisted", "is_blacklisted", "is_muted", "push_muted", "join_review"):
            val = getattr(body, field)
            if val is not None:
                setattr(row, field, bool(val))
        if body.group_name is not None:
            row.group_name = body.group_name.strip()[:128]
        if body.note is not None:
            row.note = body.note.strip()[:255]
        if body.welcome is not None:
            row.welcome = body.welcome.strip()
        if body.features_enabled is not None:
            try:
                row.features_enabled = _features_csv(body.features_enabled)
            except ValueError as e:
                raise _bad(e) from e
        await session.commit()
        out = _group_dict(row)
    await permissions.invalidate_cache()
    labels = {"is_muted": "完全静音", "push_muted": "不推送", "join_review": "入群审核", "welcome": "欢迎词", "is_blacklisted": "黑名单", "is_whitelisted": "白名单", "features_enabled": "功能", "group_name": "群名", "note": "备注"}
    await _audit(user, "group.patch", group_id, audit.describe_changes(before, out, labels))
    return out


@router.delete("/groups/{group_id}")
async def delete_group(group_id: str, user=Depends(require_admin)) -> dict[str, Any]:
    async with db.async_session_factory() as session:
        row = (await session.execute(select(GroupConfig).where(GroupConfig.group_id == group_id))).scalars().first()
        if row is None:
            raise HTTPException(status_code=404, detail="群配置不存在")
        await session.delete(row)
        await session.commit()
    await permissions.invalidate_cache()
    await _audit(user, "group.delete", group_id)
    return {"ok": True}


# ============================================================
# 好友和加群申请（由机器人执行，规则见 app/services/bot_requests.py）
# ============================================================


class RequestAdd(BaseModel):
    kind: str
    target: str


class RequestDecision(BaseModel):
    approve: bool


async def _by_bot(user: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """交给机器人执行并等待结果。"""
    request_id = await task_control.enqueue("request", str(payload.get("id") or payload.get("target")), payload, requested_by=str(user.username))
    done = await task_control.wait_request(request_id)
    if done is None:
        raise HTTPException(status_code=503, detail="机器人没有响应，恢复运行后会自动处理")
    if done["error"]:
        raise HTTPException(status_code=400, detail=done["error"])
    return json.loads(done["result"])


@router.get("/requests")
async def list_requests(user=Depends(require_readonly)) -> dict[str, Any]:
    return {
        "items": await bot_requests.items(),
        "auto_today": await bot_requests.auto_today(),
        "daily_limit": settings.friend_daily_limit,
        "ready": (await task_control.get_runtime("requests") or {}).get("ready"),
        "bot_qq": (await task_control.get_runtime("status") or {}).get("self_id") or "",
    }


@router.post("/requests")
async def add_request(body: RequestAdd, user=Depends(require_super_admin)) -> dict[str, Any]:
    target = body.target.strip()
    if body.kind not in ("friend", "invite") or not (target.isdigit() and 5 <= len(target) <= 12):
        raise HTTPException(status_code=400, detail="号码应为 5 到 12 位数字")
    result = await _by_bot(user, {"op": "add", "kind": body.kind, "target": target})
    await _audit(user, "request.add", f"{'QQ' if body.kind == 'friend' else '群'} {target}")
    return result


@router.post("/requests/{request_id}")
async def decide_request(request_id: int, body: RequestDecision, user=Depends(require_super_admin)) -> dict[str, Any]:
    result = await _by_bot(user, {"id": request_id, "approve": body.approve})
    await _audit(user, "request.approve" if body.approve else "request.reject", bot_requests.title(result["item"]))
    return result


@router.get("/known-targets")
async def known_targets(user=Depends(require_readonly)) -> dict[str, Any]:
    data = await permissions.list_known_targets()
    data["features"] = permissions.FEATURES
    return data

# ============================================================
# 自定义指令 / 自定义缩写
# ============================================================


class CustomCmdBody(BaseModel):
    trigger: str
    kind: str = "reply"
    target: str
    description: str = ""
    feature: str = ""
    require_admin: bool = False
    is_enabled: bool = True


class CustomCmdPatch(BaseModel):
    trigger: str | None = None
    kind: str | None = None
    target: str | None = None
    description: str | None = None
    feature: str | None = None
    require_admin: bool | None = None
    is_enabled: bool | None = None


class CustomPreviewBody(BaseModel):
    kind: str = "alias"
    target: str
    args: str = ""
    qq: str = ""
    group: str = ""


@router.get("/custom-commands")
async def list_custom_commands(user=Depends(require_readonly)) -> dict[str, Any]:
    items = await custom_commands.list_commands()
    return {
        "items": items,
        "total": len(items),
        "reserved": sorted(custom_commands.RESERVED),
        "features": permissions.FEATURES,
        "cache_ttl_seconds": 10,
        "help": "alias=缩写重写为内置指令（如 /sb {args}）；reply=固定回复（支持 {args}/{qq}/{group}/{time}/{date}）；修改约 10 秒内被 Bot 加载",
    }


@router.post("/custom-commands")
async def save_custom_command(body: CustomCmdBody, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        res = await custom_commands.upsert_command(
            body.model_dump(), username=str(user.username)
        )
    except ValueError as e:
        raise _bad(e) from e
    await _audit(user, "custom_command.save", res["trigger"], f"kind={res['kind']} target={res['target'][:120]}")
    return res


@router.patch("/custom-commands/{cmd_id}")
async def patch_custom_command(cmd_id: int, body: CustomCmdPatch, user=Depends(require_admin)) -> dict[str, Any]:
    fields = body.model_dump(exclude_none=True)
    if not fields:
        raise HTTPException(status_code=400, detail="没有需要修改的字段")
    try:
        res = await custom_commands.patch_command(cmd_id, fields, username=str(user.username))
    except ValueError as e:
        raise _bad(e) from e
    if res is None:
        raise HTTPException(status_code=404, detail="自定义指令不存在")
    await _audit(user, "custom_command.patch", str(cmd_id), str(fields)[:300])
    return res


@router.delete("/custom-commands/{cmd_id}")
async def delete_custom_command(cmd_id: int, user=Depends(require_admin)) -> dict[str, Any]:
    if not await custom_commands.delete_command(cmd_id):
        raise HTTPException(status_code=404, detail="自定义指令不存在")
    await _audit(user, "custom_command.delete", str(cmd_id))
    return {"ok": True}


@router.post("/custom-commands/preview")
async def preview_custom_command(body: CustomPreviewBody, user=Depends(require_readonly)) -> dict[str, Any]:
    if body.kind == "alias":
        out = custom_commands.render_alias_target(body.target, body.args)
    else:
        out = custom_commands.render_reply(
            body.target, args=body.args, qq=body.qq or "10001", group=body.group
        )
    return {"kind": body.kind, "output": out}


# ============================================================
# SkyBlock 玩家管理 / 缓存
# ============================================================


@router.get("/skyblock/player")
async def skyblock_player(
    player: str = Query(..., min_length=1),
    profile: str | None = None,
    source: str = "auto",
    refresh: bool = False,
    include_skycrypt: bool = False,
    include_networth: bool = True,
    user=Depends(require_readonly),
) -> dict[str, Any]:
    try:
        return await skyblock_admin.query_player(
            player,
            profile or None,
            source=source,
            refresh=refresh,
            include_skycrypt=include_skycrypt,
            include_networth=include_networth,
        )
    except ValueError as e:
        raise _bad(e) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"SkyBlock 查询失败：{e}") from e


@router.get("/skyblock/gaps")
async def skyblock_gaps(user=Depends(require_readonly)) -> dict[str, Any]:
    """游戏更新后，经验资料里还没有的内容。"""
    return {"version": sbxp.version(), "items": await sbxp.known_gaps()}


# ============================================================
# 数据库管理（浏览 / 导出 / 备份 / 恢复 / 完整性 / 清理）
# ============================================================


@router.get("/db/status")
async def db_status(user=Depends(require_readonly)) -> dict[str, Any]:
    return await db_admin.status()


@router.get("/db/tables")
async def db_tables(user=Depends(require_readonly)) -> dict[str, Any]:
    items = await db_admin.list_tables()
    return {"items": items, "total": len(items)}


_PRIVATE_TABLES = {"web_users", "web_sessions", "qq_link_codes", "access_logs", "audit_logs", "ip_blocks"}


def _check_private_table(table: str, user: Any) -> None:
    if table in _PRIVATE_TABLES and user.role == "readonly":
        raise HTTPException(status_code=403, detail="这个表包含用户的 IP 等个人信息，只读账号不能查看")


@router.get("/db/tables/{table}/export")
async def db_export(
    table: str,
    format: str = "json",
    limit: int = Query(2000, ge=1, le=5000),
    user=Depends(require_readonly),
) -> Response:
    _check_private_table(table, user)
    try:
        content, filename, media_type = await db_admin.export_table(table, fmt=format, limit=limit)
    except ValueError as e:
        raise _bad(e) from e
    await _audit(user, "db.export", table, f"format={format} limit={limit}")
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/db/tables/{table}")
async def db_table_rows(
    table: str,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    order_by: str | None = None,
    order_dir: str = "desc",
    user=Depends(require_readonly),
) -> dict[str, Any]:
    _check_private_table(table, user)
    try:
        return await db_admin.table_rows(
            table, limit=limit, offset=offset, order_by=order_by, order_dir=order_dir
        )
    except ValueError as e:
        raise _bad(e) from e


class DbBackupBody(BaseModel):
    label: str = "manual"


@router.post("/db/backup")
async def db_backup(body: DbBackupBody | None = None, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        res = await db_admin.create_backup((body.label if body else None) or "manual")
    except ValueError as e:
        raise _bad(e) from e
    await _audit(user, "db.backup", res["file"], f"bytes={res['bytes']}")
    return res


@router.get("/db/backups")
async def db_backups(user=Depends(require_readonly)) -> dict[str, Any]:
    items = await db_admin.list_backups()
    return {"items": items, "total": len(items), "dir": str(db_admin.backup_dir())}


@router.get("/db/integrity")
async def db_integrity(user=Depends(require_readonly)) -> dict[str, Any]:
    try:
        return await db_admin.integrity_check()
    except ValueError as e:
        raise _bad(e) from e


@router.get("/db/backups/{filename}/integrity")
async def db_backup_integrity(filename: str, user=Depends(require_readonly)) -> dict[str, Any]:
    name = Path(filename).name
    if name != filename or not name.endswith(".db"):
        raise HTTPException(status_code=400, detail="备份文件名非法")
    path = db_admin.backup_dir() / name
    if not path.exists():
        raise HTTPException(status_code=404, detail="备份文件不存在")
    try:
        return await db_admin.integrity_check(path)
    except ValueError as e:
        raise _bad(e) from e


class DbRestoreBody(BaseModel):
    file: str
    confirm: str = ""


@router.post("/db/restore")
async def db_restore(body: DbRestoreBody, user=Depends(require_super_admin)) -> dict[str, Any]:
    try:
        res = await db_admin.restore_backup(body.file, body.confirm, username=str(user.username))
    except ValueError as e:
        raise _bad(e) from e
    await permissions.invalidate_cache()
    try:
        await app_settings.refresh_from_db()
    except Exception:  # noqa: BLE001
        pass
    try:
        await db_admin.migrate_after_restore()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"数据已恢复，但升级旧备份的表结构失败，请重新部署一次。原因：{e}") from e
    portal.invalidate()
    web_guard.invalidate_blocks()
    await web_sessions.clear_everyone()
    await _audit(user, "db.restore", body.file, f"safety_backup={res.get('safety_backup')}")
    return res


class DbCleanupBody(BaseModel):
    targets: list[str] = Field(default_factory=list)
    days: int = 30
    confirm: str = ""


@router.post("/db/cleanup")
async def db_cleanup(body: DbCleanupBody, user=Depends(require_super_admin)) -> dict[str, Any]:
    try:
        res = await db_admin.cleanup_data(
            body.targets, days=body.days, confirm=body.confirm, username=str(user.username)
        )
    except ValueError as e:
        raise _bad(e) from e
    await _audit(user, "db.cleanup", ",".join(body.targets), f"days={body.days} deleted={res.get('deleted')}")
    return res


@router.get("/db/cleanup-targets")
async def db_cleanup_targets(user=Depends(require_readonly)) -> dict[str, Any]:
    return {"items": [{"key": k, "label": v} for k, v in db_admin.CLEANUP_TARGETS.items()]}


# ============================================================
# 任务管理（IPC 队列 + Bot 运行态）
# ============================================================


@router.get("/tasks/jobs")
async def tasks_jobs(user=Depends(require_readonly)) -> dict[str, Any]:
    runtime_all = await task_control.get_runtime()
    entry = runtime_all.get("status") or {}
    status = entry.get("value") if isinstance(entry, dict) else None
    overrides = {o["job_id"]: o for o in await task_control.list_overrides()}
    jobs: list[dict[str, Any]] = []
    heartbeat: dict[str, Any] | None = None
    if isinstance(status, dict):
        ts = status.get("ts")
        age = None
        if ts:
            try:
                age = round((utcnow() - datetime.fromisoformat(str(ts))).total_seconds(), 1)
            except Exception:  # noqa: BLE001
                age = None
        heartbeat = {
            "ts": ts,
            "age_seconds": age,
            "stale": bool(age is not None and age > 60),
            "pid": status.get("pid"),
            "started_at": status.get("started_at"),
            "app_env": status.get("app_env"),
            "systemd": bool(status.get("systemd")),
            "traffic": status.get("traffic"),
            "skycrypt": status.get("skycrypt"),
        }
        for j in status.get("jobs") or []:
            if not isinstance(j, dict):
                continue
            j2 = dict(j)
            j2["core"] = j.get("id") in task_control.CORE_JOBS
            j2["override"] = overrides.get(j.get("id"))
            jobs.append(j2)
    return {
        "items": jobs,
        "heartbeat": heartbeat,
        "core_jobs": sorted(task_control.CORE_JOBS),
        "overrides": list(overrides.values()),
        "note": "任务运行在 Bot 进程；暂停/恢复/改间隔/立即执行经 SQLite 队列由 Bot 每 5 秒处理，结果见下方请求记录",
    }


class TaskActionBody(BaseModel):
    action: str
    interval: int | None = None


@router.post("/tasks/jobs/{job_id}/action")
async def task_job_action(job_id: str, body: TaskActionBody, user=Depends(require_admin)) -> dict[str, Any]:
    action = str(body.action or "").strip().lower()
    if action not in ("run", "pause", "resume", "remove", "interval"):
        raise HTTPException(status_code=400, detail="action 只能是 run / pause / resume / remove / interval")
    if job_id in task_control.CORE_JOBS and action in ("pause", "remove"):
        raise HTTPException(status_code=400, detail="核心任务（ipc_requests / bot_heartbeat）不可暂停或移除")
    payload: dict[str, Any] = {}
    if action == "interval":
        if not body.interval or int(body.interval) <= 0:
            raise HTTPException(status_code=400, detail="修改间隔必须提供正整数 interval（秒）")
        payload["interval"] = int(body.interval)
    try:
        req_id = await task_control.enqueue(
            action, job_id=job_id, payload=payload, requested_by=str(user.username)
        )
    except ValueError as e:
        raise _bad(e) from e
    await _audit(user, "task.action", job_id, f"action={action} payload={payload}")
    return {
        "ok": True,
        "queued": True,
        "request_id": req_id,
        "note": "已入队，Bot 进程约 5 秒内执行；可在请求记录查看结果",
    }


@router.get("/tasks/requests")
async def tasks_requests(limit: int = Query(50, ge=1, le=200), user=Depends(require_readonly)) -> dict[str, Any]:
    items = await task_control.list_requests(limit=limit)
    return {"items": items, "total": len(items)}


# ============================================================
# 系统管理（状态 / 缓存清理 / 服务重启）
# ============================================================


@router.get("/system/status")
async def system_status(user=Depends(require_readonly)) -> dict[str, Any]:
    runtime_all = await task_control.get_runtime()
    entry = runtime_all.get("status") or {}
    status = entry.get("value") if isinstance(entry, dict) else None
    age = None
    if isinstance(status, dict) and status.get("ts"):
        try:
            age = round((utcnow() - datetime.fromisoformat(str(status["ts"]))).total_seconds(), 1)
        except Exception:  # noqa: BLE001
            age = None
    proc = psutil.Process()
    try:
        web_rss_mb = round(proc.memory_info().rss / 1024 / 1024, 1)
    except Exception:  # noqa: BLE001
        web_rss_mb = None
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    cache = await pc.cache_stats()
    pending = None
    try:
        async with db.async_session_factory() as session:
            from sqlalchemy import func as _func

            pending = int(
                (
                    await session.execute(
                        select(_func.count(task_control.TaskRequest.id)).where(
                            task_control.TaskRequest.status == "pending"
                        )
                    )
                ).scalar()
                or 0
            )
    except Exception:  # noqa: BLE001
        pass
    return {
        "web": {
            "pid": os.getpid(),
            "systemd": bool(os.environ.get("INVOCATION_ID")),
            "rss_mb": web_rss_mb,
            "app_env": settings.app_env,
        },
        "bot": {
            "online": bool(age is not None and age <= 60),
            "heartbeat_age_seconds": age,
            "ts": (status or {}).get("ts") if isinstance(status, dict) else None,
            "pid": (status or {}).get("pid") if isinstance(status, dict) else None,
            "started_at": (status or {}).get("started_at") if isinstance(status, dict) else None,
            "systemd": bool((status or {}).get("systemd")) if isinstance(status, dict) else False,
            "traffic": (status or {}).get("traffic") if isinstance(status, dict) else None,
            "jobs_count": len((status or {}).get("jobs") or []) if isinstance(status, dict) else 0,
            "commands": (status or {}).get("commands") or [] if isinstance(status, dict) else [],
            "platforms": (status or {}).get("platforms") if isinstance(status, dict) else None,
        },
        "system": {
            "cpu_percent": await asyncio.to_thread(psutil.cpu_percent, 0.1),
            "memory_percent": mem.percent,
            "memory_used_mb": round(mem.used / 1024 / 1024, 1),
            "memory_total_mb": round(mem.total / 1024 / 1024, 1),
            "disk_percent": disk.percent,
            "disk_used_gb": round(disk.used / 1024**3, 2),
            "disk_total_gb": round(disk.total / 1024**3, 2),
            "load_avg": list(os.getloadavg()) if hasattr(os, "getloadavg") else None,
        },
        "cache": cache,
        "skycrypt": skycrypt.status(),
        "pending_task_requests": pending,
        "budget_mb_per_day": app_settings.get_current("traffic_budget_mb_per_day"),
    }


class SystemCacheClearBody(BaseModel):
    scope: str = "expired"  # expired / all / prefix
    prefix: str = ""


@router.post("/system/cache/clear")
async def system_cache_clear(body: SystemCacheClearBody, user=Depends(require_admin)) -> dict[str, Any]:
    scope = str(body.scope or "expired").lower()
    if scope == "expired":
        deleted = await pc.cleanup_expired()
    elif scope == "all":
        deleted = await pc.purge_all()
    elif scope == "prefix":
        prefix = str(body.prefix or "").strip()
        if len(prefix) < 2:
            raise HTTPException(status_code=400, detail="按前缀清理需提供至少 2 个字符的前缀（如 skyblock:）")
        deleted = await pc.purge_prefix(prefix)
    else:
        raise HTTPException(status_code=400, detail="scope 只能是 expired / all / prefix")
    await _audit(user, "system.cache_clear", scope, f"prefix={body.prefix[:60]} deleted={deleted}")
    return {"ok": True, "scope": scope, "prefix": body.prefix if scope == "prefix" else "", "deleted": deleted}


class SystemRestartBody(BaseModel):
    service: str = "bot"


@router.post("/system/restart")
async def system_restart(body: SystemRestartBody, user=Depends(require_super_admin)) -> dict[str, Any]:
    service = str(body.service or "").lower()
    if service == "bot":
        try:
            req_id = await task_control.enqueue("restart_bot", requested_by=str(user.username))
        except ValueError as e:
            raise _bad(e) from e
        await _audit(user, "system.restart", "bot", f"request_id={req_id}")
        return {
            "ok": True,
            "queued": True,
            "request_id": req_id,
            "note": "请求已入队；Bot 在 systemd 环境下约 5 秒内退出并由 systemd 自动重启（非 systemd 环境会拒绝）",
        }
    if service == "web":
        if not os.environ.get("INVOCATION_ID"):
            raise HTTPException(status_code=400, detail="Web 非 systemd 服务环境（缺少 INVOCATION_ID），拒绝重启")
        await _audit(user, "system.restart", "web", "scheduled")
        loop = asyncio.get_running_loop()
        loop.call_later(2.0, os._exit, 1)
        return {"ok": True, "restarting": True, "note": "Web 服务将在 2 秒后退出并由 systemd 自动重启，请稍后刷新页面"}
    raise HTTPException(status_code=400, detail="service 只能是 bot / web")

# ============================================================
# 管理员账号管理（超级管理员）
# ============================================================


class AccountCreateBody(BaseModel):
    username: str
    password: str
    role: str = "admin"
    is_active: bool = True


class AccountPatchBody(BaseModel):
    username: str | None = None
    password: str | None = None
    role: str | None = None
    is_active: bool | None = None


@router.get("/accounts")
async def list_accounts(user=Depends(require_super_admin)) -> dict[str, Any]:
    items = await account_svc.list_accounts()
    for it in items:
        it["is_self"] = bool(it["id"] == user.id)
    return {"items": items, "roles": account_svc.ROLES, "self_id": user.id}


@router.post("/accounts")
async def create_account(body: AccountCreateBody, user=Depends(require_super_admin)) -> dict[str, Any]:
    try:
        res = await account_svc.create_account(
            body.username, body.password, body.role, body.is_active
        )
    except ValueError as e:
        raise _bad(e) from e
    await _audit(user, "account.create", res["username"], f"role={res['role']} active={res['is_active']}")
    return res


@router.patch("/accounts/{account_id}")
async def patch_account(account_id: int, body: AccountPatchBody, user=Depends(require_super_admin)) -> dict[str, Any]:
    fields = body.model_dump(exclude_none=True)
    if not fields:
        raise HTTPException(status_code=400, detail="没有需要修改的字段")
    changed_pw = "password" in fields
    try:
        res = await account_svc.update_account(
            account_id,
            username=fields.get("username"),
            password=fields.get("password"),
            role=fields.get("role"),
            is_active=fields.get("is_active"),
            self_id=user.id,
        )
    except ValueError as e:
        raise _bad(e) from e
    if res is None:
        raise HTTPException(status_code=404, detail="管理员账号不存在")
    detail_fields = {k: v for k, v in fields.items() if k != "password"}
    if changed_pw:
        detail_fields["password"] = "***"
    await _audit(user, "account.patch", str(account_id), str(detail_fields)[:300])
    return res


@router.delete("/accounts/{account_id}")
async def delete_account(account_id: int, user=Depends(require_super_admin)) -> dict[str, Any]:
    try:
        ok = await account_svc.delete_account(account_id, self_id=user.id)
    except ValueError as e:
        raise _bad(e) from e
    if not ok:
        raise HTTPException(status_code=404, detail="管理员账号不存在")
    await _audit(user, "account.delete", str(account_id))
    return {"ok": True}

# ============================================================
# 通用指令管理（所有查询指令、子指令、同义别名的控制台编辑）
# ============================================================


class CommandConfigBody(BaseModel):
    name: str | None = None
    aliases: Any = None
    enabled: bool | None = None
    feature: str | None = None
    summary: str | None = None
    details: Any = None
    examples: Any = None
    subcommands: Any = None


@router.get("/commands")
async def list_command_configs(user=Depends(require_readonly)) -> dict[str, Any]:
    items = await command_registry.list_commands_decorated(fresh=True)
    custom = await custom_commands.list_commands()
    return {
        "items": items,
        "total": len(items),
        "categories": command_registry.CATEGORY_META,
        "permissions": command_registry.PERMISSION_LABELS,
        "features": permissions.FEATURES,
        "custom": custom,
        "notation": {"items": command_registry.NOTATION, "tip": command_registry.NOTATION_TIP},
    }


@router.put("/commands/{key}")
async def save_command_config(key: str, body: CommandConfigBody, user=Depends(require_admin)) -> dict[str, Any]:
    payload = body.model_dump(exclude_none=True)
    try:
        res = await command_registry.save_command(key, payload, username=str(user.username))
    except ValueError as e:
        raise _bad(e) from e
    await _audit(
        user,
        "command.update",
        key,
        f"name={res.get('name')} aliases={res.get('aliases')} enabled={res.get('enabled')}",
    )
    return res


@router.delete("/commands/{key}")
async def reset_command_config(key: str, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        res = await command_registry.reset_command(key, username=str(user.username))
    except ValueError as e:
        raise _bad(e) from e
    await _audit(user, "command.reset", key)
    return res


class CommandRoutePreviewBody(BaseModel):
    text: str


@router.post("/commands/route-preview")
async def preview_command_route(body: CommandRoutePreviewBody, user=Depends(require_readonly)) -> dict[str, Any]:
    return await command_registry.preview_route(body.text)

# ============================================================
# 通用输出模板管理（所有指令输出文本自定义）
# ============================================================


class OutputTemplateBody(BaseModel):
    content: str


class OutputPreviewBody(BaseModel):
    key: str
    content: str


@router.get("/outputs")
async def list_output_templates(user=Depends(require_readonly)) -> dict[str, Any]:
    from app.renderer.cards import CARDS

    data = await output_system.list_templates()
    for item in data["items"]:
        item["has_card"] = item["key"] in CARDS
    return {**data, "cards_enabled": bool(settings.reply_as_card)}


@router.get("/cards")
async def list_cards(user=Depends(require_readonly)) -> dict[str, Any]:
    """「卡片外观」页面：全部卡片和可以选的字体。"""
    from app.renderer import assets, pack, theme
    from app.renderer.cards import CARDS

    icon_count, icon_missing = await asyncio.to_thread(assets.status)
    return {
        "icon_count": icon_count,
        "icon_missing": icon_missing,
        "styled": await asyncio.to_thread(assets.styled),
        "pack": await asyncio.to_thread(pack.info),
        "pack_max": pack.MAX_BYTES,
        "enabled": bool(settings.reply_as_card),
        "icons": bool(settings.card_item_icons),
        "compress": bool(settings.card_compress),
        "font": settings.card_font if settings.card_font in theme.themes() else theme.DEFAULT,
        "fonts": theme.choices(),
        "cards": [{"key": k, "label": output_system.DEF_MAP[k]["label"]} for k in CARDS],
    }


@router.post("/cards/pack")
async def upload_pack(request: Request, part: int = 0, user=Depends(require_super_admin)) -> dict[str, Any]:
    """上传自己的资源包。文件切成小段依次送来，内容就是那一段；最后再调用 /cards/pack/finish。"""
    from app.renderer import pack

    if part < 0:
        raise HTTPException(status_code=400, detail="参数错误")
    data = await request.body()
    if not data or len(data) > 1024 * 1024:
        raise HTTPException(status_code=413, detail="每一段要小于 1 MB")
    try:
        return {"size": await asyncio.to_thread(pack.upload, part, data)}
    except ValueError as e:
        raise _bad(e) from e


@router.post("/cards/pack/finish")
async def finish_pack(size: int, user=Depends(require_super_admin)) -> dict[str, Any]:
    from app.renderer import pack

    try:
        items = await asyncio.to_thread(pack.finish, size)
    except ValueError as e:
        raise _bad(e) from e
    await _audit(user, "cards.pack_upload", "resourcepack", f"{size // 1024} KB，{items} 个物品")
    return {"items": items}


@router.delete("/cards/pack")
async def delete_pack(user=Depends(require_super_admin)) -> dict[str, Any]:
    from app.renderer import pack

    removed = await asyncio.to_thread(pack.remove)
    if removed:
        await _audit(user, "cards.pack_delete", "resourcepack", "")
    return {"removed": removed}


@router.get("/names")
async def list_names(user=Depends(require_readonly)) -> dict[str, Any]:
    """「名称」页面：机器人用到的全部名称，和改过的名称。保存时写入设置 card_words。"""
    from app.services import names

    return await asyncio.to_thread(names.catalog)


class AliasBody(BaseModel):
    name: str = Field(max_length=100)
    aliases: str = Field(max_length=500)


@router.get("/item-aliases")
async def list_item_aliases(user=Depends(require_readonly)) -> dict[str, Any]:
    """「物品别名」页面。整份修改时写入设置 item_aliases。"""
    from app.services import alias_admin

    items = await alias_admin.listing()
    return {"items": items, "text": settings.item_aliases}


@router.get("/item-aliases/suggest")
async def suggest_items(q: str = Query("", max_length=100), user=Depends(require_readonly)) -> dict[str, Any]:
    from app.services import alias_admin

    return {"names": await alias_admin.suggest(q)}


@router.post("/item-aliases")
async def add_item_alias(body: AliasBody, user=Depends(require_admin)) -> dict[str, Any]:
    from app.services import alias_admin, item_aliases

    new = item_aliases.split(body.aliases)
    if not body.name.strip() or not new:
        raise HTTPException(status_code=400, detail="请填写物品名和别名")
    name, similar = await alias_admin.resolve(body.name)
    if not name:
        raise HTTPException(status_code=400, detail=f"不能确定是哪个物品：{'、'.join(similar[:5])}" if similar else "没有找到这个物品，请使用英文名")
    try:
        aliases = await alias_admin.add(name, new, str(user.username))
    except ValueError as e:
        raise _bad(e) from e
    await _audit(user, "alias.add", name, "、".join(new))
    return {"name": name, "aliases": aliases}


@router.delete("/item-aliases")
async def remove_item_alias(alias: str = Query(max_length=100), user=Depends(require_admin)) -> dict[str, Any]:
    from app.services import alias_admin

    left = await alias_admin.remove(alias, str(user.username))
    if left is None:
        raise HTTPException(status_code=404, detail="这个别名已经删除")
    await _audit(user, "alias.delete", left[0], alias)
    return {"name": left[0], "aliases": left[1]}


@router.get("/sensitive")
async def list_sensitive(user=Depends(require_readonly)) -> dict[str, Any]:
    """「敏感内容」页面。保存时写入设置 sensitive_words。"""
    return {"enabled": settings.sensitive_enabled, "words": settings.sensitive_words}


class SensitiveTest(BaseModel):
    text: str = Field(max_length=2000)


@router.post("/sensitive/test")
async def test_sensitive(body: SensitiveTest, user=Depends(require_readonly)) -> dict[str, Any]:
    from app.core import safety

    return {"text": safety.clean(body.text)}


@router.get("/cards/{key}.png")
async def card_preview(key: str, font: str | None = None, compress: bool = False, user=Depends(require_readonly)) -> Response:
    """用示例数据生成的卡片，供「卡片外观」和「回复文案」预览。"""
    from app.renderer import assets, cards, engine, sample

    if key not in cards.CARDS:
        raise HTTPException(status_code=404, detail="这条回复没有卡片")
    card = cards.build(key, sample.context(key, output_system.sample_context(key)))
    card, ready = sample.prepare(card, await assets.icons(engine.needs(card)[0]))
    png = await cards.draw_async(card, ready, font, compress=compress)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.post("/outputs/preview")
async def preview_output_template(body: OutputPreviewBody, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        return await output_system.preview_template(body.key, body.content)
    except ValueError as e:
        raise _bad(e) from e


@router.post("/outputs/reset-all")
async def reset_all_output_templates(user=Depends(require_admin)) -> dict[str, Any]:
    res = await output_system.reset_all(username=str(user.username))
    await _audit(user, "output_template.reset_all", "all", f"deleted={res.get('deleted')}")
    return res


@router.put("/outputs/{key}")
async def save_output_template(key: str, body: OutputTemplateBody, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        res = await output_system.save_template(key, body.content, username=str(user.username))
    except ValueError as e:
        raise _bad(e) from e
    await _audit(user, "output_template.save", key, f"length={len(body.content)}")
    return res


@router.delete("/outputs/{key}")
async def reset_output_template(key: str, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        res = await output_system.reset_template(key, username=str(user.username))
    except ValueError as e:
        raise _bad(e) from e
    await _audit(user, "output_template.reset", key)
    return res


# ============================================================
# 市长与选举推送管理
# ============================================================


@router.get("/mayor/overview")
async def mayor_overview(user=Depends(require_readonly)) -> dict[str, Any]:
    subscriptions = await mayor_svc.list_subscriptions()
    special_ctx = mayor_svc.special_context(count=4)
    base: dict[str, Any] = {
        "ok": False,
        "error": "",
        "calendar_text": special_ctx["calendar_text"],
        "specials": special_ctx["specials"],
        "subscriptions": subscriptions,
        "global_enabled": bool(settings.mayor_notify_enabled),
        "poll_interval": int(settings.mayor_poll_interval or 0),
        "mayor": None,
        "candidates": [],
        "total_votes_text": "0",
        "election_year": None,
        "election_status_text": "",
        "term_end_text": "",
        "updated_at_text": "",
        "next_special": special_ctx["specials"][0] if special_ctx["specials"] else None,
        "push_preview": "",
    }
    try:
        data = await mayor_svc.get_election()
        ctx = mayor_svc._mayor_ctx(data, utcnow())
        base.update(
            {
                "ok": True,
                "mayor": {
                    "name": ctx["mayor_name"],
                    "key": ctx["mayor_key"],
                    "elected_year": ctx["elected_year"],
                    "perks": ctx["perks"],
                    "minister": ctx["minister"],
                },
                "candidates": ctx["candidates"],
                "total_votes_text": ctx["total_votes_text"],
                "election_year": ctx["election_year"],
                "election_status_text": ctx["election_status_text"],
                "term_end_text": ctx["term_end_text"],
                "updated_at_text": ctx["updated_at_text"],
                "next_special": ctx["next_special"],
                "push_preview": await mayor_svc.render_push_text(data),
            }
        )
    except Exception as e:  # noqa: BLE001
        base["error"] = str(e)
    try:
        state = await mayor_svc._get_state()
        base["last_state"] = {
            "result_key": state.get("result_key"),
            "mayor_name": state.get("mayor_name"),
            "election_year": state.get("election_year"),
            "updated_at": state.get("updated_at"),
            "last_notified_event": state.get("last_notified_event"),
        }
    except Exception:  # noqa: BLE001
        base["last_state"] = None
    return base


class MayorSubBody(BaseModel):
    target_type: str = "group"
    target_id: str
    is_enabled: bool = True
    note: str = ""


class MayorSubPatch(BaseModel):
    is_enabled: bool


@router.get("/mayor/subscriptions")
async def mayor_subscriptions(user=Depends(require_readonly)) -> dict[str, Any]:
    items = await mayor_svc.list_subscriptions()
    return {
        "items": items,
        "total": len(items),
        "enabled": sum(1 for x in items if x["is_enabled"]),
        "global_enabled": bool(settings.mayor_notify_enabled),
        "poll_interval": int(settings.mayor_poll_interval or 0),
    }


@router.post("/mayor/subscriptions")
async def add_mayor_subscription(body: MayorSubBody, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        res = await mayor_svc.set_subscription(
            body.target_type,
            body.target_id,
            body.is_enabled,
            source="admin",
            note=body.note or f"由 {user.username} 添加",
        )
    except ValueError as e:
        raise _bad(e) from e
    await _audit(
        user, "mayor.subscription.save", f"{res['target_type']}:{res['target_id']}", f"enabled={res['is_enabled']}"
    )
    return res


@router.patch("/mayor/subscriptions/{sub_id}")
async def patch_mayor_subscription(sub_id: int, body: MayorSubPatch, user=Depends(require_admin)) -> dict[str, Any]:
    res = await mayor_svc.toggle_subscription(sub_id, body.is_enabled)
    if res is None:
        raise HTTPException(status_code=404, detail="订阅目标不存在")
    await _audit(user, "mayor.subscription.toggle", str(sub_id), f"enabled={body.is_enabled}")
    return res


@router.delete("/mayor/subscriptions/{sub_id}")
async def delete_mayor_subscription(sub_id: int, user=Depends(require_admin)) -> dict[str, Any]:
    if not await mayor_svc.delete_subscription_by_id(sub_id):
        raise HTTPException(status_code=404, detail="订阅目标不存在")
    await _audit(user, "mayor.subscription.delete", str(sub_id))
    return {"ok": True}


@router.post("/mayor/notify-test")
async def mayor_notify_test(sub_id: int | None = None, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        res = await mayor_svc.enqueue_current_push(sub_id)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"生成/入队失败：{e}") from e
    return await _pushed(user, "mayor.notify_test", f"#{sub_id}" if sub_id else "全部目标", res)

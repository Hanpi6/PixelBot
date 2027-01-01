"""价格监控引擎（Bazaar / AH）。

- 规则与推送目标永久保存于 SQLite（monitor_rules / monitor_targets）
- 触发历史（monitor_events）、冷却（cooldown）、事件 ID 去重（NotificationLog）
- 后台定时检查：run_due_checks()，受流量预算与最小刷新间隔约束
- 通知统一走 app.services.notifications.notifier（支持私聊/多群，失败重试）
"""

from __future__ import annotations

from datetime import datetime

import json
from typing import Any, Awaitable, Callable

import structlog
from sqlalchemy import delete, select

import app.database as db
from app.core.config.settings import settings
from app.core.exceptions import APINotFoundError
from app.core.http_client import http_manager
from app.core.timeutil import fmt_time, utcnow
from app.database.models_business import MonitorEvent, MonitorRule, MonitorTarget
from app.services import auction as auction_svc
from app.services import bazaar as bazaar_svc
from app.services import item_aliases
from app.services.notifications import notifier

logger = structlog.get_logger("monitoring")

MONITOR_TYPES = ("bazaar", "ah")
CONDITIONS = ("above", "below", "range")
TARGET_TYPES = ("private", "group")
MAX_SECONDS = 30 * 86400  # 检查间隔和冷却最长 30 天
DEFAULT_COOLDOWN = 3600

BAZAAR_METRICS: dict[str, str] = {
    "sell_price": "立即卖出价",
    "buy_price": "立即买入价",
    "buy_orders": "卖单数量",
    "sell_orders": "买单数量",
    "buy_volume": "买入成交量",
    "sell_volume": "卖出成交量",
    "weekly_volume": "周成交量",
    "change_pct": "24h 涨跌幅(%)",
}


def _fmt_num(v: float | None) -> str:
    if v is None:
        return "未知"
    n = float(v)
    if abs(n) >= 1_000_000_000:
        return f"{n / 1_000_000_000:.2f}B"
    if abs(n) >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if abs(n) >= 1_000:
        return f"{n / 1_000:.2f}K"
    if abs(n) >= 1:
        return f"{n:,.2f}"
    return f"{n:.4f}"


def _row_to_dict(r: MonitorRule) -> dict[str, Any]:
    return {
        "id": r.id,
        "monitor_type": r.monitor_type,
        "item_id": r.item_id,
        "item_name": r.item_name,
        "condition": r.condition,
        "threshold": r.threshold,
        "threshold_max": r.threshold_max,
        "extra_filters": r.extra_filters,
        "is_paused": r.is_paused,
        "check_interval": r.check_interval,
        "cooldown": r.cooldown,
        "last_triggered_at": r.last_triggered_at,
        "owner_qq": r.owner_qq,
        "note": r.note,
        "last_checked_at": r.last_checked_at,
        "last_value": r.last_value,
        "last_status": r.last_status,
        "last_error": r.last_error,
        "fail_count": r.fail_count,
        "trigger_count": r.trigger_count,
        "created_at": r.created_at,
    }


def parse_filters(raw: str | dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def evaluate_condition(
    value: float | None,
    condition: str,
    threshold: float,
    threshold_max: float | None = None,
) -> bool:
    """纯函数：价格条件判断。value 为 None 时永不触发。"""
    if value is None:
        return False
    try:
        v = float(value)
        t = float(threshold)
    except (TypeError, ValueError):
        return False
    if condition == "above":
        return v > t
    if condition == "below":
        return v < t
    if condition == "range":
        if threshold_max is None:
            return False
        try:
            hi = float(threshold_max)
        except (TypeError, ValueError):
            return False
        return t <= v <= hi
    return False


async def test_push(rule_id: int) -> dict[str, Any] | None:
    """推送测试：用最近一次的价格生成提醒，发给这个监控的所有目标。不计入冷却。"""
    rule = await get_rule(rule_id)
    if rule is None:
        return None
    value = rule["last_value"] if rule.get("last_value") is not None else rule["threshold"]
    text = await _build_message(rule, float(value), rule.get("item_name") or rule["item_id"], utcnow())
    return await notifier.enqueue_test(f"monitor:{rule_id}", await list_targets(rule_id), text)


def describe_condition(condition: str, threshold: float, threshold_max: float | None) -> str:
    if condition == "above":
        return f"高于 {_fmt_num(threshold)}"
    if condition == "below":
        return f"低于 {_fmt_num(threshold)}"
    return f"在 {_fmt_num(threshold)} 到 {_fmt_num(threshold_max) if threshold_max is not None else '?'} 之间"


def describe_rule(rule: dict[str, Any]) -> str:
    return describe_condition(rule["condition"], rule["threshold"], rule.get("threshold_max"))


# ============================================================
# CRUD
# ============================================================


async def create_rule(
    monitor_type: str,
    item_id: str,
    condition: str,
    threshold: float,
    threshold_max: float | None = None,
    *,
    item_name: str = "",
    extra_filters: dict[str, Any] | None = None,
    check_interval: int | None = None,
    cooldown: int | None = None,
    owner_qq: str = "",
    note: str = "",
    targets: list[tuple[str, str]] | None = None,
) -> int:
    """创建监控规则及推送目标，返回规则 ID。"""
    mtype = monitor_type.strip().lower()
    if mtype not in MONITOR_TYPES:
        raise ValueError(f"不支持的监控类型：{monitor_type}（仅支持 bazaar / ah）")
    cond = condition.strip().lower()
    if cond not in CONDITIONS:
        raise ValueError(f"不支持的条件：{condition}（仅支持 above / below / range）")
    if not item_id or not str(item_id).strip():
        raise ValueError("item_id 不能为空")
    if cond == "range":
        if threshold_max is None:
            raise ValueError("range 条件必须提供 threshold_max")
        if float(threshold_max) < float(threshold):
            raise ValueError("threshold_max 必须大于等于 threshold")
    interval = int(check_interval or default_interval(mtype))
    if interval < 60:
        raise ValueError("check_interval 不能小于 60 秒")
    cd = int(cooldown or DEFAULT_COOLDOWN)
    if cd < 60:
        raise ValueError("cooldown 不能小于 60 秒")
    if max(interval, cd) > MAX_SECONDS:
        raise ValueError("间隔和冷却不能超过 30 天")

    async with db.async_session_factory() as session:
        rule = MonitorRule(
            monitor_type=mtype,
            item_id=item_aliases.real(str(item_id).strip()),
            item_name=item_name or "",
            condition=cond,
            threshold=float(threshold),
            threshold_max=float(threshold_max) if threshold_max is not None else None,
            extra_filters=json.dumps(extra_filters or {}, ensure_ascii=False),
            is_paused=False,
            check_interval=interval,
            cooldown=cd,
            owner_qq=str(owner_qq or ""),
            note=note or "",
        )
        session.add(rule)
        await session.flush()
        for ttype, tid in targets or []:
            if ttype not in TARGET_TYPES:
                raise ValueError(f"不支持的推送目标类型：{ttype}")
            session.add(MonitorTarget(rule_id=rule.id, target_type=ttype, target_id=str(tid)))
        await session.commit()
        return int(rule.id)


async def get_rule(rule_id: int) -> dict[str, Any] | None:
    async with db.async_session_factory() as session:
        r = await session.get(MonitorRule, rule_id)
        return _row_to_dict(r) if r is not None else None


async def list_rules(
    owner_qq: str | None = None, include_paused: bool = True
) -> list[dict[str, Any]]:
    async with db.async_session_factory() as session:
        stmt = select(MonitorRule).order_by(MonitorRule.id.asc())
        if owner_qq:
            stmt = stmt.where(MonitorRule.owner_qq == str(owner_qq))
        if not include_paused:
            stmt = stmt.where(MonitorRule.is_paused.is_(False))
        rows = (await session.execute(stmt)).scalars().all()
        return [_row_to_dict(r) for r in rows]


async def list_targets(rule_id: int) -> list[dict[str, Any]]:
    async with db.async_session_factory() as session:
        rows = (
            await session.execute(
                select(MonitorTarget)
                .where(MonitorTarget.rule_id == rule_id)
                .order_by(MonitorTarget.id.asc())
            )
        ).scalars().all()
        return [
            {"id": t.id, "target_type": t.target_type, "target_id": t.target_id} for t in rows
        ]


def default_interval(monitor_type: str) -> int:
    return 1800 if monitor_type == "ah" else max(900, settings.bazaar_monitor_min_interval)


async def update_rule(rule_id: int, **fields: Any) -> bool:
    allowed = {
        "item_id",
        "item_name",
        "condition",
        "threshold",
        "threshold_max",
        "extra_filters",
        "check_interval",
        "cooldown",
        "is_paused",
        "note",
    }
    async with db.async_session_factory() as session:
        rule = await session.get(MonitorRule, rule_id)
        if rule is None:
            return False
        cond = fields.get("condition", rule.condition)
        if cond not in CONDITIONS:
            raise ValueError(f"不支持的条件：{cond}")
        tmax = fields.get("threshold_max", rule.threshold_max)
        thr = fields.get("threshold", rule.threshold)
        if cond == "range":
            if tmax is None or float(tmax) < float(thr):
                raise ValueError("range 条件需要 threshold_max >= threshold")
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == "extra_filters":
                v = json.dumps(v or {}, ensure_ascii=False)
            elif k in ("threshold", "threshold_max") and v is not None:
                v = float(v)
            elif k in ("check_interval", "cooldown"):  # 空值是恢复默认
                v = int(v or (DEFAULT_COOLDOWN if k == "cooldown" else default_interval(rule.monitor_type)))
                if not 60 <= v <= MAX_SECONDS:
                    raise ValueError("间隔/冷却要在 60 秒到 30 天之间")
            setattr(rule, k, v)
        await session.commit()
        return True


async def set_paused(rule_id: int, paused: bool) -> bool:
    return await update_rule(rule_id, is_paused=bool(paused))


async def delete_rule(rule_id: int) -> bool:
    async with db.async_session_factory() as session:
        rule = await session.get(MonitorRule, rule_id)
        if rule is None:
            return False
        await session.execute(delete(MonitorTarget).where(MonitorTarget.rule_id == rule_id))
        await session.execute(delete(MonitorEvent).where(MonitorEvent.rule_id == rule_id))
        await session.delete(rule)
        await session.commit()
        return True


async def add_target(rule_id: int, target_type: str, target_id: str) -> bool:
    if target_type not in TARGET_TYPES:
        raise ValueError(f"不支持的推送目标类型：{target_type}")
    async with db.async_session_factory() as session:
        rule = await session.get(MonitorRule, rule_id)
        if rule is None:
            return False
        existing = (
            await session.execute(
                select(MonitorTarget).where(
                    MonitorTarget.rule_id == rule_id,
                    MonitorTarget.target_type == target_type,
                    MonitorTarget.target_id == str(target_id),
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return False
        session.add(MonitorTarget(rule_id=rule_id, target_type=target_type, target_id=str(target_id)))
        await session.commit()
        return True


async def remove_target(rule_id: int, target_type: str, target_id: str) -> bool:
    async with db.async_session_factory() as session:
        res = await session.execute(
            delete(MonitorTarget).where(
                MonitorTarget.rule_id == rule_id,
                MonitorTarget.target_type == target_type,
                MonitorTarget.target_id == str(target_id),
            )
        )
        await session.commit()
        return bool(res.rowcount)


async def get_events(rule_id: int | None = None, limit: int = 50) -> list[dict[str, Any]]:
    try:
        async with db.async_session_factory() as session:
            stmt = select(MonitorEvent).order_by(MonitorEvent.checked_at.desc()).limit(limit)
            if rule_id is not None:
                stmt = stmt.where(MonitorEvent.rule_id == rule_id)
            rows = (await session.execute(stmt)).scalars().all()
            return [
                {
                    "id": r.id,
                    "rule_id": r.rule_id,
                    "checked_at": r.checked_at,
                    "value": r.value,
                    "triggered": r.triggered,
                    "notified": r.notified,
                    "status": r.status,
                    "message": r.message,
                }
                for r in rows
            ]
    except Exception as e:  # noqa: BLE001
        logger.warning("monitor_events_query_failed", error=repr(e))
        return []


# ============================================================
# 取值
# ============================================================


async def fetch_ah_value(rule: dict[str, Any]) -> tuple[float | None, dict[str, Any]]:
    """AH 规则：搜索最低 BIN。"""
    filters = parse_filters(rule.get("extra_filters"))
    query = rule["item_id"]
    results, meta = await auction_svc.search_item(
        query,
        max_pages=int(filters["max_pages"]) if filters.get("max_pages") else None,
        scan_pages=settings.ah_monitor_max_pages,
        stars=filters.get("stars"),
        reforge=filters.get("reforge"),
        enchant=filters.get("enchant"),
        min_price=filters.get("min_price"),
        max_price=filters.get("max_price"),
        limit=1,
    )
    if not results:
        return None, {"status": "no_data", "detail": "AH 未找到匹配的 BIN 物品", **meta}
    lowest = results[0]
    return float(lowest["price"]), {
        "status": "ok",
        "item_name": lowest.get("item_name"),
        "auction_uuid": lowest.get("uuid"),
        "remaining_seconds": lowest.get("remaining_seconds"),
        **meta,
    }


async def fetch_bazaar_value(rule: dict[str, Any]) -> tuple[float | None, dict[str, Any]]:
    """Bazaar 规则：按指标取值（价格 / 订单量 / 成交量 / 24h 涨跌幅）。"""
    filters = parse_filters(rule.get("extra_filters"))
    metric = str(filters.get("metric") or "sell_price")
    if metric not in BAZAAR_METRICS:
        raise ValueError(f"不支持的 Bazaar 指标：{metric}")
    data = await bazaar_svc.get_bazaar_all()
    products = data.get("products") or {}
    pid = await bazaar_svc.resolve_product_id(rule["item_id"], products)
    if pid is None:
        raise APINotFoundError(f"Bazaar 中找不到商品：{rule['item_id']}")
    info = bazaar_svc.analyze_product(products[pid])
    meta: dict[str, Any] = {
        "product_id": pid,
        "metric": metric,
        "last_updated": data.get("last_updated"),
    }
    if metric == "weekly_volume":
        value = (info.get("buy_moving_week") or 0) + (info.get("sell_moving_week") or 0)
        return float(value), meta
    if metric == "change_pct":
        hist = await bazaar_svc.get_product_history(pid, limit=500)
        cur = info.get("sell_price")
        if cur is None or not hist:
            return None, {**meta, "status": "no_history", "detail": "暂无历史采样，无法计算涨跌幅"}
        now = utcnow()
        ref = None
        for h in hist:
            ts = h.get("sampled_at")
            if ts is not None and (now - ts).total_seconds() >= 86400:
                ref = h
            else:
                break
        if ref is None:
            ref = hist[0]
        prev = ref.get("sell_price")
        if not prev:
            return None, {**meta, "status": "no_history", "detail": "历史价格缺失"}
        return (float(cur) - float(prev)) / float(prev) * 100.0, {**meta, "status": "ok"}
    value = info.get(metric)
    if value is None:
        return None, {**meta, "detail": "现在没有挂单，没有价格"}
    return float(value), {**meta, "status": "ok"}


async def _build_message(
    rule: dict[str, Any],
    value: float,
    item_label: str,
    now: Any,
) -> str:
    cond_text = describe_rule(rule)
    filters = parse_filters(rule.get("extra_filters"))
    from app.services import output_system as out

    if rule["monitor_type"] == "bazaar":
        metric = str(filters.get("metric") or "sell_price")
        metric_label = BAZAAR_METRICS.get(metric, metric)
        return await out.render(
            "monitor.bazaar_push",
            id=rule["id"],
            item_label=item_label,
            item_id=rule["item_id"],
            metric_label=metric_label,
            value_text=_fmt_num(value),
            condition_text=cond_text,
            time_text=fmt_time(now),
        )
    return await out.render(
        "monitor.ah_push",
        id=rule["id"],
        item_label=item_label,
        value_text=_fmt_num(value),
        condition_text=cond_text,
        time_text=fmt_time(now),
    )


ValueProvider = Callable[[dict[str, Any]], Awaitable[tuple[float | None, dict[str, Any]]]]


async def check_rule(
    rule_id: int,
    *,
    manual: bool = False,
    value_provider: ValueProvider | None = None,
    now: Any = None,
) -> dict[str, Any]:
    """执行一次监控检查（供调度器 / 手动检查调用）。"""
    rule = await get_rule(rule_id)
    if rule is None:
        raise ValueError(f"监控规则 #{rule_id} 不存在")
    if rule["is_paused"] and not manual:
        return {"rule_id": rule_id, "status": "paused", "triggered": False, "value": None}

    now = now or utcnow()
    meta: dict[str, Any] = {}
    value: float | None = None
    try:
        provider = value_provider
        if provider is None:
            provider = fetch_bazaar_value if rule["monitor_type"] == "bazaar" else fetch_ah_value
        value, meta = await provider(rule)
    except Exception as e:  # noqa: BLE001
        err = str(e)
        async with db.async_session_factory() as session:
            row = await session.get(MonitorRule, rule_id)
            if row is not None:
                row.last_checked_at = now
                row.last_status = "error"
                row.last_error = err[:500]
                row.fail_count = int(row.fail_count or 0) + 1
            session.add(
                MonitorEvent(
                    rule_id=rule_id,
                    checked_at=now,
                    value=None,
                    triggered=False,
                    notified=False,
                    status="error",
                    message=err[:500],
                )
            )
            await session.commit()
        logger.warning("monitor_check_failed", rule_id=rule_id, error=err)
        return {"rule_id": rule_id, "status": "error", "error": err, "triggered": False, "value": None}

    meta = meta or {}
    triggered = value is not None and evaluate_condition(
        value, rule["condition"], rule["threshold"], rule.get("threshold_max")
    )

    # 冷却判断
    cooldown_ok = True
    last_trig = rule.get("last_triggered_at")
    if triggered and last_trig is not None and not manual:
        if 0 <= (now - last_trig).total_seconds() < int(rule["cooldown"]):
            cooldown_ok = False

    item_label = meta.get("item_name") or rule.get("item_name") or rule["item_id"]
    message = await _build_message(rule, float(value), item_label, now) if triggered else ""
    notified_count = 0
    should_trigger = triggered and cooldown_ok
    if should_trigger and not meta.get("dry_run"):
        targets = await list_targets(rule_id)
        bucket = int((now - datetime(1970, 1, 1)).total_seconds() // max(60, int(rule["cooldown"])))
        # 删除后编号会重复使用，加上创建时间才不会被当成已经发过
        event_id = f"monitor:{rule['monitor_type']}:{rule_id}:{int(rule['created_at'].timestamp())}:{bucket}"
        for t in targets:
            ok = await notifier.send(event_id, t["target_type"], t["target_id"], message)
            if ok:
                notified_count += 1

    if triggered and not cooldown_ok:
        status = "cooldown"
    elif should_trigger:
        status = "triggered"
    elif value is None:
        status = "no_data"
    else:
        status = "ok"

    async with db.async_session_factory() as session:
        row = await session.get(MonitorRule, rule_id)
        if row is not None:
            row.last_checked_at = now
            row.last_value = float(value) if value is not None else None
            row.last_status = status
            row.last_error = str(meta.get("detail") or "") if value is None else ""
            row.fail_count = 0 if value is not None else int(row.fail_count or 0) + 1
            if should_trigger and not meta.get("dry_run"):
                row.last_triggered_at = now
                row.trigger_count = int(row.trigger_count or 0) + 1
        session.add(
            MonitorEvent(
                rule_id=rule_id,
                checked_at=now,
                value=float(value) if value is not None else None,
                triggered=bool(should_trigger),
                notified=notified_count > 0,
                status=status,
                message=(message or str(meta.get("detail") or ""))[:1000],
            )
        )
        await session.commit()

    return {
        "rule_id": rule_id,
        "status": status,
        "value": float(value) if value is not None else None,
        "triggered": bool(should_trigger),
        "suppressed_by_cooldown": bool(triggered and not cooldown_ok),
        "notified": notified_count,
        "message": message,
        "meta": meta,
    }


async def run_due_checks() -> dict[str, Any]:
    """调度器入口：检查所有到期规则（受流量预算约束）。"""
    if http_manager.budget_exceeded():
        logger.warning("monitor_tick_skipped_budget", snapshot=http_manager.traffic_snapshot())
        return {"skipped": True, "reason": "budget_exceeded", "checked": 0}

    rules = await list_rules(include_paused=False)
    now = utcnow()
    checked = 0
    triggered = 0
    for rule in rules:
        interval = int(rule["check_interval"] or 900)
        if rule["monitor_type"] == "bazaar":
            interval = max(interval, settings.bazaar_monitor_min_interval)
        elif rule["monitor_type"] == "ah":
            interval = max(interval, settings.ah_page_cache_ttl)
        last = rule.get("last_checked_at")
        if last is not None and 0 <= (now - last).total_seconds() < interval:
            continue
        try:
            res = await check_rule(rule["id"], now=now)
            checked += 1
            if res.get("triggered"):
                triggered += 1
        except Exception as e:  # noqa: BLE001
            logger.error("monitor_run_error", rule_id=rule["id"], error=repr(e))
    return {"skipped": False, "checked": checked, "triggered": triggered}

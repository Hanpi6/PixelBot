"""价格监控管理指令（Bazaar / AH）；输出文本由通用输出模板渲染。

写法见 /help monitor。
"""

from __future__ import annotations

import asyncio

import structlog

from app.bot.core import Bot, Finished, Message, MessageEvent, on_command
from app.bot.query import parse_amount
from app.core.config.settings import settings
from app.core.timeutil import fmt_time
from app.services import monitoring
from app.services import output_system as out
from app.services import permissions
from app.services.skyblock import format as fmt

logger = structlog.get_logger("bot.monitor")

monitor_cmd = on_command("monitor", aliases={"监控", "pricewatch"})
_add_lock = asyncio.Lock()  # 添加时排队，防止同时发送多条突破数量上限


def target_label(target_type: str, target_id: str) -> str:
    return f"{'群' if target_type == 'group' else 'QQ'} {target_id}"


async def _is_admin(event: MessageEvent) -> bool:
    return await permissions.is_admin(str(event.get_user_id()))


def _default_targets(event: MessageEvent) -> list[tuple[str, str]]:
    if event.group_id is not None:
        return [("group", str(event.group_id))]
    return [("private", str(event.get_user_id()))]


def _own_target(event: MessageEvent, target_type: str, target_id: str) -> bool:
    """普通用户只能通知自己，或他正在发指令的这个群，不能替别的群和别人决定。"""
    return (target_type, target_id) in (("private", str(event.get_user_id())), *_default_targets(event))


async def _can_manage(event: MessageEvent, rule_id: int) -> tuple[bool, dict | None]:
    rule = await monitoring.get_rule(rule_id)
    if rule is None:
        return False, None
    if await _is_admin(event) or rule.get("owner_qq") == str(event.get_user_id()):
        return True, rule
    return False, rule


async def _render_rule(rule: dict, targets: list[dict] | None = None) -> str:
    cond = monitoring.describe_rule(rule)
    flags = []
    if rule.get("is_paused"):
        flags.append("⏸ 已暂停")
    filt = monitoring.parse_filters(rule.get("extra_filters"))
    if rule["monitor_type"] == "bazaar":
        metric = filt.get("metric") or "sell_price"
        detail = monitoring.BAZAAR_METRICS.get(metric, metric)
    else:
        extra = " ".join(f"{k}={v}" for k, v in filt.items() if v is not None)
        detail = f"最低价（{extra}）" if extra else "最低价"
    targets_text = (
        "、".join(target_label(t["target_type"], t["target_id"]) for t in targets) if targets else ""
    )
    last_value = rule.get("last_value")
    ctx = {
        "id": rule["id"],
        "type": rule["monitor_type"],
        "item_id": rule["item_id"],
        "condition_text": cond,
        "detail": detail,
        "interval": rule["check_interval"],
        "cooldown": rule.get("cooldown") or 0,
        "last_value_text": fmt.fmt_num(last_value) if last_value is not None else "—",
        "last_status": rule.get("last_status") or "未检查",
        "trigger_count": rule.get("trigger_count", 0),
        "paused": bool(rule.get("is_paused")),
        "flags_text": " ".join(flags),
        "last_checked_at": fmt_time(rule["last_checked_at"]) if rule.get("last_checked_at") else "",
        "last_error": (rule.get("last_error") or "")[:80],
        "targets_text": targets_text,
        "has_targets": bool(targets if targets is not None else targets_text),
    }
    return await out.render("monitor.rule", **ctx)


def _rule_id(text: str) -> int | None:
    return int(text) if text.isascii() and text.isdigit() and len(text) < 10 else None


def _parse_add_tokens(tokens: list[str], monitor_type: str) -> dict:
    """解析 add 的剩余参数：阈值/阈值2/间隔/冷却 + key=value 筛选。"""
    positional: list[str] = []
    extras: dict = {}
    for tok in tokens:
        if "=" in tok:
            k, _, v = tok.partition("=")
            extras[k.lower()] = v
        else:
            positional.append(tok)
    if len(positional) < 2:
        raise ValueError("缺少条件和价格，例如 below 1100")
    condition = positional[0].lower()
    nums: list[float] = []
    for raw in positional[1:]:
        try:
            nums.append(parse_amount(raw))
        except ValueError as e:
            raise ValueError(f"「{raw}」不是可用的数字，例如 600000000 或 600m") from e
    if condition == "range":
        if len(nums) < 2:
            raise ValueError("range 需要填写两个价格，例如 range 1000 1200")
        threshold, threshold_max = nums[0], nums[1]
        rest = nums[2:]
    else:
        if not nums:
            raise ValueError("缺少价格")
        threshold, threshold_max = nums[0], None
        rest = nums[1:]
    interval = int(rest[0]) if len(rest) >= 1 else None
    cooldown = int(rest[1]) if len(rest) >= 2 else None
    filters: dict = {}
    if monitor_type == "bazaar":
        filters["metric"] = extras.get("metric", "sell_price")
    else:
        for key, target in [
            ("star", "stars"),
            ("stars", "stars"),
            ("reforge", "reforge"),
            ("modifier", "reforge"),
            ("enchant", "enchant"),
            ("ench", "enchant"),
            ("min", "min_price"),
            ("max", "max_price"),
        ]:
            if key in extras:
                val = extras[key]
                if target in ("stars",):
                    filters[target] = int(val)
                elif target in ("min_price", "max_price"):
                    filters[target] = parse_amount(val)
                else:
                    filters[target] = val
        if "pages" in extras:
            filters["max_pages"] = int(extras["pages"])
    return {
        "condition": condition,
        "threshold": threshold,
        "threshold_max": threshold_max,
        "check_interval": interval,
        "cooldown": cooldown,
        "extra_filters": filters,
    }


@monitor_cmd.handle()
async def handle_monitor(bot: Bot, event: MessageEvent, arg: Message):
    tokens = arg.extract_plain_text().split()
    if not tokens or tokens[0].lower() in ("help", "帮助"):
        await monitor_cmd.finish(await out.render("monitor.help"))

    sub = tokens[0].lower()

    if sub == "list":
        rules = await monitoring.list_rules(
            owner_qq=None if await _is_admin(event) else str(event.get_user_id())
        )
        if not rules:
            await monitor_cmd.finish(await out.render("monitor.list_empty"))
        lines = []
        for rule in rules[:10]:
            targets = await monitoring.list_targets(rule["id"])
            lines.append(await _render_rule(rule, targets))
        await monitor_cmd.finish(
            await out.render(
                "monitor.list",
                count=len(rules),
                shown=len(rules[:10]),
                rules_text="\n".join(lines),
            )
        )

    if sub == "add":
        if len(tokens) < 5:
            await monitor_cmd.finish(await out.render("monitor.usage_add"))
        mtype = tokens[1].lower()
        if mtype not in monitoring.MONITOR_TYPES:
            await monitor_cmd.finish(await out.render("monitor.bad_type"))
        item = tokens[2]
        try:
            parsed = _parse_add_tokens(tokens[3:], mtype)
        except ValueError as e:
            await monitor_cmd.finish(await out.render("monitor.add_param_error", message=str(e)))
            return
        if mtype == "ah":
            default_interval = 1800
        else:
            default_interval = max(900, settings.bazaar_monitor_min_interval)
        targets, qq = _default_targets(event), str(event.get_user_id())
        try:
            async with _add_lock:
                # 和网站的价格监控共用同一个上限
                if not await _is_admin(event) and len(await monitoring.list_rules(owner_qq=qq)) >= settings.web_max_monitors:
                    await monitor_cmd.finish(await out.render("monitor.full", max=settings.web_max_monitors))
                rule_id = await monitoring.create_rule(
                    mtype,
                    item,
                    parsed["condition"],
                    parsed["threshold"],
                    parsed["threshold_max"],
                    extra_filters=parsed["extra_filters"],
                    check_interval=parsed["check_interval"] or default_interval,
                    cooldown=parsed["cooldown"] or 3600,
                    owner_qq=qq,
                    targets=targets,
                )
        except ValueError as e:
            await monitor_cmd.finish(await out.render("monitor.add_failed", message=str(e)))
        cond_text = monitoring.describe_rule(parsed)
        await monitor_cmd.finish(
            await out.render(
                "monitor.add_ok",
                id=rule_id,
                type=mtype,
                item=item,
                condition_text=cond_text,
                targets_text="、".join(target_label(*t) for t in targets),
                note="",
            )
        )

    if sub in ("pause", "resume", "del", "delete", "check", "history", "target"):
        if len(tokens) < 2:
            await monitor_cmd.finish(await out.render("monitor.usage_rule", sub=sub))
        if sub == "target":
            if len(tokens) < 5:
                await monitor_cmd.finish(await out.render("monitor.usage_target"))
            action, rid_s, ttype, tid = (
                tokens[1].lower(),
                tokens[2],
                tokens[3].lower(),
                tokens[4],
            )
            if ttype not in monitoring.TARGET_TYPES:
                await monitor_cmd.finish(await out.render("monitor.bad_target_type"))
            rid = _rule_id(rid_s)
            if rid is None:
                await monitor_cmd.finish(await out.render("monitor.bad_rule_id"))
            ok, rule = await _can_manage(event, rid)
            if rule is None:
                await monitor_cmd.finish(await out.render("monitor.not_found", id=rid))
            if not ok:
                await monitor_cmd.finish(await out.render("monitor.no_permission"))
            if action == "add":
                if not await _is_admin(event) and not _own_target(event, ttype, tid):
                    await monitor_cmd.finish(await out.render("monitor.target_denied"))
                added = await monitoring.add_target(rid, ttype, tid)
                await monitor_cmd.finish(
                    await out.render("monitor.target_added" if added else "monitor.target_exists")
                )
            if action in ("del", "delete", "remove"):
                removed = await monitoring.remove_target(rid, ttype, tid)
                await monitor_cmd.finish(
                    await out.render(
                        "monitor.target_removed" if removed else "monitor.target_missing"
                    )
                )
            await monitor_cmd.finish(await out.render("monitor.usage_target"))

        rid = _rule_id(tokens[1])
        if rid is None:
            await monitor_cmd.finish(await out.render("monitor.bad_rule_id"))
        ok, rule = await _can_manage(event, rid)
        if rule is None:
            await monitor_cmd.finish(await out.render("monitor.not_found", id=rid))
        if not ok:
            await monitor_cmd.finish(await out.render("monitor.no_permission"))

        if sub == "pause":
            await monitoring.set_paused(rid, True)
            await monitor_cmd.finish(await out.render("monitor.paused", id=rid))
        if sub == "resume":
            await monitoring.set_paused(rid, False)
            await monitor_cmd.finish(await out.render("monitor.resumed", id=rid))
        if sub in ("del", "delete"):
            await monitoring.delete_rule(rid)
            await monitor_cmd.finish(await out.render("monitor.deleted", id=rid))
        if sub == "check":
            try:
                res = await monitoring.check_rule(rid, manual=True)
            except Finished:
                raise
            except Exception as e:  # noqa: BLE001
                logger.error("monitor_manual_check_error", error=repr(e))
                await monitor_cmd.finish(await out.render("common.error_failed", message=str(e)))
            status_text = {
                "triggered": "🔔 已达到设定价格，提醒已发送",
                "ok": "未达到设定价格",
                "no_data": "⚠️ 价格查询失败，请检查物品名",
                "error": f"⚠️ 检查失败：{res.get('error')}",
                "cooldown": "已达到设定价格，冷却时间内不重复提醒",
            }.get(res.get("status"), str(res.get("status")))
            await monitor_cmd.finish(
                await out.render(
                    "monitor.check_result",
                    id=rid,
                    value_text=fmt.fmt_num(res.get("value")),
                    status_text=status_text,
                    message=res.get("message") or "",
                )
            )
        if sub == "history":
            events = await monitoring.get_events(rid, limit=6)
            if not events:
                await monitor_cmd.finish(await out.render("monitor.history_empty", id=rid))
            lines = []
            for e in events:
                lines.append(
                    await out.render(
                        "monitor.history_line",
                        flag="🚨" if e["triggered"] else "·",
                        checked_at=fmt_time(e["checked_at"]),
                        value_text=fmt.fmt_num(e["value"]),
                        status=e["status"],
                        notified_text="是" if e["notified"] else "否",
                    )
                )
            await monitor_cmd.finish(
                await out.render("monitor.history", id=rid, lines="\n".join(lines))
            )

    await monitor_cmd.finish(await out.render("monitor.help"))

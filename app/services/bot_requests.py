"""好友申请、群邀请和入群申请。

规则：
- 加好友：每天自动同意 friend_daily_limit 个，超过的由超级管理员处理。
- 邀请机器人进群：由超级管理员处理，同意后自动启用该群；超级管理员自己邀请的直接同意。
- 申请加入机器人所在的群：只处理在「群聊」里开了入群审核的群。
- 黑名单里的人：不处理、不回复，只留一条记录。

超级管理员可以预先同意（/addfriend、/joingroup）：NeroNet 不能主动加好友或加群，
所以先记下来，等对方提出申请或邀请时直接通过。

同意和拒绝要由机器人进程执行。后台通过 task_requests 交给机器人，两边都走 run()。
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import timedelta
from typing import Any, Awaitable, Callable

import structlog
from sqlalchemy import case, func, or_, select, update

import app.database as db
from app.core.config.settings import settings
from app.core.timeutil import now_local, utcnow
from app.database.models_ops import BotRequest
from app.services import audit, command_registry, permissions, task_control
from app.services import output_system as out
from app.services.notifications import notifier

logger = structlog.get_logger("bot_requests")

DISABLED = "NeroNet 没有开启「好友与加群申请」权限，在 NeroNet 管理界面的「管理 → 动作权限」中开启并重启 NeroNet"
OPEN = ("pending", "ignored")  # 还可以同意或拒绝的
_api: Callable[..., Awaitable[Any]] | None = None
_lock = asyncio.Lock()


def set_api(call: Callable[..., Awaitable[Any]]) -> None:
    """机器人启动时传入调用 NeroNet 的函数；网站进程没有。"""
    global _api
    _api = call


async def _call(action: str, **params: Any) -> Any:
    if _api is None:
        raise ValueError("只能由机器人执行")
    try:
        return await _api(action, **params)
    except Exception as e:  # noqa: BLE001
        info = getattr(e, "info", None) or {}
        raise ValueError(DISABLED if "NERONET_ACTION_DISABLED" in f"{info} {e!r}" else str(info.get("wording") or info.get("message") or e)[:300]) from e


async def _name(action: str, field: str, **params: Any) -> str:
    """昵称或群名，读不到就留空。"""
    try:
        return str((await asyncio.wait_for(_call(action, **params), 5) or {}).get(field) or "")[:128]
    except Exception:  # noqa: BLE001
        return ""


def to_dict(r: BotRequest) -> dict[str, Any]:
    keys = ("id", "kind", "qq", "nickname", "group_id", "group_name", "comment", "status", "error", "handled_by", "created_at", "handled_at")
    return {k: getattr(r, k) for k in keys}


def title(item: dict[str, Any]) -> str:
    """操作记录里的对象。"""
    return f"好友 {item['qq']}" if item["kind"] == "friend" else f"{item['qq']} 加入群 {item['group_id']}" if item["kind"] == "join" else f"群 {item['group_id']}"


async def _first(*where: Any) -> BotRequest | None:
    async with db.async_session_factory() as s:
        return (await s.execute(select(BotRequest).where(*where).order_by(BotRequest.id.desc()).limit(1))).scalars().first()


async def _save(request_id: int | None, **values: Any) -> BotRequest:
    async with db.async_session_factory() as s:
        row = await s.get(BotRequest, request_id) if request_id else None
        if row is None:
            row = BotRequest(created_at=utcnow())
            s.add(row)
        for k, v in values.items():
            setattr(row, k, v)
        await s.commit()
        return row


async def items(limit: int = 200) -> list[dict[str, Any]]:
    """等待处理的在最前面，其余新的在前。"""
    first = case((BotRequest.status == "pending", 0), (BotRequest.status == "expected", 1), else_=2)
    async with db.async_session_factory() as s:
        rows = (await s.execute(select(BotRequest).order_by(first, BotRequest.id.desc()).limit(limit))).scalars().all()
    return [to_dict(r) for r in rows]


async def find(kinds: tuple[str, ...], token: str = "", waiting: bool = False) -> list[dict[str, Any]]:
    """等待处理的申请。token 是编号、QQ 号或群号；waiting 为真时包括预先同意、对方还没有申请的。"""
    where = [BotRequest.kind.in_(kinds), BotRequest.status.in_(("pending", "expected") if waiting else ("pending",))]
    if token:
        where.append(or_(BotRequest.id == int(token), BotRequest.qq == token, BotRequest.group_id == token))
    async with db.async_session_factory() as s:
        return [to_dict(r) for r in (await s.execute(select(BotRequest).where(*where).order_by(BotRequest.id))).scalars().all()]


async def auto_today() -> int:
    """今天自动同意了几个好友申请，按显示用的时区算一天。"""
    now = now_local()
    start = utcnow() - timedelta(hours=now.hour, minutes=now.minute, seconds=now.second, microseconds=now.microsecond)
    async with db.async_session_factory() as s:
        return int(await s.scalar(select(func.count(BotRequest.id)).where(BotRequest.kind == "friend", BotRequest.handled_by == "auto", BotRequest.status == "approved", BotRequest.handled_at >= start)) or 0)


async def _tell_bosses(key: str, template: str, **ctx: Any) -> None:
    names = await command_registry.command_names("acceptfriend", "acceptgroup", "joingroup", "disable")
    text = await out.render(template, **ctx, cmd=names)
    for boss in sorted(settings.superuser_set):
        await notifier.send(f"{key}:{int(time.time())}", "private", boss, text)


# ---------- 同意和拒绝 ----------


_WORKING = "正在处理"


async def reopen_interrupted() -> None:
    """机器人启动时：上次告诉 QQ 之前就中断的申请，恢复为等待处理。"""
    async with db.async_session_factory() as s:
        await s.execute(
            update(BotRequest).where(BotRequest.status.in_(("approved", "rejected")), BotRequest.error == _WORKING)
            .values(status="pending", handled_by="", handled_at=None, error="上次处理时机器人重启，请重新处理")
        )
        await s.commit()


async def decide(request_id: int, approve: bool, by: str) -> dict[str, Any]:
    """同意或拒绝一条申请；不能处理时抛出 ValueError，申请恢复为等待处理。"""
    row = await _first(BotRequest.id == request_id)
    if row is None:
        raise ValueError("申请不存在")
    if row.status == "expected":
        if approve:
            raise ValueError("对方还没有提出申请")
        return to_dict(await _save(row.id, status="rejected", handled_by=by, handled_at=utcnow()))
    # 先占用再执行：后台和 QQ 同时处理时只有一个会成功
    async with db.async_session_factory() as s:
        claimed = await s.execute(update(BotRequest).where(BotRequest.id == request_id, BotRequest.status.in_(OPEN)).values(status="approved" if approve else "rejected", handled_by=by, handled_at=utcnow(), error=_WORKING))
        await s.commit()
    if not claimed.rowcount:
        raise ValueError("这条申请已经处理过")
    try:
        if row.kind == "friend":
            await _call("set_friend_add_request", flag=row.flag, approve=approve)
        else:
            await _call("set_group_add_request", flag=row.flag, sub_type="invite" if row.kind == "invite" else "add", approve=approve)
    except ValueError as e:
        await _save(row.id, status="pending", handled_by="", handled_at=None, error=str(e)[:500])
        raise
    if approve and row.kind == "friend":
        # 放进队列，约半分钟后由重试任务发出：刚同意时好友关系还没有建立
        await notifier.enqueue(f"friend_welcome:{row.id}", "private", row.qq, await out.render("requests.friend_welcome"))
    if approve and row.kind == "invite":
        await permissions.set_group_enabled(row.group_id, True)
    return to_dict(await _save(row.id, error=""))


async def add(kind: str, target: str, by: str) -> dict[str, Any]:
    """超级管理员想加的好友或群。返回 {state, item}：

    already 已经是好友或已经在群里（群会顺便启用）　approved 对方已有申请，直接同意　expected 等对方申请
    """
    if kind not in ("friend", "invite") or not (target.isdigit() and 5 <= len(target) <= 12):
        raise ValueError("号码应为 5 到 12 位数字")
    column = BotRequest.qq if kind == "friend" else BotRequest.group_id
    if kind == "friend" and await permissions.is_banned(target):
        raise ValueError("该 QQ 在黑名单中，请先移出黑名单")
    try:
        known = await _call("get_friend_list") if kind == "friend" else await _call("get_group_list")
    except ValueError:
        known = []  # 读不到名单时照样可以预先同意
    async with _lock:
        waiting = await _first(BotRequest.kind == kind, column == target, BotRequest.status.in_(("pending", "expected")))
        if any(str(x.get("user_id" if kind == "friend" else "group_id")) == target for x in known or []):
            if kind == "invite":
                await permissions.set_group_enabled(target, True)
            if waiting is not None:
                await _save(waiting.id, status="approved", handled_by=by, handled_at=utcnow(), error="")
            return {"state": "already"}
        if waiting is not None and waiting.status == "pending":
            return {"state": "approved", "item": await decide(waiting.id, True, by)}
        names = {"qq": target, "nickname": await _name("get_stranger_info", "nickname", user_id=int(target))} if kind == "friend" else {"group_id": target}
        return {"state": "expected", "item": to_dict(await _save(waiting.id if waiting else None, kind=kind, status="expected", handled_by=by, **names))}


async def run(payload: dict[str, Any], by: str) -> dict[str, Any]:
    """后台提交的操作，由机器人执行。"""
    if payload.get("op") == "add":
        return await add(str(payload.get("kind")), str(payload.get("target")), by)
    return {"state": "approved" if payload.get("approve") else "rejected", "item": await decide(int(payload.get("id") or 0), bool(payload.get("approve")), by)}


# ---------- QQ 的事件 ----------


async def receive(kind: str, qq: str, group_id: str = "", flag: str = "", comment: str = "") -> None:
    """收到一条申请。"""
    if kind == "join" and not (await permissions.get_group(group_id) or {}).get("join_review"):
        return
    async with _lock:
        same = (BotRequest.kind == kind, BotRequest.qq == qq, BotRequest.group_id == group_id)
        old = await _first(*same, BotRequest.status.in_(OPEN))
        values = {"kind": kind, "qq": qq, "group_id": group_id, "flag": flag, "comment": comment.strip()[:500], "created_at": utcnow()}
        if await permissions.is_banned(qq):
            await _save(old.id if old else None, **values, status="ignored", error="")
            return
        target = BotRequest.qq == qq if kind == "friend" else BotRequest.group_id == group_id
        expected = await _first(BotRequest.kind == kind, target, BotRequest.status == "expected")
        if old is not None and old.status == "pending" and expected is None:
            await _save(old.id, **values)  # 同一个人又申请一次：换成新的编号，不重复通知
            return
        by = expected.handled_by if expected else f"QQ:{qq}" if kind != "join" and permissions.is_superuser(qq) else ""
        if not by and kind == "friend" and await auto_today() < settings.friend_daily_limit:
            by = "auto"
        values["nickname"] = await _name("get_stranger_info", "nickname", user_id=int(qq))
        if group_id:
            known = await permissions.get_group(group_id) or {}
            values["group_name"] = known.get("group_name") or await _name("get_group_info", "group_name", group_id=int(group_id))
        reuse = expected or old
        row = await _save(reuse.id if reuse else None, **values, status="pending", error="", handled_by="", handled_at=None)
        item = to_dict(row)
        if by:
            try:
                item = await decide(row.id, True, by)
            except ValueError as e:
                item["error"] = str(e)
            else:
                if expected is None:
                    return
    await _tell_bosses(f"request:{item['id']}", "requests.notice", item=item)


async def joined(group_id: str, operator: str = "") -> None:
    """机器人进了一个群。经过同意的不用再说；人数少的群可以不经同意直接拉人，要告诉超级管理员。"""
    expected = await _first(BotRequest.kind == "invite", BotRequest.group_id == group_id, BotRequest.status == "expected")
    if expected is not None:
        await permissions.set_group_enabled(group_id, True)
        await _save(expected.id, status="approved", handled_at=utcnow(), qq=operator)
    elif await _first(BotRequest.kind == "invite", BotRequest.group_id == group_id, BotRequest.status == "approved", BotRequest.handled_at >= utcnow() - timedelta(minutes=10)):
        return
    group = await permissions.get_group(group_id)
    name = (group or {}).get("group_name") or await _name("get_group_info", "group_name", group_id=int(group_id))
    await _tell_bosses(f"joined:{group_id}", "requests.joined", group_id=group_id, group_name=name, qq=operator, enabled=permissions.group_enabled(group))


async def left(group_id: str, operator: str = "") -> None:
    """机器人不在这个群了：停用，不再向它推送。"""
    group = await permissions.get_group(group_id) or {}
    await permissions.set_group_enabled(group_id, False)
    await audit.write("group.disable", group_id, "机器人已不在群内，自动停用", username="", actor="system")
    await _tell_bosses(f"left:{group_id}", "requests.left", group_id=group_id, group_name=group.get("group_name") or "", qq=operator)


async def welcome_text(group_id: str, qq: str) -> str:
    """新成员的欢迎词；没有设置、群停用或静音、对方在黑名单时是空的。"""
    text = (await permissions.get_group(group_id) or {}).get("welcome") or ""
    return "" if not text or await permissions.push_blocked(group_id) or await permissions.is_banned(qq) else text


async def connected() -> None:
    """连上 NeroNet 后：看有没有处理申请的权限，并补上离线期间的加群申请（QQ 不会再推送一次）。"""
    ready = None
    try:
        names = json.dumps(await _call("get_supported_actions"), ensure_ascii=False)
        ready = "set_friend_add_request" in names if "send_" in names else None
    except ValueError as e:
        logger.info("supported_actions_failed", error=str(e))
    await task_control.set_runtime("requests", {"ready": ready})
    if ready is False:
        return
    try:
        data = await _call("get_group_system_msg") or {}
    except ValueError as e:
        logger.info("group_system_msg_failed", error=str(e))
        return
    for kind, key, who in (("invite", "invited_requests", "invitor_uin"), ("join", "join_requests", "requester_uin")):
        for r in data.get(key) or []:
            flag, qq, gid = str(r.get("flag") or ""), str(r.get(who) or ""), str(r.get("group_id") or "")
            if r.get("checked") or not flag or not qq.isdigit() or not gid.isdigit() or await _first(BotRequest.flag == flag):
                continue
            await receive(kind, qq, gid, flag, str(r.get("message") or ""))

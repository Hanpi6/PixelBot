"""用户网站接口。

三条规则：
- 每个栏目用 section("<key>") 做依赖，管理员关闭栏目后接口一起关闭
- 用户能操作的对象只由“已验证的 QQ”决定，绝不接受前端传来的 QQ 或推送目标
- 查不到和不属于自己都返回 404，不透露别人的数据是否存在
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app.api.dependencies import current_session, verify_csrf
from app.api.templates_config import templates
from app.core import request_ctx
from app.core.config.settings import settings
from app.database.models_web import WebUser
from app.services import audit, command_registry, monitoring, permissions, player_bindings, portal, task_control, web_guard, web_sessions, web_users
from app.services import subscriptions as sub_svc
from app.services.notifications import notifier

router = APIRouter(prefix="/api/portal", dependencies=[Depends(verify_csrf)])

Session = Annotated[web_sessions.Current | None, Depends(current_session)]

_check_limiter = web_guard.RateLimiter(6, 60)
_push_limiter = web_guard.RateLimiter(3, 600)
_code_limiter = web_guard.RateLimiter(5, 600)
_lookup_limiter = web_guard.RateLimiter(10, 60)  # 会请求外部接口的操作
_user_locks: dict[int, asyncio.Lock] = {}


# ============================================================
# 依赖
# ============================================================


async def portal_user(current: Session) -> WebUser:
    if current is None or current.kind != web_sessions.USER:
        raise HTTPException(401, detail="请先登录")
    return current.account


def section(key: str):
    """栏目开关：访客看访客的设置，登录用户看用户的设置。"""

    async def _dep(current: Session) -> None:
        audience = "user" if current is not None else "guest"
        if key in await portal.visible(audience):
            return
        if audience == "guest" and key in await portal.visible("user"):
            raise HTTPException(401, detail="请先登录")
        raise HTTPException(404, detail="这个栏目没有开放")

    return Depends(_dep)


async def linked_qq(user: Annotated[WebUser, Depends(portal_user)]) -> str:
    """当前用户已验证的 QQ；没有绑定或已被封禁时不能使用推送类功能。"""
    if not user.qq_id:
        raise HTTPException(409, detail="请先绑定 QQ")
    if await permissions.is_banned(user.qq_id):
        raise HTTPException(403, detail="这个 QQ 已被管理员封禁")
    return user.qq_id


User = Annotated[WebUser, Depends(portal_user)]
QQ = Annotated[str, Depends(linked_qq)]


def _limit(limiter: web_guard.RateLimiter, user: WebUser, message: str) -> None:
    if not limiter.allow(str(user.id)):
        raise HTTPException(429, detail=message)


def _lock(user: WebUser) -> asyncio.Lock:
    """同一用户的新增操作排队，防止并发请求突破数量上限。"""
    return _user_locks.setdefault(user.id, asyncio.Lock())


def _bad(e: Exception) -> HTTPException:
    return HTTPException(400, detail=str(e))


# ============================================================
# 公开内容
# ============================================================


@router.get("/me")
async def me(current: Session) -> dict[str, Any]:
    user = current.account if current is not None and current.kind == web_sessions.USER else None
    return {
        "user": {"username": user.username, "qq_id": user.qq_id, "created_at": user.created_at} if user else None,
        "sections": await portal.visible("user" if user else "guest"),
        "register_enabled": bool(settings.web_register_enabled),
        "limits": {
            "monitors": settings.web_max_monitors,
            "subs": settings.web_max_subscriptions,
        },
    }


@router.get("/docs", response_class=HTMLResponse, dependencies=[section("docs")])
async def public_docs(request: Request):
    return templates.TemplateResponse(request, "_public_docs.html", {"access_days": settings.access_log_keep_days, "audit_days": settings.audit_log_keep_days})


@router.get("/commands", dependencies=[section("commands")])
async def public_commands() -> dict[str, Any]:
    return await portal.public_commands()


# ============================================================
# 账号绑定
# ============================================================

link = APIRouter(prefix="/link", dependencies=[section("link")])


async def _bot_qq() -> str:
    try:
        entry = (await task_control.get_runtime()).get("status") or {}
        return str((entry.get("value") or {}).get("self_id") or "")
    except Exception:  # noqa: BLE001
        return ""


@link.get("")
async def link_status(user: User) -> dict[str, Any]:
    info = await permissions.get_qq_user(user.qq_id) if user.qq_id else None
    return {
        "qq_id": user.qq_id,
        "nickname": (info or {}).get("nickname") or "",
        "linked_at": user.qq_linked_at,
        "banned": bool(user.qq_id and await permissions.is_banned(user.qq_id)),
        "bot_qq": await _bot_qq(),
        "bindings": await player_bindings.list_bindings(user.qq_id) if user.qq_id else [],
    }


@link.post("/code")
async def link_code(user: User) -> dict[str, Any]:
    _limit(_code_limiter, user, "获取验证码太频繁，请 10 分钟后再试")
    info = request_ctx.current()
    res = await web_users.create_link_code(user.id, ip=info.ip if info else "")
    await audit.write("user.link_code")
    command = await command_registry.get_command("weblink")  # 管理员可能改过指令名
    return {**res, "message": f"/{command['name']} {res['code']}", "bot_qq": await _bot_qq()}


@link.delete("/qq")
async def unlink(user: User) -> dict[str, Any]:
    res = await web_users.unlink_qq(user_id=user.id)
    if res is None:
        raise HTTPException(404, detail="还没有绑定 QQ")
    await audit.write("user.qq_unlink", f"QQ {res[1]}", "在网站上解除")
    return {"ok": True}


class PlayerBody(BaseModel):
    minecraft_name: str = Field(min_length=1, max_length=36, pattern=r"^[A-Za-z0-9_-]+$")


@link.post("/players")
async def add_player(body: PlayerBody, user: User, qq: QQ) -> dict[str, Any]:
    _limit(_lookup_limiter, user, "操作太频繁，请稍后再试")
    async with _lock(user):
        try:
            res = await player_bindings.add(qq, body.minecraft_name)
        except ValueError as e:
            raise _bad(e) from e
    await audit.write("user.player_bind", res["minecraft_name"])
    return res


@link.put("/players/{binding_id}/default")
async def default_player(binding_id: int, qq: QQ) -> dict[str, Any]:
    res = await player_bindings.set_default(binding_id, qq)
    if res is None:
        raise HTTPException(404, detail="绑定不存在")
    await audit.write("user.player_default", res["minecraft_name"])
    return res


@link.delete("/players/{binding_id}")
async def remove_player(binding_id: int, qq: QQ) -> dict[str, Any]:
    res = await player_bindings.delete(binding_id, qq)
    if res is None:
        raise HTTPException(404, detail="绑定不存在")
    await audit.write("user.player_unbind", res["minecraft_name"])
    return {"ok": True}


# ============================================================
# 我的订阅
# ============================================================

subs = APIRouter(prefix="/subs", dependencies=[section("subs")])


def _is_mine(t: dict[str, Any], qq: str) -> bool:
    return t["target_type"] == "private" and t["target_id"] == qq


def _sub_view(s: dict[str, Any], qq: str) -> dict[str, Any]:
    """只给必要字段：不暴露其他推送目标、创建者和内部错误。"""
    return {
        "id": s["id"],
        "source": s["source"],
        "ref_name": s["ref_name"],
        "events": s["events"],
        "is_paused": bool(s["is_paused"]),
        "last_checked_at": s["last_checked_at"],
        "failed": bool(s["last_error"]),
        "owned": s["owner_qq"] == qq,
    }


async def _own_sub(sub_id: int, qq: str) -> dict[str, Any]:
    sub = await sub_svc.get_subscription(sub_id)
    if sub is None or sub["owner_qq"] != qq:
        raise HTTPException(404, detail="订阅不存在")
    return sub


@subs.get("")
async def list_subs(qq: QQ) -> dict[str, Any]:
    items = [s for s in await sub_svc.list_subscriptions() if s["owner_qq"] == qq or any(_is_mine(t, qq) for t in s["targets"])]
    mine = {s["source"] for s in items}  # 只有后台能添加的来源：管理员推送给本人时才列出，用来显示名称
    return {
        "items": [_sub_view(s, qq) for s in items],
        "sources": [{k: m[k] for k in ("source", "label", "events", "default_events", "needs_ref")} | {"enabled": m["enabled"] and not m["admin_only"]} for m in sub_svc.sources_meta() if not m["admin_only"] or m["source"] in mine],
        "max": settings.web_max_subscriptions,
    }


class SubBody(BaseModel):
    source: str = Field(max_length=32)
    ref: str = Field(default="", max_length=200)
    events: list[Annotated[str, Field(max_length=32)]] = Field(default_factory=list, max_length=20)


@subs.post("")
async def create_sub(body: SubBody, user: User, qq: QQ) -> dict[str, Any]:
    _limit(_lookup_limiter, user, "操作太频繁，请稍后再试")
    async with _lock(user):
        mine = [s for s in await sub_svc.list_subscriptions() if s["owner_qq"] == qq]
        if len(mine) >= settings.web_max_subscriptions:
            raise HTTPException(400, detail=f"最多添加 {settings.web_max_subscriptions} 个订阅")
        try:
            sub = await sub_svc.add_subscription(body.source, body.ref, owner_qq=qq, targets=[("private", qq)], events=body.events or None)
        except sub_svc.DuplicateSubscriptionError:
            raise HTTPException(400, detail="你已经订阅过了") from None
        except ValueError as e:
            raise _bad(e) from e
        except Exception as e:  # noqa: BLE001 - 外部接口错误不把细节给用户
            raise HTTPException(502, detail="暂时读取不到这个项目，请检查地址或稍后再试") from e
    await audit.write("user.sub_add", sub["ref_name"] or sub["source"], sub_svc.SOURCE_CONFIG[sub["source"]]["label"])
    return _sub_view(sub, qq)


class SubPatch(BaseModel):
    events: list[Annotated[str, Field(max_length=32)]] | None = Field(default=None, max_length=20)
    paused: bool | None = None


@subs.patch("/{sub_id}")
async def patch_sub(sub_id: int, body: SubPatch, qq: QQ) -> dict[str, Any]:
    before = await _own_sub(sub_id, qq)
    try:
        after = await sub_svc.update_subscription(sub_id, events=body.events, paused=body.paused)
    except ValueError as e:
        raise _bad(e) from e
    change = audit.describe_changes(before, after, {"events": "内容", "is_paused": "暂停"})
    await audit.write("user.sub_edit", before["ref_name"] or before["source"], change)
    return _sub_view(after, qq)


@subs.delete("/{sub_id}")
async def delete_sub(sub_id: int, qq: QQ) -> dict[str, Any]:
    """自己创建的直接删除；管理员替我加的只取消推送给我。"""
    sub = await sub_svc.get_subscription(sub_id)
    if sub is None or not (sub["owner_qq"] == qq or any(_is_mine(t, qq) for t in sub["targets"])):
        raise HTTPException(404, detail="订阅不存在")
    if sub["owner_qq"] == qq:
        await sub_svc.delete_subscription(sub_id)
    else:
        await sub_svc.remove_target(sub_id, "private", qq)
    await audit.write("user.sub_delete", sub["ref_name"] or sub["source"])
    return {"ok": True}


# ============================================================
# 价格监控
# ============================================================

monitors = APIRouter(prefix="/monitors", dependencies=[section("monitors")])

# 物品名会出现在推送消息里：不允许方括号，防止注入 QQ 的特殊消息代码
_ITEM_RE = re.compile(r"^[\w .:'’\-✪➊➋➌➍➎]{1,80}$")


class MonitorBody(BaseModel):
    monitor_type: Literal["bazaar", "ah"]
    item_id: str = Field(min_length=1, max_length=80)
    metric: str | None = Field(default=None, max_length=32)
    condition: Literal["above", "below", "range"]
    threshold: float = Field(ge=-1e13, le=1e13, allow_inf_nan=False)
    threshold_max: float | None = Field(default=None, ge=-1e13, le=1e13, allow_inf_nan=False)
    cooldown_minutes: int = Field(default=60, ge=10, le=10080)


class MonitorPatch(BaseModel):
    metric: str | None = Field(default=None, max_length=32)
    condition: Literal["above", "below", "range"] | None = None
    threshold: float | None = Field(default=None, ge=-1e13, le=1e13, allow_inf_nan=False)
    threshold_max: float | None = Field(default=None, ge=-1e13, le=1e13, allow_inf_nan=False)
    cooldown_minutes: int | None = Field(default=None, ge=10, le=10080)
    is_paused: bool | None = None


def _rule_view(r: dict[str, Any]) -> dict[str, Any]:
    out = {k: r[k] for k in ("id", "monitor_type", "item_id", "item_name", "condition", "threshold", "threshold_max", "last_value", "last_status", "last_checked_at", "trigger_count")}
    out["metric"] = monitoring.parse_filters(r["extra_filters"]).get("metric") or "sell_price"
    out["is_paused"] = bool(r["is_paused"])
    out["cooldown_minutes"] = int(r["cooldown"]) // 60
    return out


def _check_metric(metric: str | None) -> None:
    if metric is not None and metric not in monitoring.BAZAAR_METRICS:
        raise HTTPException(400, detail="不支持的指标")


async def _own_rule(rule_id: int, qq: str) -> dict[str, Any]:
    rule = await monitoring.get_rule(rule_id)
    if rule is None or rule["owner_qq"] != qq:
        raise HTTPException(404, detail="监控不存在")
    return rule


@monitors.get("")
async def list_monitors(qq: QQ) -> dict[str, Any]:
    rules = await monitoring.list_rules(owner_qq=qq)
    return {"items": [_rule_view(r) for r in rules], "metrics": monitoring.BAZAAR_METRICS, "max": settings.web_max_monitors}


@monitors.post("")
async def create_monitor(body: MonitorBody, user: User, qq: QQ) -> dict[str, Any]:
    _check_metric(body.metric)
    item = body.item_id.strip()
    if not _ITEM_RE.fullmatch(item):
        raise HTTPException(400, detail="物品名只能包含文字、数字、空格和 _ - . : '")
    async with _lock(user):
        if len(await monitoring.list_rules(owner_qq=qq)) >= settings.web_max_monitors:
            raise HTTPException(400, detail=f"最多添加 {settings.web_max_monitors} 个监控")
        try:
            rid = await monitoring.create_rule(
                body.monitor_type,
                item,
                body.condition,
                body.threshold,
                body.threshold_max,
                extra_filters={"metric": body.metric or "sell_price"} if body.monitor_type == "bazaar" else {},
                cooldown=body.cooldown_minutes * 60,
                owner_qq=qq,
                targets=[("private", qq)],
            )
        except ValueError as e:
            raise _bad(e) from e
    rule = await monitoring.get_rule(rid)
    await audit.write("user.monitor_add", item, f"编号 {rid}，{monitoring.describe_rule(rule)}")
    return _rule_view(rule)


@monitors.patch("/{rule_id}")
async def patch_monitor(rule_id: int, body: MonitorPatch, qq: QQ) -> dict[str, Any]:
    before = await _own_rule(rule_id, qq)
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    _check_metric(fields.get("metric"))
    if "cooldown_minutes" in fields:
        fields["cooldown"] = fields.pop("cooldown_minutes") * 60
    if metric := fields.pop("metric", None):
        if before["monitor_type"] == "bazaar":
            fields["extra_filters"] = {**monitoring.parse_filters(before["extra_filters"]), "metric": metric}
    try:
        await monitoring.update_rule(rule_id, **fields)
    except ValueError as e:
        raise _bad(e) from e
    after = await monitoring.get_rule(rule_id)
    old, new = ({**_rule_view(r), "text": monitoring.describe_rule(r)} for r in (before, after))
    change = audit.describe_changes(old, new, {"text": "条件", "metric": "指标", "cooldown_minutes": "冷却分钟", "is_paused": "暂停"})
    await audit.write("user.monitor_edit", before["item_id"], f"编号 {rule_id}，{change}")
    return _rule_view(after)


@monitors.delete("/{rule_id}")
async def delete_monitor(rule_id: int, qq: QQ) -> dict[str, Any]:
    rule = await _own_rule(rule_id, qq)
    await monitoring.delete_rule(rule_id)
    await audit.write("user.monitor_delete", rule["item_id"], f"编号 {rule_id}，{monitoring.describe_rule(rule)}")
    return {"ok": True}


@monitors.post("/{rule_id}/check")
async def check_monitor(rule_id: int, user: User, qq: QQ) -> dict[str, Any]:
    rule = await _own_rule(rule_id, qq)
    _limit(_check_limiter, user, "检查太频繁，请一分钟后再试")
    res = await monitoring.check_rule(rule_id, manual=True)
    await audit.write("user.monitor_check", rule["item_id"], f"编号 {rule_id}")
    return {
        "value": res.get("value"),
        "triggered": bool(res.get("triggered")),
        "suppressed_by_cooldown": bool(res.get("suppressed_by_cooldown")),
        "failed": res.get("status") == "error",
    }


# ============================================================
# 推送测试
# ============================================================

push = APIRouter(prefix="/push", dependencies=[section("push")])


@push.get("")
async def push_history(qq: QQ) -> dict[str, Any]:
    items = await notifier.history(limit=30, target_id=qq, target_type="private")
    return {
        "items": [
            {"content": n["content"], "status": n["status"], "created_at": n["created_at"], "sent_at": n["sent_at"]} for n in items
        ]
    }


@push.post("/test")
async def push_test(user: User, qq: QQ) -> dict[str, Any]:
    _limit(_push_limiter, user, "10 分钟内最多测试 3 次")
    text = f"🔔 推送测试\n网站账号「{user.username}」可以正常收到推送。"
    await notifier.enqueue(f"portal:test:{user.id}:{int(time.time() * 1000)}", "private", qq, text, priority="high")
    await audit.write("user.push_test", f"QQ {qq}")
    return {"ok": True}


# ============================================================
# 我的账号（始终可用，不能关闭）
# ============================================================

account = APIRouter(prefix="/account")


class PasswordBody(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


async def _verify_password(user: WebUser, password: str) -> None:
    """已登录状态下的密码验证同样计入登录失败次数，防止借用别人的登录状态猜密码。"""
    info = request_ctx.current()
    ip = info.ip if info else ""
    if await web_guard.login_lock_seconds(user.username, ip):
        raise HTTPException(429, detail="密码输错次数过多，请稍后再试")
    if not await web_users.verify_async(password, user.password_hash):
        await audit.write(web_guard.LOGIN_FAIL, "", "已登录状态下输错当前密码", username=user.username, actor="user", account_id=user.id)
        raise HTTPException(400, detail="当前密码不正确")


@account.patch("/password")
async def change_password(body: PasswordBody, user: User, current: Session) -> dict[str, Any]:
    await _verify_password(user, body.current_password)
    try:
        await web_users.set_password(user.id, body.new_password, keep_session=current.session_id)
    except ValueError as e:
        raise _bad(e) from e
    await audit.write("user.password", "", "修改密码，其他设备已退出")
    return {"ok": True}


@account.get("/activity")
async def activity(user: User) -> dict[str, Any]:
    items = await audit.search(account=(user.id, user.qq_id or ""), limit=50)
    keep = ("id", "action", "target", "detail", "ip", "device", "actor", "created_at")
    return {"items": [{k: i[k] for k in keep} for i in items]}


class DeleteBody(BaseModel):
    password: str = Field(max_length=256)
    purge: bool = False


@account.post("/delete")
async def delete_account(body: DeleteBody, user: User) -> dict[str, Any]:
    await _verify_password(user, body.password)
    detail = ""
    if body.purge and user.qq_id:
        n = await web_users.purge_qq_data(user.qq_id)
        detail = f"同时删除 {n['monitors']} 个监控、{n['subscriptions']} 个订阅、{n['bindings']} 个玩家绑定"
    await audit.write("user.delete_self", user.username, detail)
    await web_users.remove(user.id)
    return {"ok": True}


for _r in (link, subs, monitors, push, account):
    router.include_router(_r)

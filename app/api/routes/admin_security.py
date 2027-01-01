"""管理后台：网站用户、网站开放内容、访问记录、操作记录与 IP 黑名单。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.dependencies import require_admin, require_readonly, verify_csrf
from app.api.middleware import proxy_misconfigured
from app.core import request_ctx
from app.core.config.settings import settings
from app.core.timeutil import utcnow
from app.services import audit, permissions, portal, web_guard, web_sessions, web_users
from app.services.command_registry import CATEGORY_META

router = APIRouter(prefix="/api/admin", dependencies=[Depends(verify_csrf)])


def _own_ip() -> str:
    info = request_ctx.current()
    return info.ip if info else ""


# ============================================================
# 网站用户
# ============================================================


@router.get("/web-users")
async def list_web_users(q: str = Query("", max_length=64), status: str = Query("", max_length=16), user=Depends(require_admin)) -> dict[str, Any]:
    items = await web_users.search(q.strip(), status)
    return {"items": items, "total": len(items)}


class WebUserPatch(BaseModel):
    is_active: bool | None = None
    suspend_reason: str | None = Field(default=None, max_length=255)
    note: str | None = Field(default=None, max_length=255)
    ban_qq: bool | None = None


@router.patch("/web-users/{user_id}")
async def patch_web_user(user_id: int, body: WebUserPatch, user=Depends(require_admin)) -> dict[str, Any]:
    res = await web_users.update(user_id, is_active=body.is_active, suspend_reason=body.suspend_reason, note=body.note)
    if res is None:
        raise HTTPException(404, detail="用户不存在")
    row, before, after = res
    if body.is_active is not None and before["is_active"] != after["is_active"]:
        await audit.write(
            "web_user.suspend" if not after["is_active"] else "web_user.resume", row.username, after["suspend_reason"], role=user.role
        )
    if before["note"] != after["note"]:
        await audit.write("web_user.note", row.username, audit.describe_changes(before, after, {"note": "备注"}), role=user.role)
    if body.ban_qq is not None and row.qq_id and row.qq_id not in settings.superuser_set:
        await _set_qq_banned(row.qq_id, body.ban_qq, user.role)
    return after


async def _set_qq_banned(qq: str, banned: bool, role: str) -> None:
    try:
        changed = await permissions.set_banned(qq, banned)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if changed:
        await audit.write("qq_user.patch", qq, f"黑名单：{'否 → 是' if banned else '是 → 否'}", role=role)


class PasswordBody(BaseModel):
    password: str = Field(max_length=256)


@router.post("/web-users/{user_id}/password")
async def reset_web_user_password(user_id: int, body: PasswordBody, user=Depends(require_admin)) -> dict[str, Any]:
    row = await web_users.get(user_id)
    if row is None:
        raise HTTPException(404, detail="用户不存在")
    try:
        await web_users.set_password(user_id, body.password)
    except ValueError as e:
        raise HTTPException(400, detail=str(e)) from e
    await audit.write("web_user.password", row.username, "重设密码，所有设备已退出", role=user.role)
    return {"ok": True}


@router.delete("/web-users/{user_id}/qq")
async def unlink_web_user_qq(user_id: int, user=Depends(require_admin)) -> dict[str, Any]:
    res = await web_users.unlink_qq(user_id=user_id)
    if res is None:
        raise HTTPException(404, detail="这个用户没有绑定 QQ")
    await audit.write("web_user.unlink", res[0].username, f"解除 QQ {res[1]}", role=user.role)
    return {"ok": True}


@router.delete("/web-users/{user_id}")
async def delete_web_user(user_id: int, user=Depends(require_admin)) -> dict[str, Any]:
    row = await web_users.remove(user_id)
    if row is None:
        raise HTTPException(404, detail="用户不存在")
    await audit.write("web_user.delete", row.username, f"QQ {row.qq_id}" if row.qq_id else "", role=user.role)
    return {"ok": True}


# ============================================================
# 网站开放内容
# ============================================================


@router.get("/portal")
async def get_portal(user=Depends(require_readonly)) -> dict[str, Any]:
    return {
        "sections": [{**s, "guest_allowed": s["guest"] is not None} for s in portal.SECTIONS],
        "categories": [{"key": c["key"], "label": c["label"]} for c in CATEGORY_META if c["key"] != "admin"],
        "config": await portal.get_config(),
        "register_enabled": bool(settings.web_register_enabled),
    }


class PortalBody(BaseModel):
    sections: dict[str, dict[str, bool]]
    hidden_categories: list[str] = Field(default_factory=list, max_length=50)


@router.put("/portal")
async def save_portal(body: PortalBody, user=Depends(require_admin)) -> dict[str, Any]:
    before = await portal.get_config()
    after = await portal.save_config(body.model_dump())
    await audit.write("portal.update", "", portal.describe(before, after) or "没有变化", role=user.role)
    return after


# ============================================================
# 访问记录与 IP 黑名单
# ============================================================


@router.get("/access-logs")
async def access_logs(
    actor: str = Query("", pattern="^(guest|user|admin)?$"),
    q: str = Query("", max_length=64),
    ip: str = Query("", max_length=45),
    problem: bool = False,
    before_id: int | None = None,
    limit: int = Query(50, ge=1, le=200),
    user=Depends(require_admin),
) -> dict[str, Any]:
    await web_guard.flush_access_logs()
    items = await web_guard.search_access(actor=actor, q=q.strip(), ip=ip.strip(), problem=problem, before_id=before_id, limit=limit)
    return {"items": items, "has_more": len(items) == limit}


@router.get("/security")
async def security_overview(user=Depends(require_admin)) -> dict[str, Any]:
    await web_guard.flush_access_logs()
    return {
        "summary": await web_guard.access_summary(),
        "blocks": await web_guard.list_blocks(),
        "failures": await audit.search(action=web_guard.LOGIN_FAIL, limit=30),
        "proxy_warning": proxy_misconfigured(),
        "your_ip": _own_ip(),
        "admin_ip_allowlist": settings.admin_ip_allowlist,
        "rules": {"max_fails": settings.login_max_fails, "lock_minutes": settings.login_lock_minutes, "auto_ban": settings.login_auto_ban_fails},
        "server_time": utcnow(),
    }


class BlockBody(BaseModel):
    ip: str = Field(min_length=1, max_length=64)
    reason: str = Field(default="", max_length=255)
    hours: int | None = Field(default=None, ge=1, le=87600)


@router.post("/ip-blocks")
async def add_ip_block(body: BlockBody, user=Depends(require_admin)) -> dict[str, Any]:
    try:
        res = await web_guard.add_block(body.ip, reason=body.reason, hours=body.hours, created_by=user.username, own_ip=_own_ip())
    except ValueError as e:
        raise HTTPException(400, detail=str(e)) from e
    length = "永久" if not body.hours else f"{body.hours // 24} 天" if body.hours % 24 == 0 else f"{body.hours} 小时"
    await audit.write("ip_block.add", res["network"], f"{length}；{body.reason}" if body.reason else length, role=user.role)
    return res


@router.delete("/ip-blocks/{block_id}")
async def remove_ip_block(block_id: int, user=Depends(require_admin)) -> dict[str, Any]:
    network = await web_guard.remove_block(block_id)
    if network is None:
        raise HTTPException(404, detail="这条记录不存在")
    await audit.write("ip_block.remove", network, role=user.role)
    return {"ok": True}


# ============================================================
# 操作记录
# ============================================================


@router.get("/audit-logs")
async def list_audit_logs(
    actor: str = Query("", max_length=8),
    q: str = Query("", max_length=64),
    ip: str = Query("", max_length=45),
    before_id: int | None = None,
    limit: int = Query(50, ge=1, le=200),
    user=Depends(require_readonly),
) -> dict[str, Any]:
    items = await audit.search(actor=actor, q=q.strip(), ip=ip.strip(), before_id=before_id, limit=limit)
    if user.role == "readonly":  # IP 和设备属于个人信息，只给管理员看
        items = [{**i, "ip": "", "device": ""} for i in items]
    return {"items": items, "has_more": len(items) == limit}


@router.post("/accounts/{account_id}/logout")
async def logout_account(account_id: int, user=Depends(require_admin)) -> dict[str, Any]:
    """让某个管理员账号的所有设备退出（仅超级管理员，或自己）。"""
    if user.role != "super_admin" and user.id != account_id:
        raise HTTPException(403, detail="权限不足")
    n = await web_sessions.revoke_all(web_sessions.ADMIN, account_id)
    await audit.write("account.logout_all", str(account_id), f"{n} 个设备", role=user.role)
    return {"ok": True, "count": n}

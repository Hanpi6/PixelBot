"""登录、注册、退出与自己的账号。管理员和普通用户用同一个登录入口。"""

from __future__ import annotations

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

import app.database as db
from app.api.dependencies import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    cookie_security,
    current_session,
    get_current_user,
    new_csrf_token,
    verify_csrf,
)
from app.core import request_ctx
from app.core.config.settings import settings
from app.database.models_auth import AdminUser
from app.services import accounts as account_svc
from app.services import audit, web_guard, web_sessions, web_users

router = APIRouter()

Session = Annotated[web_sessions.Current | None, Depends(current_session)]
_BAD_LOGIN = "用户名或密码不正确"
# 同一来源的登录请求排队处理：否则并发请求可以在计数生效前多试很多次密码
_login_locks: dict[str, asyncio.Lock] = {}


class LoginForm(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class RegisterForm(LoginForm):
    website: str = Field(default="", max_length=256)  # 隐藏字段，真人看不到；填了就是自动程序


class SelfAccountForm(BaseModel):
    current_password: str = Field(max_length=256)
    username: str | None = Field(default=None, max_length=64)
    new_password: str | None = Field(default=None, max_length=256)


def _source(request: Request) -> tuple[str, str]:
    info = request_ctx.current()
    if info is not None:
        return info.ip, info.user_agent
    return (request.client.host if request.client else ""), request.headers.get("user-agent") or ""


async def _start_session(request: Request, response: Response, kind: str, account_id: int) -> None:
    ip, ua = _source(request)
    # 每次登录都换新令牌，旧的作废，防止会话固定
    old = await web_sessions.resolve(request.cookies.get(SESSION_COOKIE))
    if old is not None:
        await web_sessions.revoke(old.session_id)
    token = await web_sessions.create(kind, account_id, ip=ip, user_agent=ua)
    common = {"max_age": int(web_sessions.TTL[kind].total_seconds()), "path": "/", "samesite": "lax", "secure": cookie_security(request)}
    response.set_cookie(SESSION_COOKIE, token, httponly=True, **common)
    response.set_cookie(CSRF_COOKIE, new_csrf_token(), httponly=False, **common)


@router.post("/api/auth/login")
async def login(form: LoginForm, request: Request, response: Response) -> dict:
    ip, _ = _source(request)
    name = form.username.strip()
    key = web_guard.ip_key(ip)
    if len(_login_locks) > 2000:
        _login_locks.clear()
    async with _login_locks.setdefault(key, asyncio.Lock()):
        if wait := await web_guard.login_lock_seconds(name, ip):
            raise HTTPException(429, detail=f"登录失败次数过多，请 {(wait + 59) // 60} 分钟后再试")
        async with db.async_session_factory() as session:
            admin = (await session.execute(select(AdminUser).where(AdminUser.username == name))).scalars().first()
        user = None if admin else await web_users.find_by_name(name)
        account = admin or user
        ok = await web_users.verify_async(form.password, account.password_hash if account else None)
        reason = "" if ok else "密码错误" if account else "用户名不存在"
        if ok and admin and not web_guard.admin_ip_allowed(ip):
            ok, reason = False, "IP 不在管理员允许范围内"
        if ok and admin and not admin.is_active:
            ok, reason = False, "管理员账号已停用"
        if not ok:
            # 有人会把密码误输到用户名框，格式不对的内容不记录
            shown = name if account_svc.USERNAME_RE.fullmatch(name) else "（格式不正确）"
            await audit.write(web_guard.LOGIN_FAIL, "管理员账号" if admin else "", reason, username=shown, actor="guest")
            await web_guard.after_login_failure(ip)
            raise HTTPException(401, detail=_BAD_LOGIN)
        if user and not user.is_active:  # 密码正确才告知停用原因
            await audit.write("auth.login_suspended", "", user.suspend_reason, username=user.username, actor="user", account_id=user.id)
            raise HTTPException(403, detail="这个账号已被停用" + (f"：{user.suspend_reason}" if user.suspend_reason else ""))
        kind = web_sessions.ADMIN if admin else web_sessions.USER
        await _start_session(request, response, kind, account.id)
        if user:
            await web_users.touch_login(user.id, ip)
        await audit.write(web_guard.LOGIN_OK, "", "", username=account.username, role=admin.role if admin else "", actor=kind, account_id=account.id)
    return {"role": admin.role if admin else "user", "username": account.username, "home": "/dashboard" if admin else "/"}


@router.post("/api/auth/register")
async def register(form: RegisterForm, request: Request, response: Response) -> dict:
    if not settings.web_register_enabled:
        raise HTTPException(403, detail="现在没有开放注册")
    ip, _ = _source(request)
    if form.website:
        raise HTTPException(400, detail="注册失败，请刷新页面再试")
    try:
        user = await web_users.register(form.username, form.password, ip=ip)
    except ValueError as e:
        raise HTTPException(400, detail=str(e)) from e
    await _start_session(request, response, web_sessions.USER, user.id)
    await web_users.touch_login(user.id, ip)
    await audit.write("user.register", user.username, "", username=user.username, actor="user", account_id=user.id)
    return {"role": "user", "username": user.username, "home": "/"}


@router.post("/api/auth/logout", dependencies=[Depends(verify_csrf)])
async def logout(request: Request, response: Response, current: Session) -> dict:
    if current is not None:
        await web_sessions.revoke(current.session_id)
        await audit.write("auth.logout", username=current.account.username, actor=current.kind, account_id=current.account.id)
    secure = cookie_security(request)
    response.delete_cookie(SESSION_COOKIE, path="/", secure=secure, httponly=True, samesite="lax")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=secure, samesite="lax")
    return {"ok": True}


@router.get("/api/auth/csrf")
async def csrf_token(request: Request, response: Response, current: Session) -> dict:
    """为已有会话补齐 CSRF Cookie（页面加载时调用）。"""
    if current is None:
        raise HTTPException(401, detail="未登录或会话已过期")
    token = request.cookies.get(CSRF_COOKIE) or ""
    if len(token) < 20:
        token = new_csrf_token()
    response.set_cookie(
        CSRF_COOKIE, token, max_age=int(web_sessions.TTL[current.kind].total_seconds()), path="/", httponly=False, samesite="lax", secure=cookie_security(request)
    )
    return {"csrf_token": token}


@router.get("/api/auth/sessions")
async def my_sessions(current: Session) -> dict:
    """自己账号登录中的设备。"""
    if current is None:
        raise HTTPException(401, detail="未登录或会话已过期")
    return {"items": await web_sessions.list_for(current.kind, current.account.id, current.session_id)}


@router.delete("/api/auth/sessions/{session_id}", dependencies=[Depends(verify_csrf)])
async def revoke_session(session_id: int, current: Session) -> dict:
    if current is None:
        raise HTTPException(401, detail="未登录或会话已过期")
    if not await web_sessions.revoke(session_id, kind=current.kind, account_id=current.account.id):
        raise HTTPException(404, detail="这个设备已经退出")
    await audit.write("auth.session_revoke", f"会话 {session_id}")
    return {"ok": True}


@router.patch("/api/auth/account", dependencies=[Depends(verify_csrf)])
async def update_self_account(body: SelfAccountForm, current: Session, user=Depends(get_current_user)) -> dict:
    """管理员修改自己的用户名或密码（需要当前密码）。"""
    try:
        res = await account_svc.change_self(user.id, current_password=body.current_password, username=body.username, new_password=body.new_password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    changed = res.get("changed") or []
    if "password" in changed:
        await web_sessions.revoke_all(web_sessions.ADMIN, user.id, keep=current.session_id if current else None)
    labels = {"username": "用户名", "password": "密码"}
    names = "、".join(labels.get(c, c) for c in changed)
    await account_svc.write_audit(res["username"], res["role"], "account.self_update", res["username"], f"修改了{names}")
    return {
        "ok": True,
        "user": {"id": res["id"], "username": res["username"], "role": res["role"]},
        "changed": changed,
        "note": f"已更新：{names}。其他设备上的登录已退出" if "password" in changed else f"已更新：{names}",
    }


@router.get("/api/auth/me")
async def me(user=Depends(get_current_user)) -> dict:
    """当前登录的管理员。"""
    return {"username": user.username, "role": user.role}

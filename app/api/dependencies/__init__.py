"""Web 后台认证与权限依赖。"""

from __future__ import annotations

import hmac
import secrets
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Request, status
from sqlalchemy import select

from app.api.middleware import SESSION_COOKIE
from app.core.config.settings import settings
from app.core import request_ctx
from app.core.security import check_permission, hash_password
import app.database as db_module
from app.database.models_auth import AdminUser, UserRole
from app.services import web_guard, web_sessions

CSRF_COOKIE = "qqbot_csrf"
CSRF_HEADER = "X-CSRF-Token"
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def cookie_security(request: Request | None) -> bool:
    """HTTPS（或可信反代声明 https）下为 Cookie 加 Secure。"""
    if request is None:
        return False
    if request.url.scheme == "https":
        return True
    proto = str(request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return proto == "https" and web_guard.from_trusted_proxy(request.client.host if request.client else None)


async def verify_csrf(request: Request) -> None:
    """双提交 Cookie CSRF 校验：写操作必须携带与 Cookie 一致的 X-CSRF-Token 头。"""
    if request.method.upper() in _SAFE_METHODS:
        return
    cookie_val = request.cookies.get(CSRF_COOKIE) or ""
    header_val = request.headers.get(CSRF_HEADER) or ""
    if not cookie_val or not header_val or not hmac.compare_digest(cookie_val, header_val):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF 校验失败（缺少或无效 X-CSRF-Token，请刷新页面重新登录）",
        )


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="未登录或会话已过期",
        headers={"HX-Redirect": "/login"},
    )


async def current_session(session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None) -> web_sessions.Current | None:
    """当前会话；中间件已识别过时直接使用，避免重复查询。"""
    info = request_ctx.current()
    return info.account if info is not None else await web_sessions.resolve(session)


async def get_current_user(
    current: Annotated[web_sessions.Current | None, Depends(current_session)],
) -> AdminUser:
    """当前登录的管理员。普通用户的会话在这里等同于未登录。"""
    if current is None or current.kind != web_sessions.ADMIN:
        raise _unauthorized()
    return current.account


def require_role(role: str):
    """返回一个权限校验依赖，要求当前用户至少具备指定角色。"""

    async def _dep(user: Annotated[AdminUser, Depends(get_current_user)]) -> AdminUser:
        if not check_permission(role, user.role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"权限不足，需要 {role}",
            )
        return user

    return _dep


# 预定义依赖
require_super_admin = require_role(UserRole.SUPER_ADMIN.value)
require_admin = require_role(UserRole.ADMIN.value)
require_readonly = require_role(UserRole.READONLY.value)


async def ensure_initial_admin() -> None:
    """确保存在初始超级管理员（从 .env 配置创建）。"""
    async with db_module.async_session_factory() as db:
        result = await db.execute(
            select(AdminUser.id).where(AdminUser.role == UserRole.SUPER_ADMIN.value).limit(1)
        )
        if result.scalar_one_or_none() is not None:
            return
        username = settings.web_admin_user
        password = settings.web_admin_password
        if not password or password == "change-me":
            # 未配置密码时不自动创建，避免用弱密码
            return
        admin = AdminUser(
            username=username,
            password_hash=hash_password(password),
            role=UserRole.SUPER_ADMIN.value,
        )
        db.add(admin)
        await db.commit()

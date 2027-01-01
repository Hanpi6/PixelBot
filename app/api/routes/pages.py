"""页面路由：对外网站、登录、注册与管理后台。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.api.dependencies import current_session, require_readonly
from app.api.templates_config import admin_pages, portal_pages, templates
from app.core.config.settings import settings
from app.services import portal, web_sessions

router = APIRouter(include_in_schema=False)

# 页面里带有静态文件的版本号，必须每次重新获取
_NO_STORE = {"Cache-Control": "no-store"}
Session = Annotated[web_sessions.Current | None, Depends(current_session)]


def _go(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303, headers=_NO_STORE)


@router.get("/", response_class=HTMLResponse)
async def portal_page(request: Request, current: Session):
    """对外网站。访客和普通用户只会拿到自己能看的页面文件。"""
    if current is not None and current.kind == web_sessions.ADMIN:
        return _go("/dashboard")
    keys = await portal.visible("user" if current else "guest")
    if current is None and not keys:
        return _go("/login")
    pages = portal_pages([*keys, "account"] if current else keys)
    return templates.TemplateResponse(request, "app.html", {"mode": "portal", "pages": pages}, headers=_NO_STORE)


async def _auth_page(request: Request, current: web_sessions.Current | None, register: bool):
    if current is not None:
        return _go("/")
    if register and not settings.web_register_enabled:
        return _go("/login")
    context = {
        "register": register,
        "can_register": settings.web_register_enabled,
        "has_public": bool(await portal.visible("guest")),
        "access_days": settings.access_log_keep_days,
    }
    return templates.TemplateResponse(request, "login.html", context, headers=_NO_STORE)


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, current: Session):
    return await _auth_page(request, current, False)


@router.get("/register", response_class=HTMLResponse)
async def register_page(request: Request, current: Session):
    return await _auth_page(request, current, True)


@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard_page(request: Request, user=Depends(require_readonly)):
    return templates.TemplateResponse(request, "app.html", {"mode": "admin", "pages": admin_pages()}, headers=_NO_STORE)


@router.get("/usage-docs", response_class=HTMLResponse)
async def usage_docs(request: Request, user=Depends(require_readonly)):
    """管理员使用说明正文（HTML 片段），由后台「使用说明」页加载。"""
    return templates.TemplateResponse(request, "_usage_docs.html", {}, headers=_NO_STORE)

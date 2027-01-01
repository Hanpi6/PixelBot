"""网站入口防护（纯 ASGI 中间件）。

每个请求依次经过：来源 IP → 黑名单 → 频率限制 → 跨站请求拦截 → 识别账号 →
管理员区域门禁 → 安全响应头 → 访问记录。

管理员接口自身也有权限依赖，这里是额外的一层：以后新增管理接口忘了写权限检查，
访客和普通用户依然进不来。
"""

from __future__ import annotations

import posixpath
import secrets
import time
from http.cookies import CookieError, SimpleCookie

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response

from app.core import request_ctx
from app.core.timeutil import utcnow
from app.services import audit, web_guard, web_sessions

SESSION_COOKIE = "qqbot_session"
_SAFE = {"GET", "HEAD", "OPTIONS"}
_MAX_BODY = 1024 * 1024
# 仅管理员可访问的路径（含其下所有子路径）
ADMIN_AREAS = ("/api/admin", "/api/dashboard", "/dashboard", "/usage-docs", "/static/admin/pages")
_SKIP_LOG = ("/static/", "/api/health")

_CSP = (
    "default-src 'self'; script-src 'self' 'nonce-{nonce}'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)

_unproxied_public_access = False


def proxy_misconfigured() -> bool:
    """反向代理没有传来访客 IP：所有人看起来都来自服务器本机，黑名单和锁定会失效。"""
    return _unproxied_public_access


def _clean(path: str) -> str:
    """规范化路径，防止用 //、/./、/../ 或反斜杠绕过判断。"""
    return posixpath.normpath("/" + path.replace("\\", "/").lstrip("/")).lower()


def is_admin_area(path: str) -> bool:
    clean = _clean(path)
    return any(clean == a or clean.startswith(a + "/") for a in ADMIN_AREAS)


def _source_ip(peer: str | None, headers: Headers) -> str:
    global _unproxied_public_access
    forwarded = ",".join(headers.getlist("x-forwarded-for"))
    ip = web_guard.client_ip(peer, forwarded)
    host = (headers.get("host") or "").rsplit(":", 1)[0].strip("[]").lower()
    if forwarded:
        _unproxied_public_access = False
    elif web_guard.is_local(ip) and host not in ("localhost", "127.0.0.1", "::1"):
        # 用域名访问却显示来自本机：代理漏传了访客 IP。不能把这些人当成本机
        _unproxied_public_access = True
        return web_guard.UNKNOWN_IP
    return ip


def _session_cookie(headers: Headers) -> str:
    try:
        morsel = SimpleCookie(headers.get("cookie") or "").get(SESSION_COOKIE)
    except CookieError:
        return ""
    return morsel.value if morsel else ""


async def _identify(info: request_ctx.RequestInfo, token: str) -> None:
    current = await web_sessions.resolve(token)
    if current is None:
        return
    if current.kind == web_sessions.ADMIN and (
        not web_guard.admin_ip_allowed(info.ip) or current.user_agent != info.user_agent[:255]
    ):
        return  # 管理员会话换了设备，或 IP 不在允许范围内：视为未登录
    info.account = current
    info.actor, info.account_id = current.kind, current.account.id
    info.username, info.session_id = current.account.username, current.session_id


def _deny(wants_json: bool, status: int, message: str) -> Response:
    if wants_json:
        return JSONResponse({"detail": message}, status_code=status)
    return PlainTextResponse(message, status_code=status)


class SecurityMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def _gate(self, scope, headers: Headers, info: request_ctx.RequestInfo) -> tuple[Response | None, bool]:
        """返回（拦截响应, 是否写访问记录）。"""
        path, method = scope["path"], scope["method"].upper()
        as_json = _clean(path).startswith("/api")
        noted = web_guard.should_note
        if await web_guard.is_blocked(info.ip):
            return _deny(as_json, 403, "你的 IP 已被限制访问"), noted(info.ip)
        static = path.startswith("/static/")
        if not static and not web_guard.is_local(info.ip) and info.ip != web_guard.UNKNOWN_IP and not web_guard.request_limiter.allow(web_guard.ip_key(info.ip)):
            return _deny(as_json, 429, "访问太频繁，请过一分钟再试"), noted(info.ip)
        if method not in _SAFE:
            if headers.get("sec-fetch-site") in ("cross-site", "same-site"):
                return _deny(as_json, 403, "已拦截来自其他网站的请求"), True
            length = headers.get("content-length") or "0"
            if not length.isdigit() or int(length) > _MAX_BODY:
                return _deny(as_json, 413, "提交的内容太大"), True
        admin_area = is_admin_area(path)
        if not static or admin_area:
            await _identify(info, _session_cookie(headers))
        if admin_area and info.actor != "admin":
            if static:
                return _deny(False, 404, "Not Found"), False
            if info.actor == "user" and noted(f"denied:{info.ip}"):
                await audit.write("access.denied", path[:128], f"{method}，普通账号尝试访问管理员后台")
            if as_json:
                return _deny(True, 403 if info.actor == "user" else 401, "需要管理员账号" if info.actor == "user" else "未登录或会话已过期"), True
            return RedirectResponse("/" if info.actor == "user" else "/login", status_code=303), True
        return None, not static

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        peer = (scope.get("client") or (None,))[0]
        ua = headers.get("user-agent") or ""
        info = request_ctx.RequestInfo(
            ip=_source_ip(peer, headers),
            user_agent=ua,
            device=web_guard.describe_device(ua),
            nonce=secrets.token_urlsafe(16),
        )
        started, status = time.perf_counter(), 500

        async def send_wrapped(message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                out = MutableHeaders(scope=message)
                out["X-Content-Type-Options"] = "nosniff"
                out["Referrer-Policy"] = "same-origin"
                out["X-Frame-Options"] = "DENY"
                out["Content-Security-Policy"] = _CSP.format(nonce=info.nonce)
                if scope["path"].startswith("/api/"):
                    out.setdefault("Cache-Control", "no-store")
            await send(message)

        token = request_ctx.bind(info)
        log = True
        try:
            blocked, log = await self._gate(scope, headers, info)
            if blocked is not None:
                await blocked(scope, receive, send_wrapped)
                return
            await self.app(scope, receive, send_wrapped)
            # 兜底：任何成功的写操作都要留下操作记录，即使接口里忘了写
            if scope["method"].upper() not in _SAFE and status < 400 and info.account and not info.audited and not scope["path"].endswith(("preview", "/cards/pack")):  # 预览不算；资源包一段一段上传，收完才记一次
                await audit.write("http.write", scope["path"][:128], scope["method"])
        finally:
            quiet = info.actor == "admin" and headers.get("x-auto-refresh") == "1" and scope["method"] == "GET" and status < 400
            if log and not quiet and not scope["path"].startswith(_SKIP_LOG):
                web_guard.record_access(
                    created_at=utcnow(),
                    actor=info.actor,
                    account_id=info.account_id,
                    username=info.username,
                    session_id=info.session_id,
                    ip=info.ip,
                    device=info.device,
                    user_agent=ua[:255],
                    method=scope["method"][:8],
                    path=scope["path"][:200],
                    status=status,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
            request_ctx.unbind(token)

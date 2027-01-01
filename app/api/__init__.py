"""Web 管理后台入口（FastAPI）。

整合认证、Dashboard、各管理模块路由，挂载 Jinja2 模板与静态资源。
"""

from __future__ import annotations

import asyncio

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.dependencies import ensure_initial_admin, require_readonly
from app.api.middleware import SecurityMiddleware
from app.api.routes import admin, admin_security, auth, dashboard, pages, portal
from app.api.templates_config import STATIC_DIR
from app.core.config.settings import settings
from app.core.lifecycle import shutdown, startup
from app.database import init_db
from app.services import web_guard

# 不对外提供接口文档，避免把全部管理接口列给访客看
app = FastAPI(title=settings.app_name, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SecurityMiddleware)
_background: list[asyncio.Task] = []


@app.exception_handler(RequestValidationError)
async def _invalid_input(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """只返回哪一项有问题，不把提交的内容（可能是密码）原样带回。"""
    return JSONResponse({"detail": [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]}, status_code=422)


# 静态资源
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.on_event("startup")
async def _startup() -> None:
    await startup()
    await init_db()
    await ensure_initial_admin()
    try:
        from app.services import app_settings

        await app_settings.refresh_from_db()
    except Exception:  # noqa: BLE001
        pass
    _background.append(asyncio.create_task(web_guard.flush_loop()))


@app.on_event("shutdown")
async def _shutdown() -> None:
    for task in _background:
        task.cancel()
    await web_guard.flush_access_logs()
    await shutdown()


# 注册路由
app.include_router(auth.router)
app.include_router(dashboard.router, dependencies=[Depends(require_readonly)])
app.include_router(admin.router, dependencies=[Depends(require_readonly)])
app.include_router(admin_security.router, dependencies=[Depends(require_readonly)])
app.include_router(portal.router)
app.include_router(pages.router)


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> FileResponse:
    """直接打开图片等没有写图标的页面时，浏览器会来这里找。"""
    return FileResponse(f"{STATIC_DIR}/favicon.svg", media_type="image/svg+xml")


@app.get("/api/health")
async def health() -> dict:
    return {"status": "ok"}


def main() -> None:
    import uvicorn

    uvicorn.run(
        "app.api:app",
        host=settings.app_host,
        port=settings.app_port,
        proxy_headers=False,  # 来源 IP 由 SecurityMiddleware 按 TRUSTED_PROXIES 判断
        server_header=False,
        reload=not settings.is_production,
    )


if __name__ == "__main__":
    main()

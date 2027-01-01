"""模板与静态资源配置（独立模块，避免循环导入）。"""

from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.templating import Jinja2Templates

from app.core import request_ctx
from app.core.timeutil import zone_name

BASE_DIR = Path(__file__).resolve().parents[2]
FRONTEND_DIR = BASE_DIR / "frontend"

templates = Jinja2Templates(directory=str(FRONTEND_DIR / "templates"))
STATIC_DIR = str(FRONTEND_DIR / "static")

_versions: dict[str, tuple[int, str]] = {}


def asset(path: str) -> str:
    """静态文件地址，附带内容哈希：文件一变地址就变，部署后浏览器不会继续用旧文件。"""
    file = Path(STATIC_DIR) / path
    mtime = file.stat().st_mtime_ns
    cached = _versions.get(path)
    if cached is None or cached[0] != mtime:
        cached = (mtime, hashlib.sha256(file.read_bytes()).hexdigest()[:10])
        _versions[path] = cached
    return f"/static/{path}?v={cached[1]}"


def admin_pages() -> list[str]:
    """后台页面脚本：static/admin/pages 下的每个 .js 就是一个页面，放进去即自动加载。"""
    pages = sorted((Path(STATIC_DIR) / "admin" / "pages").glob("*.js"))
    return [asset(f"admin/pages/{p.name}") for p in pages]


def portal_pages(keys: list[str]) -> list[str]:
    """对外网站的页面脚本：只列出允许看到的栏目（static/portal/pages/<key>.js）。"""
    folder = Path(STATIC_DIR) / "portal" / "pages"
    return [asset(f"portal/pages/{k}.js") for k in keys if (folder / f"{k}.js").is_file()]


def csp_nonce() -> str:
    """当前请求的一次性标记；只有带这个标记的内联脚本才会被浏览器执行。"""
    info = request_ctx.current()
    return info.nonce if info else ""


templates.env.globals.update(asset=asset, csp_nonce=csp_nonce, zone_name=zone_name)

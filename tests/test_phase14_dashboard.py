"""Phase 14：管理后台前端与后端的衔接。"""

from __future__ import annotations

import os
import re
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from app.api import templates_config
from app.api.dependencies import require_readonly
from app.api.routes import admin, admin_security, auth, dashboard, pages, portal

ADMIN = Path(templates_config.STATIC_DIR) / "admin"
TEMPLATES = ("app.html", "login.html", "_theme.html", "_usage_docs.html", "_public_docs.html")
PORTAL = Path(templates_config.STATIC_DIR) / "portal"
SCRIPTS = sorted([*ADMIN.rglob("*.js"), *PORTAL.rglob("*.js")])


@pytest.fixture
def app() -> FastAPI:
    app = FastAPI()
    for r in (pages, admin, admin_security, auth, dashboard, portal):
        app.include_router(r.router)
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_pages_render_with_versioned_assets(app, temp_db):
    app.dependency_overrides[require_readonly] = lambda: None
    async with _client(app) as c:
        got = [await c.get(url) for url in ("/login", "/register", "/", "/dashboard")]
    for r in got:
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-store"
        assert re.search(r"/static/admin/admin\.css\?v=[0-9a-f]{10}", r.text)
    listed = re.findall(r"/static/(admin/pages/[\w-]+\.js)\?v=", got[3].text)
    assert sorted(listed) == sorted(f"admin/pages/{p.name}" for p in (ADMIN / "pages").glob("*.js"))
    # 访客拿到的页面里只有公开栏目，不含任何后台文件
    assert re.findall(r"/static/([\w/-]+\.js)\?v=", got[2].text.split("__APP__")[1])[:-1] == ["portal/pages/docs.js", "portal/pages/commands.js"]
    assert "admin/pages" not in got[2].text


async def test_usage_docs_requires_login_and_renders(app):
    async with _client(app) as c:
        assert (await c.get("/usage-docs")).status_code == 401
        app.dependency_overrides[require_readonly] = lambda: None
        text = (await c.get("/usage-docs")).text
    assert "{{ x|num(1) }}" in text and "{%" in text  # 模板语法示例要原样显示
    ids = re.findall(r'<section class="section" id="(doc-[\w-]+)">', text)
    assert len(ids) == len(set(ids)) >= 10


def test_new_page_file_is_picked_up(tmp_path, monkeypatch):
    (tmp_path / "admin" / "pages").mkdir(parents=True)
    page = tmp_path / "admin" / "pages" / "reminders.js"
    page.write_text("export default {}", encoding="utf-8")
    monkeypatch.setattr(templates_config, "STATIC_DIR", str(tmp_path))
    monkeypatch.setattr(templates_config, "_versions", {})
    first = templates_config.admin_pages()
    assert len(first) == 1 and "/static/admin/pages/reminders.js?v=" in first[0]
    page.write_text("export default { changed: true }", encoding="utf-8")
    os.utime(page, ns=(page.stat().st_atime_ns, page.stat().st_mtime_ns + 10**9))  # Linux 上两次写入太快时修改时间会一样
    assert templates_config.admin_pages() != first  # 内容变了地址就变


def test_page_ids_are_unique_and_aliases_free():
    ids = [re.search(r"\bid: '([\w-]+)'", p.read_text(encoding="utf-8")).group(1) for p in (ADMIN / "pages").glob("*.js")]
    assert len(ids) == len(set(ids))
    # 旧后台的每个标签页都要有去处
    old = (
        "overview docs skyblock mayor custom commands outputs subs monitor notify users groups players settings tasks db system audit"
    )
    assert set(old.split()) <= set(ids)
    assert "aliases: ['account']" in (ADMIN / "pages" / "accounts.js").read_text(encoding="utf-8")


def test_every_api_used_by_frontend_exists(app):
    """页面里写的接口地址都能对上后端路由，避免改名后前端悄悄失效。"""
    routes = {re.sub(r"\{[^}]+\}", "*", p) for p in app.openapi()["paths"]}

    def exists(url: str) -> bool:
        want = url.strip("/").split("/")
        return any(
            len(parts := r.strip("/").split("/")) == len(want)
            and all(a == b or "*" in (a, b) for a, b in zip(parts, want, strict=True))
            for r in routes
        )

    checked = 0
    for script in SCRIPTS:
        src = script.read_text(encoding="utf-8")
        base = re.search(r"const BASE = '([^']+)'", src)
        body = src.replace(base.group(0), "") if base else src  # BASE 本身只是前缀
        for raw in re.findall(r"['`]((?:/api/|\$\{BASE\})[^'`\s]*)", body):
            url = raw.replace("${BASE}", base.group(1) if base else "")
            url = re.sub(r"\$\{[^}]*\}", "*", url)
            url = re.split(r"\?|\$\{", url)[0].rstrip("/")  # 去掉查询参数
            assert exists(url), f"{script.name} 调用了不存在的接口：{raw}"
            checked += 1
    assert checked > 70


def test_no_external_assets_or_html_injection():
    for f in [*SCRIPTS, ADMIN / "admin.css", *(templates_config.FRONTEND_DIR / "templates" / n for n in TEMPLATES)]:
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"""(src|href)=["']https?://[^"']+\.(js|css|woff2?)""", text), f.name
        assert "@import" not in text, f.name
        # 只有自己写的说明正文可以作为 HTML 插入
        assert text.count("innerHTML") == (1 if f.name == "docs.js" else 0), f.name


async def test_monitor_metric_can_be_changed_and_keeps_other_filters(temp_db, monkeypatch):
    from app.services import monitoring

    app = FastAPI()
    app.include_router(admin.router)

    class User:
        id, username, role = 1, "t", "super_admin"

    from app.api.dependencies import get_current_user, require_admin

    for dep in (get_current_user, require_readonly, require_admin):
        app.dependency_overrides[dep] = lambda: User()
    rid = await monitoring.create_rule("bazaar", "COAL", "below", 5, extra_filters={"metric": "buy_price", "star": 5})
    async with _client(app) as c:
        c.cookies.set("qqbot_csrf", "x")
        c.headers["X-CSRF-Token"] = "x"
        r = await c.patch(f"/api/admin/monitor/rules/{rid}", json={"metric": "weekly_volume"})
        assert r.status_code == 200, r.text
        assert monitoring.parse_filters(r.json()["extra_filters"]) == {"metric": "weekly_volume", "star": 5}
        assert (await c.patch(f"/api/admin/monitor/rules/{rid}", json={"metric": "nope"})).status_code == 400
        assert (await c.patch("/api/admin/monitor/rules/999", json={"metric": "buy_price"})).status_code == 404

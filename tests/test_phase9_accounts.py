"""后台账号与密码管理测试：自助改用户名/密码、超级管理员账号 CRUD、保护规则。"""

from __future__ import annotations

import httpx
import pytest


@pytest.fixture
async def app_client(temp_db):
    from fastapi import FastAPI

    import app.database as db
    from app.api.routes import admin as admin_route
    from app.api.routes import admin_security
    from app.api.routes import auth as auth_route
    from app.core.security import hash_password
    from app.database.models_auth import AdminUser

    async with db.async_session_factory() as s:
        s.add(
            AdminUser(
                username="rootadmin",
                password_hash=hash_password("rootpass123"),
                role="super_admin",
            )
        )
        await s.commit()

    app = FastAPI()
    app.include_router(auth_route.router)
    app.include_router(admin_route.router)
    app.include_router(admin_security.router)
    transport = httpx.ASGITransport(app=app)

    async def login(client: httpx.AsyncClient, username: str, password: str):
        return await client.post("/api/auth/login", json={"username": username, "password": password})

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as root:
        r = await login(root, "rootadmin", "rootpass123")
        assert r.status_code == 200, r.text
        yield root, app, transport

    from app.services import app_settings

    await app_settings.refresh_from_db()


def _csrf(client: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("qqbot_csrf") or ""}


async def test_self_account_change_username_password(app_client):
    root, app, transport = app_client
    # 当前密码错误
    r = await root.patch(
        "/api/auth/account",
        json={"current_password": "wrong", "new_password": "newpass123"},
        headers=_csrf(root),
    )
    assert r.status_code == 400 and "当前密码" in r.json()["detail"]
    # 缺 CSRF
    r = await root.patch("/api/auth/account", json={"current_password": "rootpass123", "username": "root2"})
    assert r.status_code == 403
    # 弱密码 / 非法用户名
    r = await root.patch(
        "/api/auth/account",
        json={"current_password": "rootpass123", "new_password": "short"},
        headers=_csrf(root),
    )
    assert r.status_code == 400
    r = await root.patch(
        "/api/auth/account",
        json={"current_password": "rootpass123", "username": "a b"},
        headers=_csrf(root),
    )
    assert r.status_code == 400
    # 未变化
    r = await root.patch(
        "/api/auth/account",
        json={"current_password": "rootpass123", "username": "rootadmin"},
        headers=_csrf(root),
    )
    assert r.status_code == 400

    # 同时修改用户名与密码
    r = await root.patch(
        "/api/auth/account",
        json={"current_password": "rootpass123", "username": "rootnew", "new_password": "newpass456"},
        headers=_csrf(root),
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["user"]["username"] == "rootnew" and set(d["changed"]) == {"username", "password"}
    # 当前会话仍有效，me 显示新用户名
    r = await root.get("/api/auth/me")
    assert r.status_code == 200 and r.json()["username"] == "rootnew"

    # 新凭据可登录，旧凭据失败
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c2:
        r = await c2.post("/api/auth/login", json={"username": "rootnew", "password": "newpass456"})
        assert r.status_code == 200, r.text
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c3:
        r = await c3.post("/api/auth/login", json={"username": "rootadmin", "password": "rootpass123"})
        assert r.status_code == 401

    r = await root.get("/api/admin/audit-logs?limit=20")
    assert any(a["action"] == "account.self_update" for a in r.json()["items"])


async def test_admin_account_crud_and_guards(app_client):
    from app.services import accounts as account_svc

    root, app, transport = app_client
    h = _csrf(root)

    # 创建账号 + 校验
    r = await root.post(
        "/api/admin/accounts",
        json={"username": "editor", "password": "editorpass1", "role": "admin"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    editor_id = r.json()["id"]
    assert r.json()["username"] == "editor" and r.json()["role"] == "admin" and "password_hash" not in r.text
    r = await root.post(
        "/api/admin/accounts",
        json={"username": "editor", "password": "editorpass1", "role": "admin"},
        headers=h,
    )
    assert r.status_code == 400
    r = await root.post(
        "/api/admin/accounts", json={"username": "x", "password": "12345678"}, headers=h
    )
    assert r.status_code == 400
    r = await root.post(
        "/api/admin/accounts",
        json={"username": "weakpw", "password": "123", "role": "admin"},
        headers=h,
    )
    assert r.status_code == 400
    r = await root.post(
        "/api/admin/accounts",
        json={"username": "badrole", "password": "goodpass123", "role": "owner"},
        headers=h,
    )
    assert r.status_code == 400

    # 非超级管理员不能管理账号
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ed:
        r = await ed.post("/api/auth/login", json={"username": "editor", "password": "editorpass1"})
        assert r.status_code == 200
        r = await ed.get("/api/admin/accounts")
        assert r.status_code == 403
        r = await ed.post(
            "/api/admin/accounts",
            json={"username": "nope", "password": "goodpass123", "role": "admin"},
            headers=_csrf(ed),
        )
        assert r.status_code == 403

    # 列表
    r = await root.get("/api/admin/accounts")
    assert r.status_code == 200
    data = r.json()
    items = {x["username"]: x for x in data["items"]}
    assert any(x["value"] == "readonly" for x in data["roles"])
    assert items["editor"]["is_self"] is False
    me_item = next(x for x in data["items"] if x["is_self"])
    assert me_item["username"] == "rootadmin"

    # 修改角色/重置密码/改用户名
    r = await root.patch(
        f"/api/admin/accounts/{editor_id}",
        json={"role": "readonly", "password": "resetpass99", "username": "editor2"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "readonly" and r.json()["username"] == "editor2"
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ed2:
        r = await ed2.post("/api/auth/login", json={"username": "editor2", "password": "resetpass99"})
        assert r.status_code == 200 and r.json()["role"] == "readonly"
        r = await ed2.get("/api/admin/custom-commands")  # readonly 可读
        assert r.status_code == 200

    # 启用/停用：停用后无法登录
    r = await root.patch(f"/api/admin/accounts/{editor_id}", json={"is_active": False}, headers=h)
    assert r.status_code == 200 and r.json()["is_active"] is False
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ed3:
        r = await ed3.post("/api/auth/login", json={"username": "editor2", "password": "resetpass99"})
        assert r.status_code == 401

    # 不能修改/停用/删除自己
    self_id = next(x["id"] for x in (await root.get("/api/admin/accounts")).json()["items"] if x["is_self"])
    r = await root.patch(f"/api/admin/accounts/{self_id}", json={"role": "admin"}, headers=h)
    assert r.status_code == 400
    r = await root.patch(f"/api/admin/accounts/{self_id}", json={"is_active": False}, headers=h)
    assert r.status_code == 400
    r = await root.delete(f"/api/admin/accounts/{self_id}", headers=h)
    assert r.status_code == 400

    # 至少保留一个启用的超级管理员（服务层校验）
    with pytest.raises(ValueError):
        await account_svc.delete_account(self_id, self_id=None)
    with pytest.raises(ValueError):
        await account_svc.update_account(self_id, role="admin", self_id=None)

    # 删除普通账号
    r = await root.delete(f"/api/admin/accounts/{editor_id}", headers=h)
    assert r.status_code == 200
    r = await root.delete(f"/api/admin/accounts/{editor_id}", headers=h)
    assert r.status_code == 404

    # 审计日志
    r = await root.get("/api/admin/audit-logs?limit=30")
    actions = {a["action"] for a in r.json()["items"]}
    assert {"account.create", "account.patch", "account.delete"} <= actions
    assert "resetpass99" not in r.text

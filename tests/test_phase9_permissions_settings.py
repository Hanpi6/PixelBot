"""Phase 9：运行时配置（API Key 脱敏）、QQ/群访问控制、功能开关、审计日志测试。"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest


class FakeEvent:
    def __init__(self, user_id: str, group_id: str | None = None):
        self.user_id = user_id
        self.group_id = group_id

    def get_user_id(self) -> str:
        return self.user_id


async def test_app_settings_secret_mask_override_and_reset(temp_db):
    from app.core.config.settings import settings
    from app.services import app_settings

    # 清空表与内存覆盖状态；记录基线（本地 .env 可能已配置 key）
    await app_settings.refresh_from_db()
    base_key = settings.hypixel_api_key
    base_budget = settings.traffic_budget_mb_per_day
    # 非敏感数值设置
    r = await app_settings.set_setting("traffic_budget_mb_per_day", 42)
    assert r["ok"] and settings.traffic_budget_mb_per_day == 42
    items = {x["key"]: x for x in await app_settings.list_settings_masked()}
    assert items["traffic_budget_mb_per_day"]["value"] == 42 and items["traffic_budget_mb_per_day"]["override"] is True
    with pytest.raises(ValueError):
        await app_settings.set_setting("traffic_budget_mb_per_day", -1)
    with pytest.raises(ValueError):
        await app_settings.set_setting("group_access_mode", "invalid")

    # 敏感密钥：只返回掩码，更新留空保持不变
    await app_settings.set_setting("hypixel_api_key", "secret-test-key-123456")
    items = {x["key"]: x for x in await app_settings.list_settings_masked()}
    s = items["hypixel_api_key"]
    assert s["configured"] is True and s["value"] == "••••••" and "secret-test-key" not in str(s)
    assert settings.hypixel_api_key == "secret-test-key-123456"
    r = await app_settings.set_setting("hypixel_api_key", "")
    assert r.get("unchanged") is True and settings.hypixel_api_key == "secret-test-key-123456"
    r = await app_settings.set_setting("hypixel_api_key", "••••••")
    assert r.get("unchanged") is True

    # 重置恢复默认
    await app_settings.reset_setting("hypixel_api_key")
    await app_settings.reset_setting("traffic_budget_mb_per_day")
    assert settings.hypixel_api_key == base_key
    assert settings.traffic_budget_mb_per_day == base_budget
    items = {x["key"]: x for x in await app_settings.list_settings_masked()}
    assert items["hypixel_api_key"]["configured"] == bool(base_key)
    assert items["traffic_budget_mb_per_day"]["override"] is False


async def test_access_control_whitelist_modefeature_and_banned(temp_db, monkeypatch):
    from app.core.config.settings import settings
    from app.services import permissions

    old_super = settings.superusers
    monkeypatch.setattr(settings, "superusers", '["90000"]')
    monkeypatch.setattr(settings, "group_access_mode", "whitelist")
    monkeypatch.setattr(settings, "private_access_mode", "whitelist")
    await permissions.invalidate_cache()
    try:
        # 自动记录活跃用户/群（同一个编号 5 分钟内只记录一次，先清掉别的测试留下的）
        permissions._last_touch.clear()
        await permissions.touch_activity("10001", "20001", "Alice")
        ug = await permissions.get_qq_user("10001")
        grp = await permissions.get_group("20001")
        assert ug and ug["nickname"] == "Alice" and grp is not None
        # 白名单模式下默认拒绝普通用户/群
        ev_g = FakeEvent("10001", "20001")
        assert await permissions.access_allowed(ev_g) is False
        assert await permissions.access_allowed(FakeEvent("10001")) is False
        # 超级管理员始终允许
        assert await permissions.access_allowed(FakeEvent("90000", "20001")) is True

        async with __import__("app.database", fromlist=["x"]).async_session_factory() as s:
            from sqlalchemy import select

            from app.database.models_auth import GroupConfig, QQUser

            u = (await s.execute(select(QQUser).where(QQUser.qq_id == "10001"))).scalars().first()
            g = (await s.execute(select(GroupConfig).where(GroupConfig.group_id == "20001"))).scalars().first()
            u.is_whitelisted = True
            u.is_admin = True
            g.is_whitelisted = True
            g.features_enabled = "query"
            await s.commit()
        await permissions.invalidate_cache()

        # 管理员私聊豁免白名单；群黑名单即使管理员也被拦截
        assert await permissions.access_allowed(FakeEvent("10001")) is True
        assert await permissions.access_allowed(FakeEvent("10001", "20001")) is True
        # 功能开关：管理员豁免；普通白名单用户只允许 query
        assert await permissions.feature_allowed(ev_g, "skyblock") is True
        async with __import__("app.database", fromlist=["x"]).async_session_factory() as s:
            from sqlalchemy import select

            from app.database.models_auth import QQUser

            u = (await s.execute(select(QQUser).where(QQUser.qq_id == "10001"))).scalars().first()
            u.is_admin = False
            await s.commit()
        await permissions.invalidate_cache()
        assert await permissions.feature_allowed(ev_g, "query") is True
        assert await permissions.feature_allowed(ev_g, "skyblock") is False

        # 封禁用户：即使白名单也拒绝；管理员设为黑名单群也拒绝
        async with __import__("app.database", fromlist=["x"]).async_session_factory() as s:
            from sqlalchemy import select

            from app.database.models_auth import GroupConfig, QQUser

            u = (await s.execute(select(QQUser).where(QQUser.qq_id == "10001"))).scalars().first()
            u.is_banned = True
            g = (await s.execute(select(GroupConfig).where(GroupConfig.group_id == "20001"))).scalars().first()
            g.is_blacklisted = True
            g.features_enabled = ""
            await s.commit()
        await permissions.invalidate_cache()
        assert await permissions.access_allowed(FakeEvent("10001")) is False
        assert await permissions.access_allowed(FakeEvent("10001", "20001")) is False
        assert await permissions.access_allowed(FakeEvent("90000", "20001")) is False
    finally:
        monkeypatch.setattr(settings, "superusers", old_super)
        monkeypatch.setattr(settings, "group_access_mode", "open")
        monkeypatch.setattr(settings, "private_access_mode", "open")
        await permissions.invalidate_cache()


@pytest.fixture
async def admin_client(temp_db):
    from fastapi import FastAPI

    from app.api.dependencies import get_current_user
    from app.api.routes import admin as admin_route
    from app.api.routes import admin_security

    app = FastAPI()
    app.include_router(admin_route.router)
    app.include_router(admin_security.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=1, username="admin", role="super_admin", is_active=True
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-CSRF-Token": "test-csrf-token"},
        cookies={"qqbot_csrf": "test-csrf-token"},
    ) as ac:
        yield ac
    # 清理测试修改的运行时设置
    from app.services import app_settings

    await app_settings.refresh_from_db()


async def test_admin_settings_permissions_groups_audit_api(admin_client):
    from app.core.config.settings import settings
    from app.services import permissions

    r = await admin_client.get("/api/admin/settings")
    assert r.status_code == 200
    items = {x["key"]: x for x in r.json()["items"]}
    assert "hypixel_api_key" in items and items["hypixel_api_key"]["masked"] is True
    assert "group_access_mode" in items

    r = await admin_client.put("/api/admin/settings/group_access_mode", json={"value": "whitelist"})
    assert r.status_code == 200 and r.json()["ok"] and settings.group_access_mode == "whitelist"
    r = await admin_client.put("/api/admin/settings/group_access_mode", json={"value": "bad"})
    assert r.status_code == 400
    r = await admin_client.delete("/api/admin/settings/group_access_mode")
    assert r.status_code == 200 and settings.group_access_mode == "open"

    # QQ 用户权限管理
    r = await admin_client.post("/api/admin/qq-users", json={
        "qq_id": "123456789", "is_admin": True, "is_whitelisted": True, "nickname": "Steve", "note": "owner"
    })
    assert r.status_code == 200, r.text
    assert r.json()["is_admin"] is True
    await permissions.invalidate_cache()
    assert await permissions.is_admin("123456789") is True
    r = await admin_client.patch("/api/admin/qq-users/123456789", json={"is_banned": True})
    assert r.status_code == 200 and r.json()["is_banned"] is True
    r = await admin_client.get("/api/admin/qq-users")
    users = {u["qq_id"]: u for u in r.json()["items"]}
    assert users["123456789"]["note"] == "owner"
    # 环境变量超级管理员不可后门封禁/降权
    old_super = settings.superusers
    settings.superusers = '["99999"]'
    try:
        r = await admin_client.patch("/api/admin/qq-users/99999", json={"is_banned": True})
        assert r.status_code == 400
        r = await admin_client.get("/api/admin/qq-users")
        super_items = [u for u in r.json()["items"] if u["qq_id"] == "99999"]
        assert super_items and super_items[0]["is_super_admin"] is True and super_items[0]["editable"] is False
    finally:
        settings.superusers = old_super

    # 群配置与功能开关
    r = await admin_client.post("/api/admin/groups", json={
        "group_id": "20002", "group_name": "测试群", "is_whitelisted": True,
        "features_enabled": ["query", "skyblock"], "note": "main group"
    })
    assert r.status_code == 200, r.text
    assert r.json()["feature_list"] == ["query", "skyblock"]
    r = await admin_client.patch("/api/admin/groups/20002", json={"features_enabled": "query,market"})
    assert r.status_code == 200 and r.json()["features_enabled"] == "query,market"
    r = await admin_client.patch("/api/admin/groups/20002", json={"features_enabled": "bad_feature"})
    assert r.status_code == 400
    r = await admin_client.get("/api/admin/groups")
    assert any(g["group_id"] == "20002" for g in r.json()["items"])

    # 已知目标 / 功能列表 / 审计
    r = await admin_client.get("/api/admin/known-targets")
    assert "private" in r.json() and "group" in r.json() and r.json()["features"]
    r = await admin_client.get("/api/admin/features")
    assert any(f["key"] == "skyblock" for f in r.json()["items"])
    r = await admin_client.get("/api/admin/audit-logs")
    actions = {a["action"] for a in r.json()["items"]}
    assert "setting.update" in actions and "qq_user.upsert" in actions and "group.upsert" in actions

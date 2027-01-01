"""Phase 9 管理 API 基础测试：订阅/监控/通知队列/玩家绑定/任务记录/概览。"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest


def _fake_user(username="admin", role="super_admin"):
    return SimpleNamespace(id=1, username=username, role=role, is_active=True)


@pytest.fixture
async def client(temp_db):
    from fastapi import FastAPI
    from app.api.dependencies import get_current_user
    from app.api.routes import admin as admin_route
    from app.api.routes import admin_security

    app = FastAPI()
    app.include_router(admin_route.router)
    app.include_router(admin_security.router)
    app.dependency_overrides[get_current_user] = lambda: _fake_user()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-CSRF-Token": "test-csrf-token"},
        cookies={"qqbot_csrf": "test-csrf-token"},
    ) as ac:
        yield ac


async def test_admin_subscription_and_notification_outbox(client, monkeypatch):
    from app.core.timeutil import utcnow
    from app.services import subscriptions as subs
    from app.services.updates.common import UpdateItem

    state = {"items": [
        UpdateItem("minecraft", "java", "mc:26.4.1", "release", "Minecraft 26.4.1", "中文摘要", "raw", "https://x", utcnow(), {})
    ]}

    async def fake_fetch(sub, force, limit=10):
        return state["items"]

    monkeypatch.setattr(subs, "_fetch_events", fake_fetch)

    r = await client.post("/api/admin/subscriptions", json={
        "source": "minecraft",
        "targets": ["private:10001"],
        "interval": 900,
    })
    assert r.status_code == 200, r.text
    sub = r.json()
    assert sub["source"] == "minecraft" and sub["baseline"]["stored"] == 1
    sid = sub["id"]

    # 新事件 → Web 检查只入队待发通知，不尝试在 Web 进程直接发 QQ
    state["items"] = [
        UpdateItem("minecraft", "java", "mc:26.4.2", "release", "Minecraft 26.4.2", "新版本摘要", "raw2", "https://x2", utcnow(), {}),
        *state["items"],
    ]
    r = await client.post(f"/api/admin/subscriptions/{sid}/check")
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["new_events"] == 1 and res["notified"] == 1

    r = await client.get("/api/admin/notifications?status=pending")
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) >= 1
    log_id = items[0]["id"]
    assert "Minecraft 26.4.2" in items[0]["content"]
    assert items[0]["priority"] == "high"

    # 重推：重置为 pending
    r = await client.post(f"/api/admin/notifications/{log_id}/resend")
    assert r.status_code == 200 and r.json()["queued"] is True

    # 订阅历史/日志/暂停/删除
    r = await client.get(f"/api/admin/subscriptions/{sid}/history?limit=5")
    assert r.json()["total"] == 2
    r = await client.get(f"/api/admin/subscriptions/{sid}/logs?limit=5")
    assert r.json()["total"] >= 2
    r = await client.patch(f"/api/admin/subscriptions/{sid}", json={"paused": True})
    assert r.status_code == 200 and r.json()["is_paused"] is True
    r = await client.delete(f"/api/admin/subscriptions/{sid}")
    assert r.status_code == 200


async def test_admin_monitor_players_and_overview(client, monkeypatch):
    # 监控规则 CRUD（不执行网络检查）
    r = await client.post("/api/admin/monitor/rules", json={
        "monitor_type": "bazaar",
        "item_id": "ENCHANTED_DIAMOND",
        "condition": "below",
        "threshold": 1100,
        "metric": "sell_price",
        "targets": ["group:20002"],
    })
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    r = await client.get("/api/admin/monitor/rules")
    data = r.json()
    assert data["total"] == 1 and data["items"][0]["targets"][0]["target_id"] == "20002"
    r = await client.patch(f"/api/admin/monitor/rules/{rid}", json={"is_paused": True, "threshold": 1200})
    assert r.status_code == 200 and r.json()["is_paused"] is True
    r = await client.delete(f"/api/admin/monitor/rules/{rid}")
    assert r.status_code == 200
    r = await client.post("/api/admin/monitor/rules", json={
        "monitor_type": "bazaar", "item_id": "X", "condition": "bad", "threshold": 1
    })
    assert r.status_code == 400

    # 玩家绑定
    r = await client.post("/api/admin/players/bindings", json={
        "qq_id": "12345", "minecraft_uuid": "8F3A1C526D0E4B7A9C412E5F7A90B6D8", "minecraft_name": "Steve", "is_default": True
    })
    assert r.status_code == 200
    bid = r.json()["id"]
    r = await client.get("/api/admin/players/bindings?qq=12345")
    assert len(r.json()["items"]) == 1
    assert r.json()["items"][0]["minecraft_uuid"] == "8f3a1c526d0e4b7a9c412e5f7a90b6d8"
    r = await client.delete(f"/api/admin/players/bindings/{bid}")
    assert r.status_code == 200

    # 概览 + 任务日志
    r = await client.get("/api/admin/overview")
    assert r.status_code == 200
    ov = r.json()
    for key in ("monitor", "subscriptions", "notifications", "recent_tasks"):
        assert key in ov
    r = await client.get("/api/admin/tasks/logs")
    assert r.status_code == 200 and "items" in r.json()

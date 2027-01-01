"""/help 文本、玩家绑定自动获取 UUID、密钥明文仅超管可见测试。"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest


def _fake_user(role="super_admin"):
    return SimpleNamespace(id=1, username="admin", role=role, is_active=True)


async def _make_client(temp_db, role="super_admin"):
    from fastapi import FastAPI

    from app.api.dependencies import get_current_user
    from app.api.routes import admin as admin_route

    app = FastAPI()
    app.include_router(admin_route.router)
    app.dependency_overrides[get_current_user] = lambda: _fake_user(role)
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-CSRF-Token": "test-csrf-token"},
        cookies={"qqbot_csrf": "test-csrf-token"},
    )


def test_help_docs_cover_all_commands_and_examples():
    from app.services.command_registry import DEFAULT_COMMANDS
    from app.services.help_docs import build_help

    text = build_help(None)
    for cmd in DEFAULT_COMMANDS:
        assert f"/{cmd['name']}　" in text, cmd["name"]
    assert len(text) <= 3900
    custom = [{"trigger": "查", "kind": "alias", "target": "/sb {args}", "description": "查sb缩写"}]
    assert "查　查sb缩写" in build_help(None, custom)
    assert "未找到" in build_help("nope")
    assert "/ping" in build_help("basic") and "/sb" not in build_help("基础")
    games = build_help("Hypixel 查询")
    assert all(x in games for x in ("/hypixel", "/online", "/bw", "/sw")) and "/mc" not in games and "/bw" not in build_help("基础")
    assert "查sb缩写" in build_help("custom", custom)
    # 分类名和指令名相同时显示指令用法
    assert "/monitor add bazaar" in build_help("monitor")


def test_help_explains_every_symbol():
    from app.services.command_registry import DEFAULT_COMMANDS, decorate_command
    from app.services.help_docs import build_help

    for raw in DEFAULT_COMMANDS:
        cmd = decorate_command(raw)
        text, usages = build_help(cmd["name"]), "\n".join(cmd["usages"])
        assert len(text) <= 3900
        for symbol, meaning in (("<", "< > 必填"), ("[", "[ ] 可选"), ("|", "| 任选其一")):
            assert (symbol in usages) == (meaning in text), (cmd["name"], symbol)
        for p in cmd["params"]:
            assert p["desc"] and p["name"] in text
    assert "发送时无需输入" in build_help("skill")


async def test_binding_auto_uuid_and_resolve(temp_db, monkeypatch):
    from app.services.minecraft import player as mc_player

    async def fake_name_to_uuid(name):
        assert name == "steve"
        return "8f3a1c526d0e4b7a9c412e5f7a90b6d8"

    async def fake_name(uuid):
        assert uuid == "8f3a1c526d0e4b7a9c412e5f7a90b6d8"
        return "Steve"

    monkeypatch.setattr(mc_player, "name_to_uuid", fake_name_to_uuid)
    monkeypatch.setattr(mc_player, "uuid_to_name", fake_name)

    async with await _make_client(temp_db) as c:
        # 只填玩家名：自动获取 UUID
        r = await c.post("/api/admin/players/bindings", json={"qq_id": "12345", "minecraft_name": "steve", "is_default": True})
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["minecraft_uuid"] == "8f3a1c526d0e4b7a9c412e5f7a90b6d8"
        assert d["minecraft_name"] == "Steve" and d["updated"] is False and d["is_default"] is True
        # 重复提交：更新现有绑定
        r = await c.post("/api/admin/players/bindings", json={"qq_id": "12345", "minecraft_name": "steve"})
        assert r.status_code == 200 and r.json()["updated"] is True and r.json()["is_default"] is True
        # 只填 UUID：自动补全当前 MC 名
        r = await c.post(
            "/api/admin/players/bindings",
            json={"qq_id": "12345", "minecraft_uuid": "8f3a1c52-6d0e-4b7a-9c41-2e5f7a90b6d8", "is_default": True},
        )
        assert r.status_code == 200, r.text
        assert r.json()["minecraft_name"] == "Steve" and r.json()["updated"] is True
        # 参数校验
        assert (await c.post("/api/admin/players/bindings", json={"qq_id": "12345"})).status_code == 400
        assert (await c.post("/api/admin/players/bindings", json={"qq_id": "abc", "minecraft_name": "steve"})).status_code == 400
        # 列表只保留一条（同 QQ+UUID 更新）
        r = await c.get("/api/admin/players/bindings?qq=12345")
        items = r.json()["items"]
        assert len(items) == 1 and items[0]["minecraft_name"] == "Steve"

        # 解析失败给出明确错误
        async def boom(name):
            from app.core.exceptions import APINotFoundError

            raise APINotFoundError(f"玩家不存在：{name}")

        monkeypatch.setattr(mc_player, "name_to_uuid", boom)
        r = await c.post("/api/admin/players/bindings", json={"qq_id": "12345", "minecraft_name": "no_such_player"})
        assert r.status_code == 400 and "无法获取 Minecraft 玩家信息" in r.json()["detail"]


async def test_settings_never_reveal_secrets(temp_db, monkeypatch):
    from app.core.config.settings import settings
    from app.services import app_settings

    monkeypatch.setattr(settings, "skycrypt_api_key", "")  # 测试结束后还原
    await app_settings.set_setting("skycrypt_api_key", "skycrypt_plain_test_123")
    async with await _make_client(temp_db, "super_admin") as c:
        r = await c.get("/api/admin/settings?reveal_secrets=true")  # 以前有这个参数，现在没有作用
        item = next(x for x in r.json()["items"] if x["key"] == "skycrypt_api_key")
        assert item["masked"] is True and item["value"] == "••••••"
        assert "skycrypt_plain_test_123" not in r.text

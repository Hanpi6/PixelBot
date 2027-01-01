"""Phase 10：通用指令注册表（改名/别名/子指令/文档与 help 同步/路由拦截）与时间 UTC+8 测试。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest


@pytest.fixture
async def client(temp_db):
    from fastapi import FastAPI

    from app.api.dependencies import get_current_user
    from app.api.routes import admin as admin_route

    app = FastAPI()
    app.include_router(admin_route.router)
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
    from app.services import command_registry, custom_commands

    await command_registry.invalidate_cache()
    await custom_commands.invalidate_cache()


def _payload(item, **overrides):
    subs = [
        {
            "path": n["path"],
            "name": n["name"],
            "aliases": n["aliases"],
            "desc": n["desc"],
            "example_args": n["example_args"],
        }
        for n in item["sub_flat"]
    ]
    body = {
        "name": item["name"],
        "aliases": item["aliases"],
        "enabled": item["enabled"],
        "feature": item["feature"],
        "summary": item["summary"],
        "details": item["details"],
        "examples": item["examples"],
        "subcommands": subs,
    }
    body.update(overrides)
    return body


async def test_command_registry_defaults_and_docs_api(client):
    from app.services import command_registry as cr

    assert len(cr.DEFAULT_COMMANDS) == 105
    r = await client.get("/api/admin/commands")
    assert r.status_code == 200, r.text
    d = r.json()
    items = {x["key"]: x for x in d["items"]}
    assert len(items) == 105
    assert items["mayor"]["name"] == "mayor" and "市长" in items["mayor"]["aliases"]
    assert items["sm"]["name"] == "sm" and items["sm"]["feature"] == "skyblock"
    assert items["ping"]["name"] == "ping" and "在吗" in items["ping"]["aliases"]
    assert items["sub"]["usages"] and "/sub list" in items["sub"]["usages"]
    assert any(n["path"] == "add.hypixel" and "modrinth" not in n["path"] for n in items["sub"]["sub_flat"])
    qq = items["qqadmin"]
    assert any(n["path"] == "group.features" for n in qq["sub_flat"])
    assert any("features <逗号列表>" in n["usage"] or "features" in n["usage"] for n in qq["sub_flat"] if n["path"] == "group.features")
    assert d["categories"] and d["features"] and d["permissions"]
    # 默认路由：canonical 无需改写；自定义触发词放行
    assert (await cr.route_text("/sub list", await cr.get_commands()))["kind"] == "pass"
    assert (await cr.route_text("/查 steve", await cr.get_commands()))["kind"] == "pass"


async def test_command_rename_alias_subcommand_sync_docs_help_and_route(client):
    from app.services import command_registry as cr
    from app.services.help_docs import build_help

    r = await client.get("/api/admin/commands")
    items = {x["key"]: x for x in r.json()["items"]}
    sub = items["sub"]
    body = _payload(sub, name="订阅管理", aliases=["sub", "subscribe"])
    for n in body["subcommands"]:
        if n["path"] == "list":
            n["name"] = "show"
            n["aliases"] = ["ls", "列表"]
            n["desc"] = "查看订阅列表（自定义）"
    r = await client.put("/api/admin/commands/sub", json=body)
    assert r.status_code == 200, r.text
    saved = r.json()
    assert saved["name"] == "订阅管理" and saved["is_overridden"] is True
    assert any(n["path"] == "list" and n["name"] == "show" for n in saved["sub_flat"])
    assert any(u == "/订阅管理 show" for u in saved["usages"])
    assert any(u.startswith("/订阅管理 add hypixel") for u in saved["usages"])

    # 文档接口立即反映
    r = await client.get("/api/admin/commands")
    item = next(x for x in r.json()["items"] if x["key"] == "sub")
    assert item["name"] == "订阅管理"
    assert any("/订阅管理 show" in u for u in item["usages"])

    # /help 立即同步（全量与详情）
    cmds = await cr.list_commands_decorated(fresh=True)
    full = build_help(None, commands=cmds)
    assert "/订阅管理　" in full
    assert "/sub　" not in full
    detail = build_help("订阅管理", commands=cmds)
    assert "/订阅管理 show" in detail and "查看订阅列表（自定义）" in detail
    assert build_help("show", commands=cmds)  # 关键词可匹配

    # 路由：新主名/别名/子指令 → canonical 静态处理器文本
    async def route(text):
        return await cr.route_text(text, await cr.get_commands(force=True))

    assert (await route("/订阅管理 show"))["text"] == "/sub list"
    assert (await route("/订阅管理 ls"))["text"] == "/sub list"
    assert (await route("/订阅管理 add github owner/repo"))["text"] == "/sub add github owner/repo"
    assert (await route("sub show"))["kind"] == "rewrite" and (await route("sub show"))["text"] == "/sub list"
    # 已移除的旧默认名称/别名被静默拦截
    assert (await route("/sub list"))["kind"] == "block"
    assert (await route("/订阅"))["kind"] == "block"
    assert (await route("/订阅管理 list"))["kind"] == "block"
    # 路由预览 API
    r = await client.post("/api/admin/commands/route-preview", json={"text": "/订阅管理 show"})
    assert r.status_code == 200 and r.json()["kind"] == "rewrite" and r.json()["text"] == "/sub list"

    # 恢复默认
    r = await client.delete("/api/admin/commands/sub")
    assert r.status_code == 200 and r.json()["name"] == "sub"
    assert (await route("/sub list"))["kind"] == "pass"
    assert (await route("/sub show"))["kind"] == "pass"


async def test_command_gap_subcommand_rename_and_disable_reset(client):
    from app.services import command_registry as cr

    r = await client.get("/api/admin/commands")
    items = {x["key"]: x for x in r.json()["items"]}
    qq = items["qqadmin"]
    body = _payload(qq)
    for n in body["subcommands"]:
        if n["path"] == "group.features":
            n["name"] = "switches"
            n["aliases"] = ["features", "功能开关"]
    r = await client.put("/api/admin/commands/qqadmin", json=body)
    assert r.status_code == 200, r.text
    assert any("/qqadmin group <群号> switches" in u for u in r.json()["usages"])
    async def route(text):
        return await cr.route_text(text, await cr.get_commands(force=True))
    rr = await route("/后台管理 group 700000001 switches query,skyblock")
    assert rr["kind"] == "rewrite"
    assert rr["text"] == "/qqadmin group 700000001 features query,skyblock"
    # 旧名 features 仍是别名 → 可路由到 canonical
    rr = await route("/qqadmin group 1 features all")
    assert rr["kind"] in ("pass", "rewrite")
    assert rr.get("text", "/qqadmin group 1 features all") == "/qqadmin group 1 features all"
    # 旧子指令名被移除（remove features alias）
    for n in body["subcommands"]:
        if n["path"] == "group.features":
            n["name"] = "switches"
            n["aliases"] = ["功能开关"]
    r = await client.put("/api/admin/commands/qqadmin", json=body)
    assert r.status_code == 200
    assert (await route("/qqadmin group 1 features all"))["kind"] == "block"
    await client.delete("/api/admin/commands/qqadmin")

    # 停用指令：路由拦截、文档/帮助仍标停用但在可用帮助中隐藏
    ping = items["ping"]
    r = await client.put("/api/admin/commands/ping", json=_payload(ping, enabled=False))
    assert r.status_code == 200 and r.json()["enabled"] is False
    assert (await route("/ping"))["kind"] == "block"
    assert (await route("在吗"))["kind"] == "block"
    cmds = await cr.list_commands_decorated(fresh=True)
    from app.services.help_docs import build_help

    help_text = build_help("basic", commands=cmds)
    assert "/ping" not in help_text
    # 文档仍展示（标记已停用；前端渲染）且接口 enabled=False
    r = await client.get("/api/admin/commands")
    assert next(x for x in r.json()["items"] if x["key"] == "ping")["enabled"] is False
    await client.delete("/api/admin/commands/ping")
    assert (await route("/ping"))["kind"] == "pass"


async def test_command_validation_conflicts_and_custom_command_interaction(client):
    r = await client.get("/api/admin/commands")
    items = {x["key"]: x for x in r.json()["items"]}

    # 非法名称/功能/未知子指令路径
    r = await client.put("/api/admin/commands/ping", json=_payload(items["ping"], name="bad name"))
    assert r.status_code == 400
    r = await client.put("/api/admin/commands/ping", json=_payload(items["ping"], name="ping2", aliases=["在吗", "在吗"]))
    assert r.status_code == 200  # 去重后保存
    await client.delete("/api/admin/commands/ping")
    r = await client.put("/api/admin/commands/ping", json=_payload(items["ping"], feature="bad_feature"))
    assert r.status_code == 400
    bad_sub = _payload(items["sub"])
    bad_sub["subcommands"].append({"path": "not.exist", "name": "x", "aliases": []})
    r = await client.put("/api/admin/commands/sub", json=bad_sub)
    assert r.status_code == 400

    # 与其它指令别名冲突
    r = await client.put("/api/admin/commands/mc", json=_payload(items["mc"], aliases=["玩家", "sub"]))
    assert r.status_code == 400 and "冲突" in r.json()["detail"]
    # 同指令名与别名重复
    r = await client.put("/api/admin/commands/ping", json=_payload(items["ping"], name="p", aliases=["p"]))
    assert r.status_code == 400

    # 与自定义指令触发词双向冲突
    r = await client.post(
        "/api/admin/custom-commands",
        json={"trigger": "mytool", "kind": "reply", "target": "hi", "is_enabled": True},
    )
    assert r.status_code == 200, r.text
    r = await client.put("/api/admin/commands/ping", json=_payload(items["ping"], aliases=["在吗", "mytool"]))
    assert r.status_code == 400 and "自定义指令" in r.json()["detail"]
    # 先修改内置指令名为新词，再创建同名自定义指令应被拒绝
    r = await client.put("/api/admin/commands/mc", json=_payload(items["mc"], name="超级MC", aliases=[]))
    assert r.status_code == 200, r.text
    r = await client.post(
        "/api/admin/custom-commands",
        json={"trigger": "超级MC", "kind": "reply", "target": "hi", "is_enabled": True},
    )
    assert r.status_code == 400 and "内置指令" in r.json()["detail"]


async def test_timezone_conversion_to_utc8():
    from app.core.timeutil import fmt_time, now_ms
    from app.services.updates.common import summarize_minecraft

    # aware 非 UTC+8 → 先换算到 UTC+8
    dt_minus5 = datetime(2026, 12, 21, 12, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert fmt_time(dt_minus5) == "2026-12-22 01:00:00"
    dt_plus9 = datetime(2026, 12, 22, 1, 30, tzinfo=timezone(timedelta(hours=9)))
    assert fmt_time(dt_plus9) == "2026-12-22 00:30:00"
    assert fmt_time("2026-12-21T18:10:00Z") == "2026-12-22 02:10:00"
    assert fmt_time("2026-12-22T01:30:00+09:00") == "2026-12-22 00:30:00"
    # naive 视为 UTC
    assert fmt_time(datetime(2026, 12, 21, 18, 10)) == "2026-12-22 02:10:00"
    assert fmt_time(None) == "未知"
    # 跨日摘要按 UTC+8 日期
    text = summarize_minecraft("1.0", "release", datetime(2026, 12, 21, 20, 0), "raw", "body")
    assert "2026-12-22" in text and "UTC+8" not in text
    assert now_ms() > 1_700_000_000_000

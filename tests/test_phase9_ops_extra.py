"""Phase 9 增补测试：CSRF/登录 Cookie、自定义指令、SkyCrypt、SkyBlock 后台、
任务 IPC、数据库管理、系统管理、日志级别与 SkyCrypt 设置。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest


def _fake_user(username="admin", role="super_admin"):
    return SimpleNamespace(id=1, username=username, role=role, is_active=True)


@pytest.fixture
async def admin_client(temp_db):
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
    from app.services import app_settings

    await app_settings.refresh_from_db()


async def test_login_httpOnly_cookie_and_csrf_end_to_end(temp_db):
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
                username="csrfadmin",
                password_hash=hash_password("passw0rd!"),
                role="super_admin",
            )
        )
        await s.commit()

    app = FastAPI()
    app.include_router(auth_route.router)
    app.include_router(admin_route.router)
    app.include_router(admin_security.router)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        r = await ac.post("/api/auth/login", json={"username": "csrfadmin", "password": "passw0rd!"})
        assert r.status_code == 200, r.text
        set_cookies = "; ".join(r.headers.get_list("set-cookie"))
        low = set_cookies.lower()
        assert "qqbot_session=" in set_cookies and "httponly" in low and "samesite=lax" in low
        assert "qqbot_csrf=" in set_cookies
        assert ac.cookies.get("qqbot_session") and ac.cookies.get("qqbot_csrf")

        # 会话 Cookie 生效
        r = await ac.get("/api/auth/me")
        assert r.status_code == 200 and r.json()["username"] == "csrfadmin"
        r = await ac.get("/api/admin/custom-commands")
        assert r.status_code == 200

        # 写操作缺少 CSRF 头 → 403
        payload = {"kind": "reply", "target": "hi"}
        r = await ac.post("/api/admin/custom-commands/preview", json=payload)
        assert r.status_code == 403
        # 携带与 Cookie 一致的 X-CSRF-Token → 成功
        csrf = ac.cookies.get("qqbot_csrf")
        r = await ac.post(
            "/api/admin/custom-commands/preview",
            json=payload,
            headers={"X-CSRF-Token": csrf},
        )
        assert r.status_code == 200 and r.json()["output"] == "hi"

        # 登出需要 CSRF；成功后 me 返回 401
        r = await ac.post("/api/auth/logout")
        assert r.status_code == 403
        r = await ac.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
        assert r.status_code == 200
        r = await ac.get("/api/auth/me")
        assert r.status_code == 401


async def test_custom_commands_service_and_api(admin_client):
    from app.services import custom_commands as cc

    # 保留字/非法字符校验
    with pytest.raises(ValueError):
        cc.normalize_trigger("sb")
    with pytest.raises(ValueError):
        cc.normalize_trigger("bad trigger")
    assert cc.normalize_trigger("/查") == "查"
    assert cc.render_alias_target("/sb {args}", "steve Pomegranate") == "/sb steve Pomegranate"
    assert cc.render_alias_target("/nw", "") == "/nw"
    out = cc.render_reply("欢迎 {args}！{qq}@{group} {date}", args="小明", qq="10001", group="20002")
    assert "欢迎 小明！10001@20002" in out
    assert cc.render_reply("{unknown} x") == "{unknown} x"

    # 新增 alias / reply
    r = await admin_client.post(
        "/api/admin/custom-commands",
        json={"trigger": "查", "kind": "alias", "target": "/sb {args}", "description": "查sb缩写"},
    )
    assert r.status_code == 200, r.text
    alias_id = r.json()["id"]
    assert r.json()["trigger"] == "查"
    r = await admin_client.post(
        "/api/admin/custom-commands",
        json={
            "trigger": "规则",
            "kind": "reply",
            "target": "欢迎 {args}，发送者 {qq}",
            "feature": "query",
            "require_admin": False,
        },
    )
    assert r.status_code == 200, r.text
    reply_id = r.json()["id"]

    # 内置冲突 / 非法目标 / 未知功能开关
    r = await admin_client.post(
        "/api/admin/custom-commands", json={"trigger": "sb", "kind": "reply", "target": "x"}
    )
    assert r.status_code == 400
    r = await admin_client.post(
        "/api/admin/custom-commands", json={"trigger": "abc", "kind": "alias", "target": "/not_a_command {args}"}
    )
    assert r.status_code == 400
    r = await admin_client.post(
        "/api/admin/custom-commands",
        json={"trigger": "xyz", "kind": "reply", "target": "x", "feature": "bad_feature"},
    )
    assert r.status_code == 400

    # 列表包含保留字与功能定义
    r = await admin_client.get("/api/admin/custom-commands")
    data = r.json()
    assert data["total"] == 2 and "sb" in data["reserved"] and data["features"]

    # 预览
    r = await admin_client.post(
        "/api/admin/custom-commands/preview",
        json={"kind": "alias", "target": "/networth {args}", "args": "steve card"},
    )
    assert r.json()["output"] == "/networth steve card"
    r = await admin_client.post(
        "/api/admin/custom-commands/preview",
        json={"kind": "reply", "target": "你好 {args}", "args": "世界", "qq": "10001"},
    )
    assert r.json()["output"] == "你好 世界"

    # Bot 端匹配（缓存 10 秒；写入/修改会清缓存）
    cmd, args = await cc.match_incoming("/查 steve Pomegranate", kind="alias")
    assert cmd and cmd["id"] == alias_id and args == "steve Pomegranate"
    cmd, args = await cc.match_incoming("规则 新成员", kind="reply")
    assert cmd and cmd["id"] == reply_id and args == "新成员"
    assert (await cc.match_incoming("规则 x", kind="alias"))[0] is None

    # 重命名冲突 → 400；禁用后不再匹配
    r = await admin_client.patch(f"/api/admin/custom-commands/{reply_id}", json={"trigger": "查"})
    assert r.status_code == 400
    r = await admin_client.patch(
        f"/api/admin/custom-commands/{reply_id}",
        json={"is_enabled": False, "target": "已改 {args}"},
    )
    assert r.status_code == 200 and r.json()["is_enabled"] is False
    assert (await cc.match_incoming("规则 x", kind="reply"))[0] is None

    r = await admin_client.delete(f"/api/admin/custom-commands/{alias_id}")
    assert r.status_code == 200
    r = await admin_client.delete(f"/api/admin/custom-commands/{alias_id}")
    assert r.status_code == 404
    r = await admin_client.get("/api/admin/audit-logs?limit=20")
    actions = {a["action"] for a in r.json()["items"]}
    assert "custom_command.save" in actions and "custom_command.delete" in actions


async def test_skycrypt_service_cache_normalize_and_policy(temp_db, monkeypatch):
    from app.core import persistent_cache as pc
    from app.core.config.settings import settings
    from app.core.exceptions import APINotFoundError
    from app.services import skycrypt

    uuid = "8f3a1c52-6d0e-4b7a-9c41-2e5f7a90b6d8"
    clean = uuid.replace("-", "")
    monkeypatch.setattr(settings, "skycrypt_api_enabled", True)
    monkeypatch.setattr(settings, "skycrypt_api_key", "skycrypt_test_key")
    monkeypatch.setattr(settings, "skycrypt_cache_ttl", 10)  # 应被钳制到最小 300
    assert skycrypt._cache_ttl() >= 300 and skycrypt.enabled() is True

    embed = {
        "uuid": clean,
        "username": "Steve",
        "profile_id": "pid-1",
        "profile_cute_name": "Pomegranate",
        "game_mode": "normal",
        "rank": {"rankText": "MVP", "plusText": "+"},
        "skyblock_level": 562.3,
        "purse": 13250000,
        "bank": 3600000000,
        "skills": {"skillAverage": 48.5, "skills": {"farming": 60}},
        "slayers": {"xp": 1234567, "slayers": {"zombie": 9}},
        "dungeons": {"dungeoneering": 50.1, "classAverage": 49.2, "classes": {"mage": 50}},
        "networth": {"normal": 48000000000, "nonCosmetic": 47000000000},
    }
    nw = {
        "normal": {
            "networth": 48000000000,
            "unsoulboundNetworth": 40000000000,
            "purse": 13250000,
            "bank": 3600000000,
            "personalBank": 0,
            "noInventory": False,
            "types": {"armor": {"total": 20000000000}, "weapons": {"total": 15000000000}},
        },
        "nonCosmetic": {"networth": 47000000000},
    }
    calls: list[str] = []

    async def fake_request(path: str, *, use_key: bool = True):
        calls.append(path)
        if path == f"/api/embed/{clean}":
            return embed
        if path == f"/api/embed/{clean}/pid-2":
            return {**embed, "profile_id": "pid-2", "profile_cute_name": "Lime"}
        if path == f"/api/stats/{clean}":
            return {
                "profile_id": "pid-1",
                "profile_cute_name": "Pomegranate",
                "profiles": [
                    {"profile_id": "pid-2", "cute_name": "Lime", "selected": False, "game_mode": "normal"},
                    {"profile_id": "pid-1", "cute_name": "Pomegranate", "selected": True, "game_mode": "normal"},
                ],
            }
        if path == f"/api/networth/{clean}/pid-1":
            return nw
        if path.startswith("/api/embed/zero"):
            raise APINotFoundError("SkyCrypt 暂未缓存该玩家")
        raise AssertionError(f"unexpected path {path} use_key={use_key}")

    monkeypatch.setattr(skycrypt, "_request_json", fake_request)
    await pc.purge_prefix("skycrypt:")

    summary = await skycrypt.query_summary(uuid)
    assert summary["source"] == "skycrypt" and summary["username"] == "Steve"
    assert summary["rank"] == "MVP+" and summary["cute_name"] == "Pomegranate"
    assert summary["networth_normal"] == 48000000000
    assert calls == [f"/api/embed/{clean}"]

    # 本地缓存命中：不再请求
    summary2 = await skycrypt.query_summary(uuid)
    assert summary2["uuid"] == clean and calls == [f"/api/embed/{clean}"]

    # 含 Networth 明细
    full = await skycrypt.query_summary(uuid, include_networth=True)
    assert full["networth_detail"]["types"][0] == {"name": "armor", "total": 20000000000.0}
    assert f"/api/networth/{clean}/pid-1" in calls
    text = skycrypt.format_summary(full, include_networth=True)
    assert "Data from SkyCrypt" in text and "总资产：48.00B" in text and "armor" in text
    assert "www" not in text  # 无多余占位

    # 指定 Profile：先查 stats 列表再取对应 embed
    calls.clear()
    lime = await skycrypt.query_summary(uuid, "Lime")
    assert lime["profile_id"] == "pid-2" and lime["cute_name"] == "Lime"
    assert f"/api/embed/{clean}/pid-2" in calls
    with pytest.raises(APINotFoundError):
        await skycrypt.query_summary(uuid, "DoesNotExist")

    # 未缓存错误与兜底
    err = skycrypt._status_error(404, {"code": "NOT_CACHED"}, "/api/embed/x")
    assert isinstance(err, APINotFoundError) and "未缓存" in str(err)
    assert isinstance(skycrypt._status_error(401, {}, "/x"), Exception)
    assert isinstance(skycrypt._status_error(429, {}, "/x"), Exception)
    fb = await skycrypt.fallback_text(uuid, None, "Hypixel 超时", include_networth=False)
    assert fb and "SkyCrypt 的缓存数据" in fb and "Data from SkyCrypt" in fb

    async def bad_request(path: str, *, use_key: bool = True):
        raise APINotFoundError("未缓存")

    monkeypatch.setattr(skycrypt, "_request_json", bad_request)
    await pc.purge_prefix("skycrypt:")
    assert await skycrypt.fallback_text(uuid, None, "err") is None


async def test_skyblock_admin_query_fallback(admin_client, monkeypatch):
    from app.core import persistent_cache as pc
    from app.core.config.settings import settings
    from app.core.exceptions import APIError
    from app.services import skycrypt, skyblock_admin

    monkeypatch.setattr(settings, "skycrypt_api_enabled", True)
    monkeypatch.setattr(settings, "skycrypt_api_key", "skycrypt_test_key")

    async def boom(player, profile=None, *, force=False):
        raise APIError("Hypixel API Key 未配置")

    async def fake_sc(player, profile=None, *, force=False, include_networth=False):
        return {
            "source": "skycrypt",
            "uuid": "8f3a1c526d0e4b7a9c412e5f7a90b6d8",
            "username": "Steve",
            "profile_id": "pid-1",
            "cute_name": "Pomegranate",
            "game_mode": "normal",
            "rank": "MVP+",
            "skyblock_level": 562,
            "skill_average": 48.5,
            "slayers_xp": 123,
            "slayers": {"zombie": 9},
            "dungeoneering": 50.1,
            "class_average": 49.2,
            "purse": 100,
            "bank": 200,
            "networth_normal": 1000,
            "networth_non_cosmetic": 900,
            "networth_detail": {"normal": 1000, "types": [{"name": "armor", "total": 500}]},
            "attribution": skycrypt.ATTRIBUTION,
            "site_url": "https://sky.shiiyu.moe/stats/Steve",
        }

    monkeypatch.setattr(skyblock_admin.sb_player, "query_player_summary", boom)
    monkeypatch.setattr(skyblock_admin.skycrypt, "query_summary", fake_sc)

    r = await admin_client.get("/api/admin/skyblock/player?player=steve")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["source"] == "skycrypt" and d["skycrypt"]["username"] == "Steve"
    assert "Data from SkyCrypt" in d["formatted"]
    assert d["errors"].get("hypixel")

    r = await admin_client.get("/api/admin/skyblock/player?player=steve&source=skycrypt&include_networth=false")
    assert r.status_code == 200 and r.json()["source"] == "skycrypt"
    r = await admin_client.get("/api/admin/skyblock/player?player=steve&source=bad")
    assert r.status_code == 400

async def test_task_ipc_api_runtime_and_validation(admin_client, monkeypatch):
    from app.services import task_control

    # 入队 interval
    r = await admin_client.post(
        "/api/admin/tasks/jobs/monitor_tick/action", json={"action": "interval", "interval": 120}
    )
    assert r.status_code == 200 and r.json()["queued"] is True
    req_id = r.json()["request_id"]
    r = await admin_client.get("/api/admin/tasks/requests?limit=20")
    items = r.json()["items"]
    assert items[0]["id"] == req_id and items[0]["status"] == "pending" and items[0]["kind"] == "interval"

    # Bot 侧领取并完成
    claimed = await task_control.pending_requests(limit=5)
    assert any(c["id"] == req_id and c["status"] == "processing" for c in claimed)
    await task_control.finish_request(req_id, result={"job_id": "monitor_tick", "interval_seconds": 120})
    r = await admin_client.get("/api/admin/tasks/requests?limit=20")
    row = next(x for x in r.json()["items"] if x["id"] == req_id)
    assert row["status"] == "done" and "interval_seconds" in row["result"]

    # 校验：非法 action、缺 interval、核心任务保护
    r = await admin_client.post("/api/admin/tasks/jobs/monitor_tick/action", json={"action": "bad"})
    assert r.status_code == 400
    r = await admin_client.post("/api/admin/tasks/jobs/monitor_tick/action", json={"action": "interval"})
    assert r.status_code == 400
    r = await admin_client.post("/api/admin/tasks/jobs/ipc_requests/action", json={"action": "remove"})
    assert r.status_code == 400
    r = await admin_client.post("/api/admin/tasks/jobs/ipc_requests/action", json={"action": "pause"})
    assert r.status_code == 400

    # 运行态心跳 + 任务列表
    await task_control.set_runtime(
        "status",
        {
            "ts": "2099-01-01T00:00:00",
            "pid": 12345,
            "started_at": "2099-01-01T00:00:00",
            "app_env": "production",
            "systemd": True,
            "jobs": [
                {"id": "ipc_requests", "description": "IPC", "interval_seconds": 5, "next_run_time": None, "paused": False}
            ],
            "traffic": {"total_mb": 1.5, "by_api": {"hypixel": {"requests": 2, "mb": 1.5, "bytes": 1572864}}},
        },
    )
    r = await admin_client.get("/api/admin/tasks/jobs")
    d = r.json()
    hb = d["heartbeat"]
    assert hb["pid"] == 12345 and hb["age_seconds"] is not None
    assert any(j["id"] == "ipc_requests" and j["core"] is True for j in d["items"])

    # 持久化覆盖
    ov = await task_control.save_override("monitor_tick", interval_seconds=180, is_paused=True, updated_by="test")
    assert ov["interval_seconds"] == 180 and ov["is_paused"] is True
    ovs = await task_control.list_overrides()
    assert any(o["job_id"] == "monitor_tick" for o in ovs)
    with pytest.raises(ValueError):
        await task_control.enqueue("bogus", job_id="x")


async def test_db_admin_browse_mask_export_backup_restore_cleanup(admin_client, temp_db, tmp_path, monkeypatch):
    from datetime import timedelta

    import app.database as db
    from app.core.config import settings as settings_mod  # noqa: F401
    from app.core.security import hash_password
    from app.core.timeutil import utcnow
    from app.database.models_auth import AdminUser, AuditLog, QQUser, SystemSetting
    from app.services import db_admin

    bdir = tmp_path / "backups"
    bdir.mkdir()
    live = tmp_path / "test.db"
    monkeypatch.setattr(db_admin, "db_path", lambda: live)
    monkeypatch.setattr(db_admin, "backup_dir", lambda: bdir)

    async with db.async_session_factory() as s:
        s.add(AdminUser(username="secadmin", password_hash=hash_password("very-secret-pass"), role="super_admin"))
        s.add(QQUser(qq_id="10001", nickname="Alice", note="note"))
        s.add(SystemSetting(key="hypixel_api_key", value="sk-super-secret-key", updated_at=utcnow()))
        s.add(SystemSetting(key="group_access_mode", value="whitelist", updated_at=utcnow()))
        s.add(AuditLog(username="x", role="admin", action="old.action", target="t", detail="", created_at=utcnow() - timedelta(days=100)))
        await s.commit()

    r = await admin_client.get("/api/admin/db/status")
    assert r.status_code == 200 and r.json()["database"]["exists"] is True
    r = await admin_client.get("/api/admin/db/tables")
    names = {t["name"] for t in r.json()["items"]}
    assert {"admin_users", "qq_users", "system_settings", "custom_commands", "task_requests"} <= names

    # 浏览脱敏
    r = await admin_client.get("/api/admin/db/tables/admin_users?limit=10")
    assert r.status_code == 200
    row = next(x for x in r.json()["rows"] if x["username"] == "secadmin")
    assert row["password_hash"] == "••••••"
    r = await admin_client.get("/api/admin/db/tables/system_settings?limit=10")
    rows = {x["key"]: x["value"] for x in r.json()["rows"]}
    assert rows["hypixel_api_key"] == "••••••" and rows["group_access_mode"] == "whitelist"
    r = await admin_client.get("/api/admin/db/tables/bad_table")
    assert r.status_code == 400

    # 导出（脱敏）
    r = await admin_client.get("/api/admin/db/tables/admin_users/export?format=csv&limit=100")
    assert r.status_code == 200 and "attachment" in r.headers.get("content-disposition", "")
    assert "••••••" in r.text and "very-secret-pass" not in r.text
    r = await admin_client.get("/api/admin/db/tables/system_settings/export?format=json&limit=100")
    assert r.status_code == 200
    exported = json.loads(r.text)
    vals = {x["key"]: x["value"] for x in exported["rows"]}
    assert vals["hypixel_api_key"] == "••••••" and "sk-super-secret-key" not in r.text

    # 完整性
    r = await admin_client.get("/api/admin/db/integrity")
    assert r.status_code == 200 and r.json()["ok"] is True

    # 备份
    r = await admin_client.post("/api/admin/db/backup", json={"label": "unit"})
    assert r.status_code == 200, r.text
    backup_file = r.json()["file"]
    assert r.json()["integrity"] == "ok"
    r = await admin_client.get("/api/admin/db/backups")
    assert any(b["file"] == backup_file for b in r.json()["items"])
    r = await admin_client.get(f"/api/admin/db/backups/{backup_file}/integrity")
    assert r.status_code == 200 and r.json()["ok"] is True

    # 备份后新增数据 → 错误确认被拒绝 → 正确确认恢复后新增数据消失
    async with db.async_session_factory() as s:
        s.add(QQUser(qq_id="20002", nickname="AfterBackup", note="after"))
        await s.commit()
    r = await admin_client.post("/api/admin/db/restore", json={"file": backup_file, "confirm": "nope"})
    assert r.status_code == 400
    r = await admin_client.post("/api/admin/db/restore", json={"file": backup_file, "confirm": "RESTORE"})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True and r.json()["safety_backup"].startswith("qqbot-")
    r = await admin_client.get("/api/admin/db/tables/qq_users?limit=50")
    qq_ids = {x["qq_id"] for x in r.json()["rows"]}
    assert "20002" not in qq_ids and "10001" in qq_ids
    r = await admin_client.get("/api/admin/db/backups")
    assert len(r.json()["items"]) >= 2

    # 清理：二次确认 + 删除旧审计日志
    r = await admin_client.post("/api/admin/db/cleanup", json={"targets": ["audit"], "days": 30, "confirm": "bad"})
    assert r.status_code == 400
    r = await admin_client.post("/api/admin/db/cleanup", json={"targets": ["audit"], "days": 30, "confirm": "CLEAN"})
    assert r.status_code == 200 and r.json()["deleted"]["audit"] >= 1
    r = await admin_client.get("/api/admin/db/cleanup-targets")
    assert any(x["key"] == "cache" for x in r.json()["items"])


async def test_system_status_cache_and_restart_guards(admin_client, monkeypatch):
    from app.core import persistent_cache as pc

    monkeypatch.delenv("INVOCATION_ID", raising=False)

    async def no_restart(*a, **k):  # 防止误触发
        raise AssertionError("should not schedule exit in test")

    monkeypatch.setattr("os._exit", lambda *a, **k: None)

    r = await admin_client.get("/api/admin/system/status")
    assert r.status_code == 200
    d = r.json()
    for k in ("web", "bot", "system", "cache", "skycrypt", "pending_task_requests"):
        assert k in d
    assert d["web"]["pid"] > 0

    await pc.set_raw("expired-test:1", b"x", 1)
    # 直接插入一条已过期记录更稳定
    import app.database as db
    from app.database.models_business import KVCache
    from app.core.timeutil import utcnow
    from datetime import timedelta

    async with db.async_session_factory() as s:
        s.add(KVCache(key="expired-test:2", value=b"x", expires_at=utcnow() - timedelta(seconds=5), updated_at=utcnow()))
        await s.commit()

    r = await admin_client.post("/api/admin/system/cache/clear", json={"scope": "expired"})
    assert r.status_code == 200 and r.json()["deleted"] >= 1
    r = await admin_client.post("/api/admin/system/cache/clear", json={"scope": "prefix", "prefix": "x"})
    assert r.status_code == 400
    r = await admin_client.post("/api/admin/system/cache/clear", json={"scope": "prefix", "prefix": "expired-test:"})
    assert r.status_code == 200
    r = await admin_client.post("/api/admin/system/cache/clear", json={"scope": "bad"})
    assert r.status_code == 400

    # 非 systemd 环境拒绝重启 Web；Bot 重启只入队
    r = await admin_client.post("/api/admin/system/restart", json={"service": "web"})
    assert r.status_code == 400
    r = await admin_client.post("/api/admin/system/restart", json={"service": "bot"})
    assert r.status_code == 200 and r.json()["queued"] is True
    r = await admin_client.post("/api/admin/system/restart", json={"service": "nope"})
    assert r.status_code == 400


async def test_settings_log_level_and_skycrypt_key(admin_client, monkeypatch):
    from app.core.config.settings import settings
    from app.services import app_settings, skycrypt

    base_log = getattr(settings, "log_level", "INFO")
    base_sky = settings.skycrypt_api_key
    try:
        r = await admin_client.get("/api/admin/settings")
        items = {x["key"]: x for x in r.json()["items"]}
        assert items["skycrypt_api_key"]["masked"] is True
        assert items["log_level"]["choices"] == ["DEBUG", "INFO", "WARNING", "ERROR"]

        r = await admin_client.put("/api/admin/settings/log_level", json={"value": "DEBUG"})
        assert r.status_code == 200 and settings.log_level == "DEBUG"
        r = await admin_client.put("/api/admin/settings/log_level", json={"value": "LOUD"})
        assert r.status_code == 400
        r = await admin_client.delete("/api/admin/settings/log_level")
        assert r.status_code == 200 and settings.log_level == base_log

        r = await admin_client.put("/api/admin/settings/skycrypt_api_key", json={"value": "skycrypt_secret_xyz"})
        assert r.status_code == 200 and settings.skycrypt_api_key == "skycrypt_secret_xyz"
        r = await admin_client.get("/api/admin/settings")
        item = next(x for x in r.json()["items"] if x["key"] == "skycrypt_api_key")
        assert item["configured"] is True and item["value"] == "••••••"
        assert "skycrypt_secret_xyz" not in r.text
        # 留空不修改
        r = await admin_client.put("/api/admin/settings/skycrypt_api_key", json={"value": ""})
        assert r.json().get("unchanged") is True and settings.skycrypt_api_key == "skycrypt_secret_xyz"

        async def fake_test(test_name="steve"):
            return {"ok": True, "status": 200, "message": "SkyCrypt API Key 可用（鉴权通过）"}

        monkeypatch.setattr(skycrypt, "test_key", fake_test)
        r = await admin_client.post("/api/admin/settings/test/skycrypt_api_key")
        assert r.status_code == 200 and r.json()["ok"] is True
    finally:
        await app_settings.reset_setting("log_level")
        await app_settings.reset_setting("skycrypt_api_key")
        assert settings.log_level == base_log
        assert settings.skycrypt_api_key == base_sky

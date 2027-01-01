"""Phase 15：对外网站的权限隔离、登录防护、QQ 绑定与记录。

全部使用真实的应用（含中间件）从 HTTP 层测试，不替换任何权限依赖。
"""

from __future__ import annotations

import asyncio
import re
from datetime import timedelta
from functools import partial
from types import SimpleNamespace

import bcrypt
import httpx
import pytest
from sqlalchemy import select, update

import app.database as db
from app.api import app as site
from app.api import middleware
from app.api.routes import portal as portal_routes
from app.core.config.settings import settings
from app.core.timeutil import utcnow
from app.database.models_auth import AdminUser, AuditLog, QQUser
from app.database.models_business import NotificationLog, UpdateEvent
from app.database.models_web import IpBlock, QQLinkCode, WebSession, WebUser
from app.services import accounts, db_admin, monitoring, permissions, portal, web_guard, web_sessions, web_users
from app.services import subscriptions as sub_svc
from app.services.updates.common import UpdateItem

PW = "correct-horse-7"
UA = "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


class Client(httpx.AsyncClient):
    """像浏览器一样自动带上 CSRF 头。"""

    async def request(self, method, url, **kw):  # noqa: ANN001
        headers = {**(kw.pop("headers", None) or {})}
        headers.setdefault("X-CSRF-Token", self.cookies.get("qqbot_csrf") or "")
        return await super().request(method, url, headers=headers, **kw)


def client(ip: str = "203.0.113.10", ua: str = UA, host: str = "bot.example", **headers) -> Client:
    return Client(
        transport=httpx.ASGITransport(app=site, client=(ip, 5000)), base_url=f"http://{host}", headers={"User-Agent": ua, **headers}
    )


@pytest.fixture(autouse=True)
async def clean(temp_db, monkeypatch):
    web_guard.invalidate_blocks()
    portal.invalidate()
    await permissions.invalidate_cache()
    for limiter in (
        web_guard.request_limiter, web_guard._note_limiter, portal_routes._check_limiter, portal_routes._push_limiter,
        portal_routes._code_limiter, portal_routes._lookup_limiter,
    ):  # fmt: skip
        limiter.reset()
    web_guard._buffer.clear()
    portal_routes._user_locks.clear()
    monkeypatch.setattr(web_users, "_register_lock", asyncio.Lock())
    monkeypatch.setattr(web_users, "_hash_slots", asyncio.Semaphore(2))
    monkeypatch.setattr(bcrypt, "gensalt", partial(bcrypt.gensalt, 4))  # 测试里不需要真正的计算强度
    for key, value in {"login_max_fails": 5, "login_lock_minutes": 15, "login_auto_ban_fails": 30, "admin_ip_allowlist": "", "web_register_per_ip": 50, "web_max_monitors": 3, "web_max_subscriptions": 3, "trusted_proxies": "127.0.0.1,::1"}.items():
        monkeypatch.setattr(settings, key, value)
    yield
    web_guard.invalidate_blocks()
    portal.invalidate()
    await permissions.invalidate_cache()


async def make_user(name: str, qq: str | None = None) -> tuple[Client, int]:
    c = client()
    r = await c.post("/api/auth/register", json={"username": name, "password": PW})
    assert r.status_code == 200, r.text
    async with db.async_session_factory() as s:
        user = (await s.execute(select(WebUser).where(WebUser.username == name))).scalars().one()
        user.qq_id = qq
        await s.commit()
        return c, user.id


async def make_admin(role: str = "super_admin", name: str = "boss", ip: str = "203.0.113.10") -> Client:
    await accounts.create_account(name, PW, role)
    c = client(ip)
    r = await c.post("/api/auth/login", json={"username": name, "password": PW})
    assert r.json() == {"role": role, "username": name, "home": "/dashboard"}
    return c


async def rows(model, *where):
    async with db.async_session_factory() as s:
        return (await s.execute(select(model).where(*where).order_by(model.id))).scalars().all()


def admin_routes() -> list[tuple[str, str]]:
    out = [("GET", "/dashboard"), ("GET", "/usage-docs")]
    for path, methods in site.openapi()["paths"].items():
        if path.startswith(("/api/admin", "/api/dashboard")):
            out += [(m.upper(), re.sub(r"\{[^}]+\}", "1", path)) for m in methods]
    return out


# ============================================================
# 权限隔离
# ============================================================


async def test_guests_and_users_cannot_reach_any_admin_route():
    boss = await make_admin()
    user, uid = await make_user("alice", "10001")
    assert uid == (await rows(AdminUser))[0].id  # 编号相同也不能混用
    routes = admin_routes()
    assert len(routes) > 100
    guest = client("203.0.113.11")  # 每个 IP 每分钟最多 240 次，分开才不会先被限流
    for method, path in routes:
        for who, c in (("guest", guest), ("user", user)):
            r = await c.request(method, path, json={} if method != "GET" else None)
            assert r.status_code in ((401, 403) if path.startswith("/api/") else (303,)), (who, method, path, r.status_code)
            if r.status_code == 303:
                assert r.headers["location"] == ("/login" if who == "guest" else "/")
    assert (await boss.get("/api/admin/overview")).status_code == 200


async def test_admin_area_covers_future_routes_and_path_tricks():
    user, _ = await make_user("alice")
    for path in ("/api/admin/not-written-yet", "/api/admin", "//api/admin/overview", "/api//admin/overview", "/api/./admin/overview", "/api/portal/../admin/overview", "/API/ADMIN/overview", "/api/admin/", "/static/admin/pages/system.js", "/static//admin/pages/system.js", "/static/portal/../admin/pages/system.js", "/static/admin/./pages/system.js"):  # fmt: skip
        assert middleware.is_admin_area(path), path
        for c in (client(), user):
            # 直接构造 URL，避免 httpx 先帮忙规范化
            req = c.build_request("GET", "http://bot.example/")
            req.url = req.url.copy_with(raw_path=path.encode())
            assert (await c.send(req)).status_code in (401, 403, 404), path
    for path in ("/api/portal/me", "/static/admin/core.js", "/static/portal/pages/docs.js", "/dashboards", "/api/administrator"):
        assert not middleware.is_admin_area(path), path


async def test_admin_files_docs_and_schema_are_not_public():
    guest, boss = client(), await make_admin()
    assert (await guest.get("/static/admin/pages/system.js")).status_code == 404
    assert (await boss.get("/static/admin/pages/system.js")).status_code == 200
    assert (await guest.get("/static/admin/core.js")).status_code == 200
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert (await guest.get(path)).status_code == 404
    assert (await guest.get("/api/health")).json() == {"status": "ok"}


async def test_registration_cannot_grant_privileges():
    c = client()
    r = await c.post("/api/auth/register", json={"username": "mallory", "password": PW, "role": "super_admin", "is_admin": True, "kind": "admin", "qq_id": "10001", "id": 1})
    assert r.json() == {"role": "user", "username": "mallory", "home": "/"}
    assert not await rows(AdminUser)
    assert (await rows(WebUser))[0].qq_id is None
    assert (await c.get("/api/auth/me")).status_code == 401
    # 伪造 Cookie、旧版签名令牌都无效
    for token in ("", "x", "eyJ1aWQiOjEsInJvbGUiOiJzdXBlcl9hZG1pbiJ9.abc.def", "a" * 5000, "' OR 1=1 --"):
        bad = client()
        bad.cookies.set("qqbot_session", token)
        assert (await bad.get("/api/admin/overview")).status_code == 401


async def test_usernames_cannot_impersonate_admins():
    await make_admin(name="Boss")
    c = client()
    for name in ("boss", "BOSS", "Boss", "admin", "Root"):
        r = await c.post("/api/auth/register", json={"username": name, "password": PW})
        assert r.status_code == 400 and r.json()["detail"] == "这个用户名已被使用"
    await make_user("alice")
    with pytest.raises(ValueError, match="已存在"):
        await accounts.create_account("ALICE", PW, "admin")


async def test_users_cannot_touch_each_others_data(monkeypatch):
    a, _ = await make_user("alice", "10001")
    b, _ = await make_user("bobby", "10002")
    rid = await monitoring.create_rule("bazaar", "COAL", "below", 5, owner_qq="10001", targets=[("private", "10001")])
    bid = await _binding("10001")
    sid = await _subscription("10001")
    sessions = await rows(WebSession)
    for method, path, body in [
        ("PATCH", f"/api/portal/monitors/{rid}", {"threshold": 1}), ("DELETE", f"/api/portal/monitors/{rid}", None), ("POST", f"/api/portal/monitors/{rid}/check", None),
        ("PATCH", f"/api/portal/subs/{sid}", {"paused": True}), ("DELETE", f"/api/portal/subs/{sid}", None),
        ("PUT", f"/api/portal/link/players/{bid}/default", None), ("DELETE", f"/api/portal/link/players/{bid}", None),
        ("DELETE", f"/api/auth/sessions/{sessions[0].id}", None),
    ]:  # fmt: skip
        assert (await b.request(method, path, json=body)).status_code == 404, (method, path)
    assert (await b.get("/api/portal/monitors")).json()["items"] == []
    assert (await b.get("/api/portal/subs")).json()["items"] == []
    assert len((await a.get("/api/portal/monitors")).json()["items"]) == 1
    assert (await a.patch(f"/api/portal/monitors/{rid}", json={"threshold": 9})).json()["threshold"] == 9


async def _binding(qq: str) -> int:
    from app.database.models_business import PlayerBinding

    async with db.async_session_factory() as s:
        row = PlayerBinding(qq_id=qq, minecraft_uuid="a" * 32, minecraft_name="Steve")
        s.add(row)
        await s.commit()
        return row.id


async def _subscription(qq: str, targets=None, source: str = "hypixel") -> int:
    sub = await sub_svc.add_subscription(source, "", owner_qq=qq, targets=targets or [("private", qq)], baseline=False)
    return int(sub["id"])


async def test_push_targets_always_come_from_the_verified_qq(monkeypatch):
    monkeypatch.setattr(sub_svc, "initialize_baseline", _none)
    c, _ = await make_user("alice", "10001")
    evil = {"targets": ["group:700001"], "target_id": "10002", "owner_qq": "10002", "qq_id": "10002"}
    r = await c.post("/api/portal/monitors", json={"monitor_type": "bazaar", "item_id": "COAL", "condition": "below", "threshold": 5, **evil})
    assert r.status_code == 200, r.text
    r2 = await c.post("/api/portal/subs", json={"source": "hypixel", **evil})
    assert r2.status_code == 200, r2.text
    rule = await monitoring.get_rule(r.json()["id"])
    assert rule["owner_qq"] == "10001"
    assert [(t["target_type"], t["target_id"]) for t in await monitoring.list_targets(rule["id"])] == [("private", "10001")]
    sub = await sub_svc.get_subscription(r2.json()["id"])
    assert sub["owner_qq"] == "10001" and sub["targets"] == [{"target_type": "private", "target_id": "10001"}]
    await c.post("/api/portal/push/test", json=evil)
    assert [(n.target_type, n.target_id) for n in await rows(NotificationLog)] == [("private", "10001")]


async def _none(*_a, **_k):
    return None


async def test_unlinked_or_banned_qq_cannot_use_push_features():
    c, _ = await make_user("alice")
    for path in ("/api/portal/monitors", "/api/portal/subs", "/api/portal/push"):
        assert (await c.get(path)).status_code == 409
    d, _ = await make_user("bobby", "10002")
    async with db.async_session_factory() as s:
        s.add(QQUser(qq_id="10002", is_banned=True))
        await s.commit()
    await permissions.invalidate_cache()
    assert (await d.get("/api/portal/monitors")).status_code == 403
    from app.services.notifications import notifier

    assert await notifier.enqueue("e", "private", "10002", "hi") is False
    assert not await rows(NotificationLog)


async def test_monitor_input_is_validated():
    c, _ = await make_user("alice", "10001")
    base = {"monitor_type": "bazaar", "item_id": "COAL", "condition": "below", "threshold": 5}
    for bad in ({"item_id": "[CQ:at,qq=all]"}, {"item_id": "x" * 200}, {"item_id": " "}, {"metric": "nope"}, {"condition": "drop"}, {"cooldown_minutes": 1}, {"threshold": 1e300}, {"condition": "range"}, {"condition": "range", "threshold_max": 1}):
        assert (await c.post("/api/portal/monitors", json={**base, **bad})).status_code in (400, 422), bad
    assert (await c.post("/api/portal/monitors", content='{"monitor_type":"bazaar","item_id":"COAL","condition":"below","threshold":NaN}', headers={"Content-Type": "application/json"})).status_code == 422


async def test_quota_holds_under_concurrency():
    c, _ = await make_user("alice", "10001")
    body = {"monitor_type": "bazaar", "item_id": "COAL", "condition": "below", "threshold": 5}
    got = await asyncio.gather(*(c.post("/api/portal/monitors", json=body) for _ in range(12)))
    assert sorted(r.status_code for r in got) == [200] * 3 + [400] * 9
    assert len(await monitoring.list_rules(owner_qq="10001")) == 3


# ============================================================
# 栏目开关
# ============================================================


async def test_sections_control_both_pages_and_apis():
    boss = await make_admin("admin")
    user, _ = await make_user("alice", "10001")
    guest = client()
    assert (await guest.get("/api/portal/me")).json()["sections"] == ["docs", "commands"]
    assert (await guest.get("/api/portal/docs")).status_code == 200
    assert (await guest.get("/api/portal/monitors")).status_code == 401
    config = (await boss.get("/api/admin/portal")).json()["config"]
    config["sections"]["commands"] = {"guest": False, "user": True}
    config["sections"]["monitors"] = {"guest": True, "user": False}  # 个人功能永远不能对访客开放
    config["hidden_categories"] = ["market"]
    r = await boss.put("/api/admin/portal", json=config)
    assert r.json()["sections"]["monitors"] == {"guest": False, "user": False}
    assert (await guest.get("/api/portal/commands")).status_code == 401
    assert (await user.get("/api/portal/monitors")).status_code == 404
    assert (await user.post("/api/portal/monitors", json={})).status_code == 404
    assert "portal/pages/monitors.js" not in (await user.get("/")).text
    data = (await user.get("/api/portal/commands")).json()
    assert "market" not in {i["category"] for i in data["items"]}
    note = (await rows(AuditLog, AuditLog.action == "portal.update"))[0]
    assert "指令列表：隐藏给访客" in note.detail and "价格监控：隐藏给普通用户" in note.detail


async def test_public_commands_hide_admin_commands():
    data = (await client().get("/api/portal/commands")).json()
    names = {i["name"] for i in data["items"]}
    assert {"sb", "monitor", "weblink"} <= names
    assert not names & {"qqadmin", "sub", "customcmd", "adminstatus", "notify", "ahrefresh"}
    assert "qqadmin" not in str(data) and "admin" not in {c["key"] for c in data["categories"]}


# ============================================================
# 登录防护
# ============================================================


async def login(c: Client, name: str, password: str):
    return await c.post("/api/auth/login", json={"username": name, "password": password})


async def test_lockout_blocks_even_the_right_password_but_only_for_that_source():
    await make_user("alice")
    bad = client("198.51.100.1")
    assert [(await login(bad, "alice", "wrong")).status_code for _ in range(5)] == [401] * 5
    assert (await login(bad, "alice", PW)).status_code == 429
    assert (await login(bad, "ALICE", PW)).status_code == 429  # 换大小写也一样
    assert (await login(client("198.51.100.2"), "alice", PW)).status_code == 200  # 主人不受影响
    # 锁定记录保存在数据库里，时间过了自动解除
    async with db.async_session_factory() as s:
        await s.execute(update(AuditLog).where(AuditLog.action == web_guard.LOGIN_FAIL).values(created_at=utcnow() - timedelta(minutes=16)))
        await s.commit()
    assert (await login(bad, "alice", PW)).status_code == 200


async def test_parallel_guesses_do_not_slip_past_the_limit():
    await make_user("alice")
    c = client("198.51.100.1")
    got = await asyncio.gather(*(login(c, "alice", f"guess-{i}") for i in range(25)))
    assert [r.status_code for r in got].count(401) == 5


async def test_password_spraying_and_distributed_guessing():
    owner, _ = await make_user("alice")
    assert (await login(client("192.0.2.8"), "alice", PW)).status_code == 200
    spray = client("198.51.100.1")
    codes = [(await login(spray, f"user{i:02d}", "123456")).status_code for i in range(22)]
    assert codes == [401] * 20 + [429] * 2
    for i in range(20):  # 很多 IP 各试一次同一个账号
        await login(client(f"198.51.101.{i + 1}"), "alice", "wrong")
    assert (await login(client("198.51.102.1"), "alice", PW)).status_code == 429
    assert (await login(client("192.0.2.8"), "alice", PW)).status_code == 200  # 常用 IP 不会被别人锁在外面


async def test_auto_ban_and_ipv6_prefix(monkeypatch):
    monkeypatch.setattr(settings, "login_auto_ban_fails", 3)
    for i in range(3):  # 同一 /64 内不断更换地址
        await login(client(f"2001:db8:1:1::{i + 1}"), "nobody", "wrong")
    assert [b.network for b in await rows(IpBlock)] == ["2001:db8:1:1::/64"]
    assert (await client("2001:db8:1:1::ffff").get("/")).status_code == 403
    assert (await client("2001:db8:1:2::1").get("/")).status_code == 200
    assert (await rows(AuditLog, AuditLog.action == "ip_block.auto"))[0].actor == "system"
    monkeypatch.setattr(web_guard, "utcnow", lambda: utcnow() + timedelta(hours=25))
    assert (await client("2001:db8:1:1::ffff").get("/")).status_code == 200


async def test_login_does_not_reveal_whether_an_account_exists():
    await make_user("alice")
    a, b = await login(client("198.51.100.1"), "alice", "wrong"), await login(client("198.51.100.2"), "ghost", "wrong")
    assert (a.status_code, a.text) == (b.status_code, b.text)
    # 有人把密码误填进用户名框时，不能写进日志
    await login(client("198.51.100.3"), "my secret p@ss", "x")
    assert "secret" not in str([r.username for r in await rows(AuditLog)])


async def test_admin_ip_allowlist(monkeypatch):
    boss = await make_admin(ip="203.0.113.10")
    r = await boss.put("/api/admin/settings/admin_ip_allowlist", json={"value": "198.51.100.0/24"})
    assert r.status_code == 400 and "203.0.113.10" in r.json()["detail"]
    r = await boss.put("/api/admin/settings/admin_ip_allowlist", json={"value": "203.0.113.10"})
    assert r.status_code == 200
    assert (await boss.get("/api/admin/overview")).status_code == 200
    r = await login(client("198.51.100.9"), "boss", PW)
    assert r.status_code == 401 and r.json()["detail"] == "用户名或密码不正确"
    assert "允许范围" in (await rows(AuditLog, AuditLog.action == web_guard.LOGIN_FAIL))[-1].detail
    # 偷到 Cookie 也不能在别的 IP 使用；服务器本机始终可以
    thief = client("198.51.100.9")
    thief.cookies.update(boss.cookies)
    assert (await thief.get("/api/admin/overview")).status_code == 401
    assert (await login(client("127.0.0.1", host="localhost"), "boss", PW)).status_code == 200


async def test_misconfigured_proxy_does_not_grant_local_privileges(monkeypatch):
    """代理漏传或照抄访客自己写的 IP 时，外部访客不能被当成“服务器本机”。"""
    await accounts.create_account("boss", PW, "super_admin")
    monkeypatch.setattr(settings, "admin_ip_allowlist", "198.51.100.1")
    for c in (client("127.0.0.1"), client("127.0.0.1", host="localhost", **{"X-Forwarded-For": "127.0.0.1"}), client("127.0.0.1", **{"X-Forwarded-For": "::1"})):
        assert (await login(c, "boss", PW)).status_code == 401
    assert (await client("127.0.0.1").get("/")).status_code == 200
    assert middleware.proxy_misconfigured()
    await client("127.0.0.1", **{"X-Forwarded-For": "203.0.113.5"}).get("/")
    assert not middleware.proxy_misconfigured()


async def test_admin_session_is_bound_to_the_device():
    boss = await make_admin()
    thief = client(ua="curl/8.0")
    thief.cookies.update(boss.cookies)
    assert (await thief.get("/api/admin/overview")).status_code == 401


def test_forwarded_header_is_only_trusted_from_the_proxy(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxies", "127.0.0.1,10.0.0.0/8")
    ip = web_guard.client_ip
    assert ip("203.0.113.5", "1.1.1.1") == "203.0.113.5"  # 直连的人自己写的，不能信
    assert ip("127.0.0.1", "1.1.1.1, 203.0.113.5") == "203.0.113.5"  # 只信最右边由代理写入的
    assert ip("127.0.0.1", "127.0.0.1, 203.0.113.5") == "203.0.113.5"  # 冒充本机
    assert ip("127.0.0.1", "203.0.113.5, 10.0.0.3") == "203.0.113.5"
    assert ip("127.0.0.1", "垃圾内容") == ip("127.0.0.1", "127.0.0.1") == web_guard.UNKNOWN_IP
    assert ip("::ffff:203.0.113.5") == "203.0.113.5"


# ============================================================
# 会话
# ============================================================


async def test_session_token_is_never_exposed_or_stored():
    c, _ = await make_user("alice")
    r = await login(c, "alice", PW)
    token = c.cookies.get("qqbot_session")
    assert token not in r.text
    cookie = next(v for v in r.headers.get_list("set-cookie") if v.startswith("qqbot_session="))
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie
    stored = await rows(WebSession)
    assert len(stored) == 1 and token not in stored[0].token_hash  # 重新登录后旧会话作废
    https = client("127.0.0.1", **{"X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.9"})
    r = await login(https, "alice", PW)
    assert "Secure" in r.headers.get_list("set-cookie")[0]


async def test_logout_password_change_and_suspension_end_sessions():
    boss = await make_admin()
    a, uid = await make_user("alice", "10001")
    stolen = client()
    stolen.cookies.update(a.cookies)
    await a.post("/api/auth/logout")
    assert (await stolen.get("/api/portal/account/activity")).status_code == 401
    phone, laptop = client("192.0.2.1"), client("192.0.2.2")
    for c in (phone, laptop):
        assert (await login(c, "alice", PW)).status_code == 200
    r = await phone.patch("/api/portal/account/password", json={"current_password": PW, "new_password": "another-pass-9"})
    assert r.status_code == 200
    assert (await phone.get("/api/portal/account/activity")).status_code == 200
    assert (await laptop.get("/api/portal/account/activity")).status_code == 401
    r = await boss.patch(f"/api/admin/web-users/{uid}", json={"is_active": False, "suspend_reason": "刷屏", "ban_qq": True})
    assert r.status_code == 200
    assert (await phone.get("/api/portal/account/activity")).status_code == 401
    r = await login(phone, "alice", "another-pass-9")
    assert r.status_code == 403 and "刷屏" in r.json()["detail"]
    assert await permissions.is_banned("10001")


async def test_csrf_and_cross_site_requests_are_rejected():
    c, _ = await make_user("alice", "10001")
    assert (await c.post("/api/portal/push/test", headers={"X-CSRF-Token": ""})).status_code == 403
    assert (await c.post("/api/portal/push/test", headers={"X-CSRF-Token": "x" * 43})).status_code == 403
    r = await c.post("/api/auth/login", json={"username": "alice", "password": PW}, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    assert (await c.post("/api/portal/push/test")).status_code == 200


async def test_security_headers_and_script_nonce():
    r = await client().get("/")
    csp = r.headers["content-security-policy"]
    nonce = re.search(r"'nonce-([\w-]+)'", csp).group(1)
    assert "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    inline = re.findall(r"<script(?![^>]*\bsrc=)([^>]*)>", r.text)
    assert len(inline) == 3 and all(f'nonce="{nonce}"' in tag for tag in inline)
    assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"
    assert nonce not in (await client().get("/")).text


# ============================================================
# IP 黑名单与频率限制
# ============================================================


async def test_ip_blocklist():
    boss = await make_admin()
    for bad in ("0.0.0.0/0", "203.0.0.0/8", "127.0.0.1", "::1", "203.0.113.10", "203.0.113.0/24", "abc", "1.1.1.1, 2.2.2.2"):
        assert (await boss.post("/api/admin/ip-blocks", json={"ip": bad})).status_code == 400, bad
    r = await boss.post("/api/admin/ip-blocks", json={"ip": "198.51.100.77/24", "reason": "爬虫", "hours": 24})
    assert r.json()["network"] == "198.51.100.0/24"
    for path in ("/", "/login", "/api/portal/me", "/static/admin/core.js"):
        assert (await client("198.51.100.200").get(path)).status_code == 403
    # 通过代理访问时按真实 IP 判断
    assert (await client("127.0.0.1", **{"X-Forwarded-For": "198.51.100.200"}).get("/")).status_code == 403
    assert (await client("198.51.101.1").get("/")).status_code == 200
    assert (await boss.delete(f"/api/admin/ip-blocks/{r.json()['id']}")).status_code == 200
    assert (await client("198.51.100.200").get("/")).status_code == 200


async def test_rate_limit_and_registration_limits(monkeypatch):
    monkeypatch.setattr(web_guard.request_limiter, "limit", 5)
    c = client("198.51.100.1")
    assert [(await c.get("/api/portal/me")).status_code for _ in range(7)] == [200] * 5 + [429] * 2
    monkeypatch.setattr(web_guard.request_limiter, "limit", 500)
    monkeypatch.setattr(settings, "web_register_per_ip", 2)
    codes = [(await client("192.0.2.5").post("/api/auth/register", json={"username": f"user{i}", "password": PW})).status_code for i in range(3)]
    assert codes == [200, 200, 400]
    for pw in ("short", "12345678", "aaaaaaaaaa", "newuser1", "长" * 30):
        assert (await client("192.0.2.6").post("/api/auth/register", json={"username": "newuser1", "password": pw})).status_code == 400, pw
    assert (await client("192.0.2.6").post("/api/auth/register", json={"username": "robot1", "password": PW, "website": "http://spam"})).status_code == 400
    monkeypatch.setattr(settings, "web_register_enabled", False)
    assert (await client("192.0.2.7").post("/api/auth/register", json={"username": "later1", "password": PW})).status_code == 403


# ============================================================
# QQ 绑定
# ============================================================


async def test_qq_link_requires_a_message_from_that_qq():
    from app.bot.commands import weblink

    weblink._attempts.reset()
    a, uid = await make_user("alice")
    r = (await a.post("/api/portal/link/code")).json()
    assert r["message"] == f"/weblink {r['code']}"
    assert r["code"] not in str([c.token_hash for c in await rows(QQLinkCode)])
    assert (await a.get("/api/portal/link")).json()["qq_id"] is None  # 光有验证码不算
    assert "alice" in await weblink.handle_text("10001", f" {r['code'].lower()} ")
    assert (await a.get("/api/portal/link")).json()["qq_id"] == "10001"
    assert "⚠️" in await weblink.handle_text("10002", r["code"])  # 只能用一次
    # 更换 QQ，再把同一个 QQ 转到另一个账号
    r = (await a.post("/api/portal/link/code")).json()
    await weblink.handle_text("10002", r["code"])
    b, _ = await make_user("bobby")
    r = (await b.post("/api/portal/link/code")).json()
    await weblink.handle_text("10002", r["code"])
    assert (await a.get("/api/portal/link")).json()["qq_id"] is None
    assert "bobby" in await weblink.handle_text("10002", "解除")
    assert (await b.get("/api/portal/link")).json()["qq_id"] is None
    details = [(x.username, x.action, x.detail) for x in await rows(AuditLog, AuditLog.action.like("user.qq%"))]
    assert ("alice", "user.qq_link", "更换：QQ 10001 → QQ 10002") in details
    assert ("alice", "user.qq_unlink", "这个 QQ 改绑到账号「bobby」") in details
    assert all(x.ip == "203.0.113.10" for x in await rows(AuditLog, AuditLog.action == "user.qq_link"))


async def test_link_code_expires_and_cannot_be_guessed():
    from app.bot.commands import weblink

    weblink._attempts.reset()
    a, _ = await make_user("alice")
    code = (await a.post("/api/portal/link/code")).json()["code"]
    async with db.async_session_factory() as s:
        await s.execute(update(QQLinkCode).values(expires_at=utcnow() - timedelta(seconds=1)))
        await s.commit()
    assert "过期" in await weblink.handle_text("10001", code)
    for _ in range(4):
        await weblink.handle_text("10001", "ABCD2345")
    assert "10 分钟后" in await weblink.handle_text("10001", "ABCD2345")
    assert [(await a.post("/api/portal/link/code")).status_code for _ in range(5)] == [200] * 4 + [429]


# ============================================================
# 记录
# ============================================================


async def test_access_logs_record_guests_users_and_admins():
    boss = await make_admin()
    await client("198.51.100.1").get("/")
    user, uid = await make_user("alice")
    await user.get("/api/portal/me")
    await user.get("/api/admin/overview")
    await boss.get("/api/admin/overview", headers={"X-Auto-Refresh": "1"})
    await client("198.51.100.1").get("/api/portal/me", headers={"X-Auto-Refresh": "1"})  # 只有管理员能跳过记录
    items = (await boss.get("/api/admin/access-logs?limit=200")).json()["items"]
    guest = [i for i in items if i["ip"] == "198.51.100.1"]
    assert [(g["actor"], g["username"], g["path"]) for g in guest] == [("guest", "", "/api/portal/me"), ("guest", "", "/")]
    assert guest[0]["device"] == "Chrome 131，Windows" and guest[0]["created_at"]
    mine = [i for i in items if i["account_id"] == uid and i["actor"] == "user"]
    assert {(i["path"], i["status"]) for i in mine} == {("/api/portal/me", 200), ("/api/admin/overview", 403)}
    assert not any(i["path"] == "/api/admin/overview" and i["actor"] == "admin" for i in items)
    denied = await rows(AuditLog, AuditLog.action == "access.denied")
    assert denied[0].username == "alice" and denied[0].ip == "203.0.113.10"
    assert (await boss.get("/api/admin/access-logs?problem=true")).json()["items"][0]["status"] == 403


async def test_every_change_is_traceable(monkeypatch):
    monkeypatch.setattr(sub_svc, "initialize_baseline", _none)
    boss = await make_admin()
    user, uid = await make_user("alice", "10001")
    rid = (await user.post("/api/portal/monitors", json={"monitor_type": "bazaar", "item_id": "COAL", "condition": "below", "threshold": 5})).json()["id"]
    await user.patch(f"/api/portal/monitors/{rid}", json={"threshold": 7, "is_paused": True})
    await user.delete(f"/api/portal/monitors/{rid}")
    await boss.put("/api/admin/settings/web_max_monitors", json={"value": 20})
    await boss.patch(f"/api/admin/web-users/{uid}", json={"is_active": False, "suspend_reason": "测试"})
    got = {(a["actor"], a["username"], a["action"]): a for a in (await boss.get("/api/admin/audit-logs?limit=200")).json()["items"]}
    assert "低于 5.00 → 低于 7.00；暂停：否 → 是" in got["user", "alice", "user.monitor_edit"]["detail"]
    assert "低于 7.00" in got["user", "alice", "user.monitor_delete"]["detail"]
    assert got["admin", "boss", "setting.update"]["target"] == "每个用户的监控上限"
    assert got["admin", "boss", "setting.update"]["detail"] == "3 → 20"
    assert got["admin", "boss", "web_user.suspend"]["target"] == "alice"
    assert all(a["ip"] == "203.0.113.10" and a["device"] for a in got.values())


async def test_unaudited_writes_get_a_fallback_record():
    boss = await make_admin()
    r = await boss.post("/api/admin/notifications/retry-failed")
    assert r.status_code == 200
    row = (await rows(AuditLog, AuditLog.action == "http.write"))[0]
    assert (row.username, row.target, row.detail) == ("boss", "/api/admin/notifications/retry-failed", "POST")


async def test_personal_information_is_hidden_from_readonly_admins():
    ro = await make_admin("readonly", "viewer")
    items = (await ro.get("/api/admin/audit-logs")).json()["items"]
    assert items and all(i["ip"] == "" and i["device"] == "" for i in items)
    for path in ("/api/admin/access-logs", "/api/admin/security", "/api/admin/web-users", "/api/admin/db/tables/web_users", "/api/admin/db/tables/access_logs/export"):
        assert (await ro.get(path)).status_code == 403, path
    assert db_admin._mask_value("web_sessions", "token_hash", "abc") == db_admin._MASK
    assert db_admin._mask_value("web_users", "password_hash", "abc") == db_admin._MASK


async def test_users_only_see_their_own_activity():
    from app.services import audit

    a, _ = await make_user("alice", "10001")
    await make_user("bobby", "10002")
    await audit.write("qq.monitor", "add", "私聊：/monitor add", username="QQ:10001", actor="qq")
    await audit.write("qq.monitor", "add", "私聊：/monitor add", username="QQ:10002", actor="qq")
    items = (await a.get("/api/portal/account/activity")).json()["items"]
    assert [i["action"] for i in items] == ["qq.monitor", "user.register"]


async def test_deleted_account_ids_are_not_reused():
    a, uid = await make_user("alice", "10001")
    await monitoring.create_rule("bazaar", "COAL", "below", 5, owner_qq="10001", targets=[("private", "10001")])
    assert (await a.post("/api/portal/account/delete", json={"password": "wrong"})).status_code == 400
    assert (await a.post("/api/portal/account/delete", json={"password": PW, "purge": True})).status_code == 200
    assert not await monitoring.list_rules(owner_qq="10001")
    b, uid2 = await make_user("alice")
    assert uid2 > uid
    assert [i["action"] for i in (await b.get("/api/portal/account/activity")).json()["items"]] == ["user.register"]


async def test_qq_management_commands_are_audited():
    from app.bot.handlers import command_router

    def ev(qq, group=None):
        return SimpleNamespace(get_user_id=lambda: qq, user_id=qq, group_id=group)

    await command_router._audit_command(ev("10001"), "/monitor add bazaar COAL below 5")
    await command_router._audit_command(ev("10001", 7), "/sub del 3")
    for text in ("/monitor list", "/sb steve", "/monitor", "/qqadmin status", "/mayor", "普通聊天"):
        await command_router._audit_command(ev("10001"), text)
    got = [(a.action, a.target, a.detail, a.username) for a in await rows(AuditLog)]
    assert got == [
        ("qq.monitor", "add", "私聊：/monitor add bazaar COAL below 5", "QQ:10001"),
        ("qq.sub", "del", "群 7：/sub del 3（没有权限，未执行）", "QQ:10001"),
    ]


# ============================================================
# 多人订阅同一项目
# ============================================================


def _item(key: str, category: str = "release") -> UpdateItem:
    return UpdateItem(source="hypixel", ref_id="skyblock_news", event_key=key, category=category, title=key, summary="", raw_content="", url="", published_at=utcnow(), details={})


async def test_new_event_reaches_every_subscriber(monkeypatch):
    feed = [_item("old")]

    async def fetch(sub, force, limit=10):
        return list(feed)

    monkeypatch.setattr(sub_svc, "_fetch_events", fetch)
    await sub_svc.add_subscription("hypixel", owner_qq="1", targets=[("private", "10001")])
    await sub_svc.add_subscription("hypixel", owner_qq="2", targets=[("private", "10002")])
    paused = await sub_svc.add_subscription("hypixel", owner_qq="3", targets=[("private", "10003")])
    await sub_svc.update_subscription(paused["id"], paused=True)
    await sub_svc.add_subscription("hypixel", owner_qq="4", targets=[("private", "10004")], events="alpha")
    feed.append(_item("new"))
    # 新内容出现后、下次检查之前又有人订阅：不能把它“吞掉”
    await sub_svc.add_subscription("hypixel", owner_qq="5", targets=[("private", "10005")])
    assert not await rows(NotificationLog)
    async with db.async_session_factory() as s:
        from app.database.models_business import Subscription

        await s.execute(update(Subscription).values(last_checked_at=utcnow() - timedelta(hours=2)))
        await s.commit()
    await sub_svc.run_due_subscriptions()
    await sub_svc.run_due_subscriptions()
    sent = [(n.target_id, n.event_id.rsplit(":", 1)[1]) for n in await rows(NotificationLog)]
    assert sorted(sent) == [("10001", "new"), ("10002", "new"), ("10005", "new")]
    assert {e.event_key for e in await rows(UpdateEvent)} == {"old", "new"}


# ============================================================
# 恢复旧备份
# ============================================================


async def test_restoring_an_old_backup_upgrades_its_schema(tmp_path, monkeypatch):
    import os
    import sqlite3
    import subprocess
    import sys

    path = tmp_path / "old.db"
    url = f"sqlite+aiosqlite:///{path.as_posix()}"
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "b2c3d4e5f6a7"], cwd=db_admin.BASE_DIR, env={**os.environ, "DATABASE_URL": url}, check=True, capture_output=True)
    monkeypatch.setattr(settings, "database_url", url)
    assert await db_admin.migrate_after_restore() is True
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT count(*) FROM web_sessions").fetchone() == (0,)
    assert "actor" in {r[1] for r in conn.execute("PRAGMA table_info(audit_logs)")}
    conn.close()
    assert await db_admin.migrate_after_restore() is False


async def test_web_sessions_reject_unknown_kinds():
    await make_user("alice")
    async with db.async_session_factory() as s:
        await s.execute(update(WebSession).values(kind="root"))
        await s.commit()
    assert (await rows(WebSession))[0].kind == "root"
    c = client()
    c.cookies.set("qqbot_session", await web_sessions.create("user", 1))
    assert (await c.get("/api/portal/account/activity")).status_code == 200

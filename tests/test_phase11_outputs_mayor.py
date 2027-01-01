"""Phase 11：通用输出模板系统 + 市长/特殊市长/选举推送 测试。"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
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


def _election_payload(mayor_name="Paul", year=532, current_year=533, votes=None):
    votes = votes or [("Aatrox", 417787), ("Finnegan", 131935), ("Marina", 105656)]
    return {
        "success": True,
        "lastUpdated": 1798043839178,
        "mayor": {
            "key": "dungeons",
            "name": mayor_name,
            "perks": [
                {"name": "Marauder", "description": "Dungeon reward chests are §e20% §7cheaper."},
                {"name": "EZPZ", "description": "Gain §e10 §7bonus score on dungeon runs."},
            ],
            "minister": {
                "key": "pets",
                "name": "Diana",
                "perk": {"name": "Mythological Ritual", "description": "Sell the §fGriffin Pet§7."},
            },
            "election": {"year": year, "candidates": []},
        },
        "current": {
            "year": current_year,
            "candidates": [
                {
                    "key": f"c{i}",
                    "name": name,
                    "perks": [],
                    "votes": v,
                }
                for i, (name, v) in enumerate(votes)
            ],
        },
    }


# ---------------- 输出模板系统 ----------------


async def test_output_system_defaults_render_and_validate(temp_db):
    from app.services import output_system as out

    assert len(out.DEFS) >= 150
    listing = await out.list_templates()
    assert listing["total"] == len(out.DEFS)
    for it in listing["items"]:
        assert it["preview"], f"{it['key']} 默认模板应可渲染"
        assert not it["render_error"], f"{it['key']} {it['render_error']}"
    # 常用 key 存在
    for key in ["ping.ok", "mc.result", "sb.result", "skycrypt.result", "networth.result", "coop.result", "mayor.result", "mayor.push", "monitor.rule"]:
        assert key in out.DEF_MAP

    # 语法错误被拒绝
    with pytest.raises(ValueError) as ei:
        out.validate("ping.ok", "{% if x %}缺少 endif")
    assert "语法错误" in str(ei.value)
    # 未定义变量被拒绝
    with pytest.raises(ValueError) as ei2:
        out.validate("ping.ok", "{{ not_a_var }}")
    assert "未定义变量" in str(ei2.value)
    # 空模板被拒绝
    with pytest.raises(ValueError):
        out.validate("ping.ok", "   ")
    # 超长被拒绝
    with pytest.raises(ValueError):
        out.validate("ping.ok", "x" * (out.MAX_TEMPLATE_LEN + 1))


async def test_output_variables_include_nested_fields(temp_db):
    from app.services import output_system as out

    coop_vars = {v["name"]: v for v in out.DEF_MAP["coop.result"]["variables"]}
    fields = {f["name"]: f for f in coop_vars["members"].get("fields", [])}
    for key in ["m.name", "m.total", "m.share_pct"]:
        assert key in fields, f"coop.result 成员字段应包含 {key}"
    assert fields["m.name"]["path"] == "members[].name"
    assert fields["m.name"]["desc"]

    item_fields = {f["name"] for f in {v["name"]: v for v in out.DEF_MAP["networth.more"]["variables"]}["items"].get("fields", [])}
    assert {"it.name", "it.total", "it.stars"} <= item_fields

    # 运行时实际传入的额外变量也要在变量表中可见
    assert "mayor_key" in {v["name"] for v in out.DEF_MAP["mayor.result"]["variables"]}
    assert "sb_year" in {v["name"] for v in out.DEF_MAP["sm.result"]["variables"]}


async def test_output_system_override_render_reset_and_fallback(temp_db, monkeypatch):
    from app.services import output_system as out

    # 默认渲染
    assert await out.render("ping.ok") == "pong! 机器人连接正常 ✅"

    # 保存自定义模板（带变量与过滤器）
    saved = await out.save_template(
        "mayor.result",
        "【自定义】{{ mayor_name }}｜{{ perks|length }} 个 perk｜{{ candidates[0].votes_text }} 票",
        username="admin",
    )
    assert saved["is_overridden"] is True and "【自定义】Paul" in saved["preview"]
    custom = await out.render(
        "mayor.result",
        mayor_name="Paul",
        perks=[{"name": "A", "description": "a"}],
        candidates=[{"votes_text": "417,787"}],
    )
    assert custom == "【自定义】Paul｜1 个 perk｜417,787 票"

    # 当前覆盖列表与缓存刷新
    await out.invalidate_cache()
    items = {x["key"]: x for x in (await out.list_templates())["items"]}
    assert items["mayor.result"]["is_overridden"] is True
    assert items["mayor.result"]["content"] == saved["content"]

    # 恢复默认
    reset = await out.reset_template("mayor.result", username="admin")
    assert reset["is_overridden"] is False and "Hyperion" not in reset["content"]
    await out.invalidate_cache()
    assert "现任市长：Paul" in await out.render(
        "mayor.result",
        calendar_text="cal",
        mayor_name="Paul",
        elected_year=532,
        perks=[],
        minister=None,
        term_end_text="t",
        election_year=533,
        election_status_text="s",
        candidates=[],
        total_votes_text="0",
        updated_at_text="u",
        next_special=None,
    )

    # 运行期异常自动回退默认（模拟数据库中存在坏模板）
    async def broken_overrides():
        return {"ping.ok": "{{ missing_runtime_var }}"}

    monkeypatch.setattr(out, "get_overrides", broken_overrides)
    assert await out.render("ping.ok") == "pong! 机器人连接正常 ✅"


async def test_outputs_api_permissions_and_audit(temp_db):
    from app.services import output_system as out
    from app.database.models_auth import AuditLog
    from sqlalchemy import select

    async with await _make_client(temp_db, "super_admin") as c:
        r = await c.get("/api/admin/outputs")
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["total"] >= 150 and any(x["key"] == "mayor.result" for x in d["items"])
        # 预览
        r = await c.post("/api/admin/outputs/preview", json={"key": "ping.ok", "content": "✅ {{ 不存在 }}"})
        assert r.status_code == 400 and "未定义变量" in r.json()["detail"]
        r = await c.post("/api/admin/outputs/preview", json={"key": "ping.ok", "content": "OK {{ scene }}"})
        assert r.status_code == 400  # ping.ok 无 scene 变量
        r = await c.post("/api/admin/outputs/preview", json={"key": "ping.bare", "content": "PONG-{{ scene }}"})
        assert r.status_code == 200 and r.json()["preview"] == "PONG-群聊"
        # 保存
        r = await c.put("/api/admin/outputs/ping.bare", json={"content": "PONG-{{ scene }}"})
        assert r.status_code == 200, r.text
        assert r.json()["is_overridden"] is True
        await out.invalidate_cache()
        assert await out.render("ping.bare", scene="测试") == "PONG-测试"
        # 审计记录
        async with temp_db() as session:
            actions = (await session.execute(select(AuditLog.action))).scalars().all()
        assert "output_template.save" in actions
        # 恢复单个
        r = await c.delete("/api/admin/outputs/ping.bare")
        assert r.status_code == 200 and r.json()["is_overridden"] is False
        # 全部恢复
        r = await c.post("/api/admin/outputs/reset-all", json={})
        assert r.status_code == 200 and "deleted" in r.json()

    async with await _make_client(temp_db, "admin") as c:
        r = await c.put("/api/admin/outputs/ping.ok", json={"content": "hi"})
        assert r.status_code == 200
    async with await _make_client(temp_db, "readonly") as c:
        assert (await c.get("/api/admin/outputs")).status_code == 200
        assert (await c.put("/api/admin/outputs/ping.ok", json={"content": "hi2"})).status_code == 403


# ---------------- 市长 / 特殊市长 ----------------


def test_skyblock_calendar_and_special_mayors():
    from app.services import mayor as m

    now = datetime(2026, 12, 23, 16, 40, tzinfo=timezone.utc)  # 2026-12-24 00:40 UTC+8
    cal = m.skyblock_now(now)
    assert cal["year"] == 533 and cal["month_name"] == "Autumn" and cal["day"] == 20
    assert "SkyBlock 第 533 年" in cal["text"]

    # 年份 → 特殊市长
    assert m.special_mayor_for_year(96) == "Scorpius"
    assert m.special_mayor_for_year(104) == "Derpy"
    assert m.special_mayor_for_year(112) == "Jerry"
    assert m.special_mayor_for_year(528) == "Scorpius"
    assert m.special_mayor_for_year(536) == "Derpy"
    assert m.special_mayor_for_year(544) == "Jerry"
    assert m.special_mayor_for_year(533) is None
    # 历史一次性例外
    assert m.special_mayor_for_year(128) == "Dante"
    assert m.special_mayor_for_year(464) == "Aura"

    # 下几位特殊市长与 UTC+8 时间
    ups = m.upcoming_specials(now, count=3)
    assert [x["name"] for x in ups] == ["Derpy", "Jerry", m.UNKNOWN]  # Scorpius 从第 528 年之后不再参选
    assert m.special_mayor_for_year(552) == m.UNKNOWN and m.special_mayor_for_year(560) == "Derpy"
    assert ups[0]["perks"][0]["name"] == "QUAD TAXES!!!" and ups[0]["wait_text"] == "14 天 17 小时 35 分 0 秒" and not ups[2]["known"]
    assert ups[0]["year"] == 536 and ups[0]["is_next"] is True and ups[0]["is_ongoing"] is False
    assert "2027-01-07 18:15" in ups[0]["open_text"] and "2027-01-11 15:15" in ups[0]["close_text"]
    assert "2027-02-18 02:15" in ups[1]["open_text"] and "2027-02-21 23:15" in ups[1]["close_text"]

    # 正在进行的特殊市长选举（2027-01-09 期间）应标记 ongoing 并排在第一位
    during = datetime(2027, 1, 9, 12, 0, tzinfo=timezone.utc)
    ups2 = m.upcoming_specials(during, count=2)
    assert ups2[0]["name"] == "Derpy" and ups2[0]["year"] == 536 and ups2[0]["is_ongoing"] is True
    assert ups2[1]["name"] == "Jerry" and ups2[1]["is_next"] is True


async def test_mayor_render_and_special_text(temp_db, monkeypatch):
    from app.services import mayor as m

    payload = _election_payload()
    norm = m.normalize_election(payload)
    assert norm["mayor"]["name"] == "Paul"
    # 颜色代码已去除
    assert "§" not in norm["mayor"]["perks"][0]["description"]
    assert "20% cheaper" in norm["mayor"]["perks"][0]["description"]
    assert norm["mayor"]["minister"]["name"] == "Diana"
    assert norm["mayor"]["minister"]["perk_name"] == "Mythological Ritual"
    assert norm["current"]["year"] == 533
    assert norm["current"]["total_votes"] == 417787 + 131935 + 105656

    async def fake_get_election(force=False):
        return norm

    monkeypatch.setattr(m, "get_election", fake_get_election)
    from app.services import output_system as out

    fixed = datetime(2026, 12, 23, 16, 40, tzinfo=timezone.utc)
    text = await out.render("mayor.result", **await m.mayor_context(now_utc=fixed))
    assert "现任市长：Paul" in text and "Mythological Ritual" in text
    assert "- Marauder" in text or "Marauder" in text
    assert "Aatrox：63.7%（417,787 票）" in text
    assert "下一位特殊市长：Derpy" in text
    assert "2027-01-07 18:15" in text

    sm = await out.render("sm.result", **m.special_context(fixed, count=3))
    assert "Scorpius 已不再参选" in sm and "人选未公布（第 552 年）" in sm
    assert "Derpy（第 536 年）" in sm and "2027-01-07 18:15" in sm
    assert "Jerry（第 544 年）" in sm and "2027-02-18 02:15" in sm


async def test_mayor_push_baseline_change_dedupe(temp_db, monkeypatch):
    from app.services import mayor as m
    from app.services.notifications import notifier

    sent: list[dict] = []

    async def fake_send(event_id, target_type, target_id, content, *, priority="normal", force=False):
        sent.append(
            {
                "event_id": event_id,
                "target_type": target_type,
                "target_id": target_id,
                "content": content,
                "priority": priority,
            }
        )
        return True

    monkeypatch.setattr(notifier, "send", fake_send)
    await m.set_subscription("group", "123456789", True, source="command")

    state = {"payload": _election_payload()}

    async def fake_get(force=False):
        return m.normalize_election(copy.deepcopy(state["payload"]))

    monkeypatch.setattr(m, "get_election", fake_get)

    # 首次：只保存基线不推送
    r1 = await m.check_and_notify()
    assert r1.get("baseline") is True and not sent
    # 同样结果：不重复推送
    r2 = await m.check_and_notify()
    assert r2.get("changed") is False and not sent

    # 新一届当选：换市长与任期年份，上轮快照保留最终票数
    state["payload"] = _election_payload(
        mayor_name="Aatrox", year=533, current_year=534, votes=[("Cole", 612905), ("Aatrox", 576643)]
    )
    r3 = await m.check_and_notify()
    assert r3.get("changed") is True and r3.get("notified") == 1
    assert len(sent) == 1 and sent[0]["target_type"] == "group" and sent[0]["target_id"] == "123456789"
    assert "新市长：Aatrox" in sent[0]["content"] and len(sent[0]["content"]) < 200
    # 推送附带的是上一轮（Year 533）选举最终得票快照
    assert sent[0]["event_id"] == "mayor:elected:533:Aatrox"

    # 再运行不重复推送
    r4 = await m.check_and_notify()
    assert r4.get("changed") is False and len(sent) == 1

    # 停用订阅后新变化不再推送
    sub = (await m.list_subscriptions())[0]
    await m.toggle_subscription(sub["id"], False)
    state["payload"] = _election_payload(mayor_name="Cole", year=534, current_year=535)
    r5 = await m.check_and_notify()
    assert r5.get("changed") is True and r5.get("notified") == 0 and len(sent) == 1

    # 全局关闭跳过
    from app.core.config.settings import settings
    old = settings.mayor_notify_enabled
    settings.mayor_notify_enabled = False
    try:
        r6 = await m.check_and_notify()
        assert r6.get("skipped") is True
    finally:
        settings.mayor_notify_enabled = old


async def test_mayor_admin_api_and_settings(temp_db, monkeypatch):
    from app.core.config.settings import settings
    from app.services import app_settings
    from app.services import mayor as m

    async def fake_get(force=False):
        return m.normalize_election(_election_payload())

    monkeypatch.setattr(m, "get_election", fake_get)
    queued: list[dict] = []

    async def fake_enqueue(event_id, target_type, target_id, content, *, priority="normal", force=False):
        queued.append({"event_id": event_id, "target_type": target_type, "target_id": target_id, "content": content})
        return True

    from app.services.notifications import notifier

    monkeypatch.setattr(notifier, "enqueue", fake_enqueue)

    async with await _make_client(temp_db, "super_admin") as c:
        r = await c.get("/api/admin/mayor/overview")
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["ok"] is True and d["mayor"]["name"] == "Paul"
        assert d["candidates"][0]["name"] == "Aatrox" and d["candidates"][0]["votes_text"] == "417,787"
        assert d["next_special"]["name"] == "Derpy"
        assert "新市长：Paul" in d["push_preview"]
        assert d["global_enabled"] is True and d["poll_interval"] == 600
        assert any(x["key"] == "mayor_notify_enabled" for x in await app_settings.list_settings_masked())

        # 订阅增删改
        r = await c.post("/api/admin/mayor/subscriptions", json={"target_type": "group", "target_id": "987654", "note": "测试群"})
        assert r.status_code == 200, r.text
        sub = r.json()
        assert sub["source"] == "admin" and sub["is_enabled"] is True
        assert (await c.post("/api/admin/mayor/subscriptions", json={"target_type": "group", "target_id": "abc"})).status_code == 400
        r = await c.patch(f"/api/admin/mayor/subscriptions/{sub['id']}", json={"is_enabled": False})
        assert r.status_code == 200 and r.json()["is_enabled"] is False
        # 测试推送（入队）
        r = await c.post("/api/admin/mayor/notify-test", json={})
        assert r.status_code == 400  # 唯一目标已停用
        await c.patch(f"/api/admin/mayor/subscriptions/{sub['id']}", json={"is_enabled": True})
        r = await c.post("/api/admin/mayor/notify-test", json={})
        assert r.json()["queued"] == 1 and "新市长：" in r.json()["content"]
        assert queued and queued[-1]["target_type"] == "group" and queued[-1]["target_id"] == "987654"
        r = await c.delete(f"/api/admin/mayor/subscriptions/{sub['id']}")
        assert r.status_code == 200

        # 全局开关设置保存
        r = await c.put("/api/admin/settings/mayor_notify_enabled", json={"value": False})
        assert r.status_code == 200, r.text
        assert settings.mayor_notify_enabled is False
        r = await c.get("/api/admin/mayor/subscriptions")
        assert r.json()["global_enabled"] is False
        await c.put("/api/admin/settings/mayor_notify_enabled", json={"value": True})
        assert settings.mayor_notify_enabled is True

    async with await _make_client(temp_db, "readonly") as c:
        assert (await c.get("/api/admin/mayor/overview")).status_code == 200
        assert (await c.post("/api/admin/mayor/subscriptions", json={"target_type": "group", "target_id": "1"})).status_code == 403
        assert (await c.post("/api/admin/mayor/notify-test", json={})).status_code == 403


async def test_mayor_bot_command_notify_toggle(temp_db, monkeypatch):
    from app.bot.commands import mayor as cmd_mod
    from app.services import mayor as m

    from app.bot.core import Finished, Message, MessageEvent

    ev = MessageEvent("123456789", Message("/mayor notify on"), group_id="555666", role="admin")  # 群管理员可开启本群推送

    replies: list[str] = []

    async def fake_finish(text=""):
        from app.bot.core import Finished

        replies.append(str(text))
        raise Finished

    async def fake_feature(event, feat):
        return True

    async def fake_is_admin(qq):
        return True

    async def fake_feature_allowed(event, feat):
        return True

    monkeypatch.setattr(cmd_mod.mayor_cmd, "finish", fake_finish)
    monkeypatch.setattr(cmd_mod.permissions, "is_admin", fake_is_admin)
    monkeypatch.setattr(cmd_mod.permissions, "feature_allowed", fake_feature_allowed)
    from app.bot.core import Finished

    with pytest.raises(Finished):
        await cmd_mod.handle_mayor(None, ev, Message("notify on"))
    assert replies and "将通知本群" in replies[-1]
    sub = await m.get_subscription("group", "555666")
    assert sub is not None and sub["is_enabled"] is True and sub["source"] == "command"

    replies.clear()
    with pytest.raises(Finished):
        await cmd_mod.handle_mayor(None, ev, Message("notify off"))
    assert "已停止通知" in replies[-1]
    sub = await m.get_subscription("group", "555666")
    assert sub is not None and sub["is_enabled"] is False

    replies.clear()
    with pytest.raises(Finished):
        await cmd_mod.handle_mayor(None, ev, Message("notify status"))
    assert "未开启" in replies[-1]

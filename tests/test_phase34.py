"""phase34：好友申请、群邀请、入群申请，以及超级管理员的四条指令。"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest
from sqlalchemy import select

import app.database as db
from app.core.config.settings import settings
from app.database.models_business import NotificationLog
from app.services import bot_requests as br
from app.services import permissions, task_control
from app.services.notifications import notifier

BOSS = "10001"


class Failed(Exception):
    def __init__(self, **info):
        self.info = info


@pytest.fixture()
async def qq(temp_db, monkeypatch):
    """假的 NeroNet：calls 是调用过的动作，replies 是各动作的返回值或异常。"""
    s = SimpleNamespace(calls=[], replies={}, told=[])

    async def api(action, **params):
        s.calls.append((action, params))
        reply = s.replies.get(action)
        if isinstance(reply, Exception):
            raise reply
        return reply

    async def sender(target, content):
        s.told.append((target, content))

    s.done = lambda: [(a, p) for a, p in s.calls if a.startswith("set_")]
    monkeypatch.setattr(settings, "superusers", BOSS)
    monkeypatch.setattr(settings, "group_access_mode", "whitelist")
    monkeypatch.setattr(settings, "friend_daily_limit", 2)
    monkeypatch.setattr(br, "_api", api)
    monkeypatch.setattr(notifier, "_senders", {"private": sender, "group": sender})
    await permissions.invalidate_cache()
    yield s
    await permissions.invalidate_cache()


async def status(kind="friend"):
    return [i["status"] for i in sorted(await br.items(), key=lambda i: i["id"]) if i["kind"] == kind]


async def test_friends_are_accepted_until_the_daily_limit(qq):
    for n in range(3):
        await br.receive("friend", f"20000{n}", flag=f"f{n}")
    assert await status() == ["approved", "approved", "pending"]
    assert [p["flag"] for _, p in qq.done()] == ["f0", "f1"]
    assert [t for t, _ in qq.told] == [BOSS] and "/acceptfriend 3" in qq.told[0][1]
    async with db.async_session_factory() as s:  # 使用说明排队发给对方
        rows = (await s.execute(select(NotificationLog).where(NotificationLog.event_id.like("friend_welcome%")))).scalars().all()
    assert {r.target_id for r in rows} == {"200000", "200001"} and "/bind" in rows[0].content


async def test_asking_again_does_not_notify_twice(qq, monkeypatch):
    monkeypatch.setattr(settings, "friend_daily_limit", 0)
    await br.receive("friend", "200000", flag="old")
    await br.receive("friend", "200000", flag="new")
    assert await status() == ["pending"] and len(qq.told) == 1
    await br.decide(1, True, "owner")
    assert qq.done()[-1][1] == {"flag": "new", "approve": True}


async def test_banned_people_get_nothing(qq):
    await permissions.set_banned("200000", True)
    for flag in "ab":
        await br.receive("friend", "200000", flag=flag)
    await br.receive("invite", "200000", "700001", "c")
    assert await status() == ["ignored"] and await status("invite") == ["ignored"]
    assert not qq.done() and not qq.told


async def test_invite_waits_for_the_boss_then_enables_the_group(qq):
    qq.replies["get_group_info"] = {"group_name": "测试群"}
    await br.receive("invite", "200000", "700001", "g1")
    assert await status("invite") == ["pending"] and "测试群" in qq.told[0][1] and "/acceptgroup 1" in qq.told[0][1]
    assert not permissions.group_enabled(await permissions.get_group("700001"))
    await br.decide(1, True, f"QQ:{BOSS}")
    assert qq.done() == [("set_group_add_request", {"flag": "g1", "sub_type": "invite", "approve": True})]
    assert permissions.group_enabled(await permissions.get_group("700001"))
    qq.told.clear()
    await br.joined("700001", "200000")  # 同意之后进群，不用再说一次
    assert not qq.told
    with pytest.raises(ValueError, match="已经处理过"):
        await br.decide(1, False, "owner")


async def test_disabled_permission_keeps_the_request(qq):
    qq.replies["set_friend_add_request"] = Failed(retcode=1404, wording="NERONET_ACTION_DISABLED")
    await br.receive("friend", "200000", flag="a")
    item = (await br.items())[0]
    assert item["status"] == "pending" and item["error"] == br.DISABLED and not item["handled_by"]
    assert "动作权限" in qq.told[0][1]
    qq.replies.clear()
    await br.decide(item["id"], True, "owner")
    assert await status() == ["approved"]


async def test_adding_in_advance(qq, monkeypatch):
    monkeypatch.setattr(settings, "friend_daily_limit", 0)
    assert (await br.add("friend", "200000", f"QQ:{BOSS}"))["state"] == "expected"
    await br.receive("friend", "200000", flag="a")
    assert await status() == ["approved"] and "已按预先同意通过" in qq.told[0][1]
    assert (await br.add("invite", "700001", "owner"))["state"] == "expected"
    await br.receive("invite", "200009", "700001", "b")
    assert await status("invite") == ["approved"] and permissions.group_enabled(await permissions.get_group("700001"))
    # 对方已经申请过，直接同意；已经是好友或在群内，不用再等
    await br.receive("friend", "200001", flag="c")
    assert (await br.add("friend", "200001", "owner"))["state"] == "approved"
    qq.replies |= {"get_friend_list": [{"user_id": 200002}], "get_group_list": [{"group_id": 700002}]}
    assert (await br.add("friend", "200002", "owner"))["state"] == "already"
    assert (await br.add("invite", "700002", "owner"))["state"] == "already"
    assert permissions.group_enabled(await permissions.get_group("700002"))


async def test_group_pulled_in_directly_and_kicked_out(qq):
    await br.joined("700001", "200000")
    assert "未启用" in qq.told[-1][1] and "/joingroup 700001" in qq.told[-1][1]
    await br.add("invite", "700002", "owner")
    await br.joined("700002", "200000")
    assert permissions.group_enabled(await permissions.get_group("700002")) and await status("invite") == ["approved"]
    await br.left("700002", "200000")
    assert await permissions.push_blocked("700002") and "已停用该群" in qq.told[-1][1]


async def test_join_requests_and_welcome_are_off_by_default(qq):
    await permissions.set_group_enabled("700001", True)
    await br.receive("join", "200000", "700001", "a")
    assert not await br.items() and await br.welcome_text("700001", "200000") == ""
    await permissions._change_group("700001", {"join_review": True, "welcome": "欢迎"})
    await br.receive("join", "200000", "700001", "a")
    await br.decide(1, True, "owner")
    assert qq.done()[-1][1]["sub_type"] == "add"
    assert await br.welcome_text("700001", "200000") == "欢迎"
    await permissions.set_group_mute("700001", "push")
    assert await br.welcome_text("700001", "200000") == ""


async def test_missed_invites_are_picked_up_after_connecting(qq):
    qq.replies |= {"get_supported_actions": ["send_msg", "set_friend_add_request"], "get_group_system_msg": {"invited_requests": [
        {"flag": "x", "invitor_uin": 200000, "group_id": 700001, "checked": False}, {"flag": "y", "invitor_uin": 200000, "group_id": 700002, "checked": True}]}}
    await br.connected()
    await br.connected()
    assert [i["group_id"] for i in await br.items()] == ["700001"] and len(qq.told) == 1
    assert (await task_control.get_runtime("requests"))["ready"] is True
    qq.replies["get_supported_actions"] = ["send_msg"]
    await br.connected()
    assert (await task_control.get_runtime("requests"))["ready"] is False


# ---------- 指令 ----------


def _event(user: str, group: bool = False):
    from app.bot.core import Message, MessageEvent

    return MessageEvent(user, Message("x"), group_id="7" if group else None)


@pytest.fixture()
def commands():
    from app.bot.commands import friend_requests

    return friend_requests


async def test_commands(qq, commands, monkeypatch):
    monkeypatch.setattr(settings, "friend_daily_limit", 0)

    async def accept(*words, user=BOSS, group=False):
        return await commands._accept(_event(user, group), "acceptfriend", ("friend",), list(words))

    await br.receive("friend", "200000", flag="a", comment="你好")
    await br.receive("friend", "200001", flag="b")
    assert "仅超级管理员" in await accept("1", user="5") and "私聊" in await accept("1", group=True)
    assert "你好" in (listing := await accept()) and "#2" in listing
    assert "用法" in await accept("abc") and "没有找到" in await accept("99") and "用法" in await accept("1", "也许")
    assert "已同意 #1" in await accept("200000") and "已拒绝 #2" in await accept("2", "no")
    assert await status() == ["approved", "rejected"]
    reply = await commands._add(SimpleNamespace(self_id="999", platform="qq"), _event(BOSS), "addfriend", "friend", ["200005"])
    assert "机器人不能主动添加好友" in reply and "999" in reply
    assert "已拒绝" in await accept("200005", "no")


async def test_group_number_with_several_people_needs_the_id(qq, commands):
    await permissions._change_group("700001", {"join_review": True})
    for n in range(2):
        await br.receive("join", f"20000{n}", "700001", f"f{n}")
    run = lambda *w: commands._accept(_event(BOSS), "acceptgroup", ("invite", "join"), list(w))  # noqa: E731
    assert "加群申请" in await run("700001") and await status("join") == ["pending"] * 2
    await run("all")
    assert await status("join") == ["approved"] * 2


# ---------- 后台 ----------


async def test_web_waits_for_the_bot(qq):
    await br.add("friend", "200000", "owner")
    task = await task_control.enqueue("request", "1", {"id": 1, "approve": False}, requested_by="owner")

    async def bot():
        req = (await task_control.pending_requests())[0]
        await task_control.finish_request(req["id"], result=await br.run(req["payload"], req["requested_by"]))

    done, _ = await asyncio.gather(task_control.wait_request(task, 5), bot())
    assert done["status"] == "done" and await status() == ["rejected"]
    assert await task_control.wait_request(await task_control.enqueue("request", "2"), 0.5) is None


def test_migration_matches_the_models(tmp_path):
    from app.database import Base, models_registry  # noqa: F401
    from app.services import db_admin

    file = tmp_path / "m.db"
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{file.as_posix()}"}
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=db_admin.BASE_DIR, env=env, check=True, capture_output=True)
    with sqlite3.connect(file) as c:
        for name in ("bot_requests", "group_configs"):
            assert {r[1] for r in c.execute(f"PRAGMA table_info({name})")} == {x.name for x in Base.metadata.tables[name].columns}

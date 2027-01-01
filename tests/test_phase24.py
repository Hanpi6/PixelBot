"""Phase 24：聊天内容不会被当成指令，普通聊天不再比对全部指令。"""

from __future__ import annotations

import pytest

from tests.test_phase12_fixes import say  # noqa: F401


@pytest.fixture
def asked(monkeypatch):
    """记录有没有真的去查询玩家。"""
    from app.core.exceptions import APINotFoundError
    from app.services.minecraft import player

    names: list[str] = []

    async def identify(name: str, fallback: str = ""):
        names.append(name)
        raise APINotFoundError(f"玩家不存在：{name}")

    monkeypatch.setattr(player, "identify", identify)
    return names


@pytest.mark.parametrize(
    "text",
    [
        "/mc被ban了，只能用/ys", "/mc怎么进不去", "/mc？", "/mc?", "/mc.hypixel.net", "/sb了吧", "/bz崩了", "/ah上不去", "/更新了吗", "/在线人数多少",
        "/ping不通", "/皮肤好看", "/市长是谁", "/绑定不了", "/help我", "/nw多少了", "今天打不打地下城", "/哈哈", "/", "mc被ban了",
        "/coopkick", "/coophistor", "/nwex-ene", "/hypex-ene", "/mcSteve", "/skinNotch", "/bwsteve", "/flip50m", "/shop",
    ],
)  # fmt: skip
async def test_chat_is_not_a_command(say, asked, text):  # noqa: F811
    assert await say(text) == []
    assert asked == []


async def test_known_words_need_no_space(say, asked):  # noqa: F811
    from app.services.command_registry import route_text

    assert any("玩家不存在：Steve" in x for x in await say("/mc Steve"))
    assert await say("/skin Notch")
    assert asked == ["Steve", "Notch"]
    assert await say("/ping") and await say("ping")
    for text, want in {
        "/监控列表": "/monitor list", "/集市排行涨幅 p2": "/bztop gainers p2", "/exp战斗 Steve": "/exp 战斗 Steve",
        "/帮助监控": "/help 监控", "/nw文字": "/nw 文字",
    }.items():  # fmt: skip
        got = await route_text(text)
        got = await route_text(got["text"]) if got["kind"] == "rewrite" else got
        assert got.get("text", want) == want, text


async def test_impossible_name_is_not_sent_to_mojang(monkeypatch):
    from app.core.exceptions import APINotFoundError
    from app.services.minecraft import player

    async def request(*_a, **_k):
        raise AssertionError("不应该请求 Mojang")

    monkeypatch.setattr(player._mojang_api, "request", request)
    for name in ("被ban了", "a b", "x" * 30, "../x", "Han.Pi"):
        with pytest.raises(APINotFoundError, match="玩家名只能包含"):
            await player.name_to_uuid(name)


async def test_every_command_is_registered():
    """没有登记的指令会被当成普通聊天，机器人不会回复。"""
    from app.bot import core
    from app.services.command_registry import STATIC_TOKENS, UNLISTED

    core.load_commands()
    found = {word.lower() for word in core.commands}
    assert len(found) > 100
    assert found <= STATIC_TOKENS | UNLISTED


async def test_queued_push_stops_when_group_is_muted(temp_db, monkeypatch):
    """排队期间群被静音，之前排队的推送不再发出，也不再重试。"""
    from sqlalchemy import select

    import app.database as db
    from app.core.timeutil import utcnow
    from app.database.models_auth import GroupConfig
    from app.database.models_business import NotificationLog
    from app.services.notifications import notifier

    sent: list[str] = []

    async def deliver(_type, target, _content):
        sent.append(target)
        return True, ""

    monkeypatch.setattr(notifier, "_deliver", deliver)
    async with db.async_session_factory() as session:
        session.add(GroupConfig(group_id="1", push_muted=True))
        for gid in ("1", "2"):
            session.add(NotificationLog(event_id=f"t:{gid}", target_type="group", target_id=gid, content="内容", status="pending", created_at=utcnow()))
        await session.commit()
    assert (await notifier.retry_failed())["succeeded"] == 1
    assert sent == ["2"]
    assert (await notifier.retry_failed())["retried"] == 0
    async with db.async_session_factory() as session:
        rows = {r.target_id: r for r in (await session.execute(select(NotificationLog))).scalars()}
    assert (rows["1"].status, rows["2"].status) == ("failed", "sent")
    assert "静音" in rows["1"].error


async def test_cache_reads_once_and_survives_a_cancelled_reader(temp_db):
    import asyncio

    from app.core import persistent_cache as pc

    calls = 0

    async def fetch():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return b'{"a": 1}', {"a": 1}

    first = asyncio.create_task(pc.get_or_fetch("k", 60, fetch))
    second = asyncio.create_task(pc.get_or_fetch("k", 60, fetch))
    await asyncio.sleep(0.01)
    first.cancel()
    assert await second == {"a": 1} and calls == 1

    async def broken():
        raise RuntimeError("下载失败")

    for _ in range(2):  # 失败不会被记住
        with pytest.raises(RuntimeError):
            await pc.get_or_fetch("bad", 60, broken)
    assert not pc._running


async def test_cache_limit_counts_compressed_size(temp_db):
    import os

    from app.core import persistent_cache as pc

    await pc.set_raw("big", b"a" * (9 * 1024 * 1024), 60)
    await pc.set_raw("huge", os.urandom(9 * 1024 * 1024), 60)
    assert len(await pc.get_raw("big")) == 9 * 1024 * 1024
    assert await pc.get_raw("huge") is None


async def test_snapshot_keeps_numbers_only(temp_db):
    from sqlalchemy import select

    import app.database as db
    from app.database.models_business import PlayerSnapshot
    from app.services.skyblock.player import save_snapshot

    await save_snapshot("a" * 32, {"profile_id": "p", "cute_name": "Mango", "sb_level": 123, "coin_purse": 5.0, "collections": {"x": 1}})
    async with db.async_session_factory() as session:
        row = (await session.execute(select(PlayerSnapshot))).scalars().one()
    assert (row.sb_level, row.coin_purse, row.data_json) == (123, 5.0, "{}")


async def test_housekeeping_removes_old_check_logs(temp_db):
    from datetime import timedelta

    from sqlalchemy import select

    import app.database as db
    from app.core.timeutil import utcnow
    from app.database.models_ops import TaskRequest
    from app.services import housekeeping

    async with db.async_session_factory() as session:
        for days in (1, 91):
            session.add(TaskRequest(kind="run", job_id=str(days), created_at=utcnow() - timedelta(days=days)))
        await session.commit()
    out = await housekeeping.run()
    assert out["task_requests"] == 1 and {"monitor_events", "fetch_logs"} <= set(out)
    async with db.async_session_factory() as session:
        assert [r.job_id for r in (await session.execute(select(TaskRequest))).scalars()] == ["1"]

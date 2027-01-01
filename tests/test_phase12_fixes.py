"""Phase 12 回归测试：指令路由真实生效、通知补发、估价合并、AH 缓存与例行清理。"""

from __future__ import annotations

import time
from datetime import timedelta

import pytest

GROUP = 7


@pytest.fixture
def say(temp_db):
    """走一遍真实的流程发送一条群消息，返回机器人的回复。"""
    from app.bot import core

    core.load_commands()
    sent: list[str] = []

    class FakeBot(core.Bot):
        async def _deliver(self, target_type, target_id, message, event):
            sent.append(message.extract_plain_text())
            return "1"

    async def _say(text: str) -> list[str]:
        sent.clear()
        await core.handle(FakeBot(), core.MessageEvent("5", core.Message(text), group_id=str(GROUP), message_id="1", nickname="n"))
        return list(sent)

    return _say


async def _clear_command_caches() -> None:
    from app.services import command_registry, custom_commands, permissions

    await command_registry.invalidate_cache()
    await custom_commands.invalidate_cache()
    await permissions.invalidate_cache()


async def test_renamed_and_disabled_commands_take_effect(say):
    from app.services import command_registry as cr

    await _clear_command_caches()
    assert any("/mc" in x for x in await say("/mc"))
    await cr.save_command("mc", {"name": "who", "aliases": ["谁"]})
    await cr.save_command("skin", {"enabled": False})

    assert await say("/who")
    assert await say("/谁")
    assert await say("/mc") == []
    assert await say("/skin") == []
    assert await say("/skinNotch") == []  # 指令与参数连写也要拦截
    await _clear_command_caches()


async def test_alias_expands_and_chatter_is_ignored(say):
    from app.services import custom_commands as cc

    await _clear_command_caches()
    await cc.upsert_command({"trigger": "kk", "kind": "alias", "target": "/hypixel {args}"})
    assert any("/hypixel" in x for x in await say("/kk"))
    # 不带斜杠的普通聊天即使以指令名开头也不触发
    assert await say("更新 了吗") == []
    assert await say("在线 吗") == []
    await _clear_command_caches()


async def test_route_keeps_argument_whitespace(temp_db):
    from app.services import command_registry as cr

    await _clear_command_caches()
    same = await cr.route_text("/customcmd add reply hi 第一行\n第二行  结尾")
    assert same["kind"] == "pass"
    full = await cr.route_text("／customcmd add reply hi 第一行\n第二行  结尾")
    assert full["text"].endswith("第一行\n第二行  结尾")


async def test_exhausted_notifications_do_not_block_new_ones(temp_db):
    import app.database as db
    from app.database.models_business import NotificationLog
    from app.services.notifications import Notifier

    async with db.async_session_factory() as session:
        session.add_all(
            NotificationLog(
                event_id=f"dead{i}", target_type="group", target_id="1",
                content="x", status="failed", retry_count=3,
            )
            for i in range(80)
        )
        await session.commit()
    sent: list[str] = []

    async def sender(_target: str, content: str) -> bool:
        sent.append(content)
        return True

    notifier = Notifier()
    notifier.register_sender("group", sender)
    await notifier.enqueue("new", "group", "1", "hello")
    assert (await notifier.retry_failed())["succeeded"] == 1
    assert sent == ["hello"]


async def test_retry_does_not_duplicate_in_flight_send(temp_db):
    from app.services.notifications import Notifier

    notifier = Notifier()
    sent: list[str] = []

    async def sender(_target: str, content: str) -> bool:
        sent.append(content)
        if len(sent) == 1:
            await notifier.retry_failed()  # 投递途中重试任务恰好运行
        return True

    notifier.register_sender("group", sender)
    assert await notifier.send("evt", "group", "1", "once")
    assert sent == ["once"]


async def test_startup_with_two_super_admins(temp_db):
    from app.api.dependencies import ensure_initial_admin
    from app.services import accounts

    await accounts.create_account("aaa", "password1", "super_admin")
    await accounts.create_account("bbb", "password1", "super_admin")
    await ensure_initial_admin()


def test_different_runes_and_gems_are_priced_separately():
    from app.services.networth import PriceProvider, _value_items

    pricer = PriceProvider(market_prices={"RUNE_A_1": 100.0, "RUNE_B_3": 9000.0})
    items = [
        ("inventory", {"item_id": "RUNE", "runes": {"a": 1}, "count": 1}),
        ("inventory", {"item_id": "RUNE", "runes": {"b": 3}, "count": 1}),
        ("inventory", {"item_id": "RUNE", "runes": {"b": 3}, "count": 2}),
    ]
    result = _value_items(items, pricer)
    assert sorted((i["count"], i["total"]) for i in result["items"]) == [(1, 100.0), (3, 27000.0)]


async def test_qqadmin_status_and_api_render(temp_db):
    from app.bot.commands import admin_ops

    assert await admin_ops._do_status()
    assert await admin_ops._do_api()


async def test_ah_pages_are_trimmed_parsed_once_and_full_scan_not_cached(temp_db, monkeypatch):
    from app.core import persistent_cache as pc
    from app.services import auction

    now = auction.now_ms()
    calls: list[int] = []

    async def fake_fetch(_path, params=None):
        page = params["page"]
        calls.append(page)
        return b"", {
            "success": True, "page": page, "totalPages": 5, "totalAuctions": 5, "lastUpdated": now,
            "auctions": [
                {"uuid": str(page), "item_name": "Aspect", "bin": True, "item_lore": "x" * 500,
                 "starting_bid": 100 + page, "end": now + 60_000}
            ],
        }

    parses: list[int] = []
    real_parse = auction.parse_auction
    monkeypatch.setattr(auction, "parse_auction", lambda a: parses.append(1) or real_parse(a))
    monkeypatch.setattr(auction, "fetch_public", fake_fetch)
    await auction._mem_pages.clear()
    await auction._parsed_pages.clear()
    try:
        first, _ = await auction.search_item("aspect", max_pages=2)
        second, _ = await auction.search_item("aspect", max_pages=2)
        assert [r["price"] for r in first] == [r["price"] for r in second] == [100, 101]
        assert 0 < second[0]["remaining_seconds"] <= 60
        assert calls == [0, 1]
        assert len(parses) == 2
        assert "item_lore" not in (await auction.fetch_page_data(0))["auctions"][0]

        await auction.update_price_index(pages=60)
        keys = {k for k in await _cache_keys() if k.startswith("skyblock:ah:page:")}
        assert keys == {"skyblock:ah:page:0", "skyblock:ah:page:1"}
    finally:
        await auction._mem_pages.clear()
        await auction._parsed_pages.clear()


async def _cache_keys():
    from sqlalchemy import select

    import app.database as db
    from app.database.models_business import KVCache

    async with db.async_session_factory() as session:
        return list((await session.execute(select(KVCache.key))).scalars())


async def test_housekeeping_respects_retention(temp_db, monkeypatch):
    import app.database as db
    from app.core import persistent_cache as pc
    from app.core.config.settings import settings
    from app.core.timeutil import utcnow
    from app.database.models_business import BazaarPriceHistory, KVCache, TaskRunLog
    from app.services import housekeeping

    now = utcnow()
    async with db.async_session_factory() as session:
        session.add(KVCache(key="old", value=b"x", expires_at=now - timedelta(days=1), updated_at=now))
        session.add(KVCache(key="forever", value=b"x", expires_at=None, updated_at=now))
        for days in (1, 20):
            at = now - timedelta(days=days)
            session.add(TaskRunLog(job_id="j", started_at=at, finished_at=at, status="ok"))
            session.add(BazaarPriceHistory(product_id="A", sampled_at=at))
        await session.commit()

    monkeypatch.setattr(settings, "bazaar_history_keep_days", 0)
    first = await housekeeping.run()
    assert (first["cache_expired"], first["task_logs"]) == (1, 1) and "bazaar_history" not in first
    assert await _cache_keys() == ["forever"]
    monkeypatch.setattr(settings, "bazaar_history_keep_days", 10)
    assert (await housekeeping.run())["bazaar_history"] == 1


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, 4.0), ("3", 3.0), ("9999", 60.0), ("garbage", 4.0), ("Wed, 21 Oct 2015 07:28:00 GMT", 0.0)],
)
def test_retry_after_parsing(value, expected):
    from app.core.http_client import _retry_after_seconds

    assert _retry_after_seconds(value, 4.0) == expected

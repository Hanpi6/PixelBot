"""Phase 7 单元测试：Bazaar 盘口/Flip、AH 解析与筛选、监控引擎与通知中心。"""

from __future__ import annotations

from datetime import timedelta

from tests.conftest import build_item_bytes


def test_bazaar_direction_spread_and_slippage():
    from app.services.bazaar import analyze_flip, analyze_product, simulate_buy, simulate_sell

    product = {
        "product_id": "TEST_ITEM",
        "buy_summary": [  # 卖单 asks 升序（立即买入成本）
            {"pricePerUnit": 100.0, "amount": 100},
            {"pricePerUnit": 110.0, "amount": 1000},
        ],
        "sell_summary": [  # 买单 bids 降序（立即卖出收入）
            {"pricePerUnit": 95.0, "amount": 50},
            {"pricePerUnit": 90.0, "amount": 1000},
        ],
        "quick_status": {
            "buyVolume": 100,
            "sellVolume": 100,
            "buyMovingWeek": 100000,
            "sellMovingWeek": 100000,
            "buyOrders": 10,
            "sellOrders": 10,
        },
    }
    info = analyze_product(product, fee_rate=0.0125)
    assert info["buy_price"] == 100.0  # 立即买入=最低卖单
    assert info["sell_price"] == 95.0  # 立即卖出=最高买单
    assert info["spread"] == 5.0
    assert abs(info["flip_profit_per_unit"] - (100 * 0.9875 - 95)) < 1e-9
    assert abs(info["instant_profit_per_unit"] - (95 * 0.9875 - 100)) < 1e-9

    buy = simulate_buy([(100.0, 100), (110.0, 1000)], 150)
    assert buy["filled"] == 150 and abs(buy["avg_price"] - (100 * 100 + 110 * 50) / 150) < 1e-9
    sell = simulate_sell([(95.0, 50), (90.0, 1000)], 150)
    assert sell["filled"] == 150 and abs(sell["avg_price"] - (95 * 50 + 90 * 100) / 150) < 1e-9

    flip = analyze_flip(product, qty=150, fee_rate=0.0125, min_weekly_volume=10000)
    assert flip["low_liquidity"] is False
    assert flip["sim_filled"] == 150
    assert flip["sim_instant_profit"] < 0  # 吃单往返亏损
    assert flip["order_book_profit_per_unit"] > 0


def test_bazaar_low_liquidity_is_filtered_out():
    from app.services.bazaar import analyze_flip, flip_score

    illiquid = {
        "product_id": "LOW_VOL",
        "buy_summary": [{"pricePerUnit": 100000.0, "amount": 3}],
        "sell_summary": [{"pricePerUnit": 1000.0, "amount": 1}],
        "quick_status": {"buyMovingWeek": 20, "sellMovingWeek": 10, "buyOrders": 1, "sellOrders": 1},
    }
    flip = analyze_flip(illiquid, min_weekly_volume=10000)
    assert flip["low_liquidity"] is True
    assert flip["suspicious"] is True
    assert flip_score(flip) == 0.0  # 不能仅凭价差判定为高利润机会


def test_ah_match_filters_and_lowest_bin_aggregation():
    from app.services.auction import aggregate_lowest_bin, match_auction, parse_auction

    raw = {
        "uuid": "auc-1",
        "auctioneer": "seller-1",
        "item_name": "Hyperion",
        "tier": "MYTHIC",
        "category": "SWORD",
        "starting_bid": 500_000_000,
        "bin": True,
        "end": 4102444800000,
        "item_bytes": build_item_bytes(
            {
                "item_id": "HYPERION",
                "modifier": "Heroic",
                "stars": 6,
                "hpb": 10,
                "enchantments": {"ultimate_wise": 5},
            }
        ),
    }
    parsed = parse_auction(raw)
    assert parsed["item_id"] == "HYPERION"
    assert parsed["price"] == 500_000_000
    assert parsed["modifier"] == "heroic" and parsed["stars"] == 6
    assert parsed["enchantments"] == {"ultimate_wise": 5}

    assert match_auction(parsed, "hyperion") is True
    assert match_auction(parsed, "HYPERION") is True
    assert match_auction(parsed, "hyperion", stars=6) is True
    assert match_auction(parsed, "hyperion", stars=5) is False
    assert match_auction(parsed, "hyperion", reforge="heroic") is True
    assert match_auction(parsed, "hyperion", enchant="ultimate_wise:5") is True
    assert match_auction(parsed, "hyperion", enchant="ultimate_wise:6") is False
    assert match_auction(parsed, "hyperion", max_price=100) is False
    assert match_auction({**parsed, "bin": False}, "hyperion", bin_only=True) is False

    agg = aggregate_lowest_bin(
        [
            {"bin": True, "item_id": "HYPERION", "price": 100, "item_name": "Hyperion"},
            {"bin": True, "item_id": "HYPERION", "price": 80, "item_name": "Hyperion"},
            {"bin": False, "item_id": "HYPERION", "price": 10, "item_name": "Hyperion"},
            {
                "bin": True,
                "item_id": "PET",
                "price": 5_000_000,
                "item_name": "[Lv 100] Wolf",
                "pet_key": "PET:WOLF:LEGENDARY:100",
            },
        ]
    )
    assert agg["HYPERION"]["lowest_bin"] == 80 and agg["HYPERION"]["sample_count"] == 2
    assert agg["PET:WOLF:LEGENDARY:100"]["lowest_bin"] == 5_000_000


def test_evaluate_condition():
    from app.services.monitoring import evaluate_condition

    assert evaluate_condition(100, "above", 99) is True
    assert evaluate_condition(100, "above", 100) is False
    assert evaluate_condition(100, "below", 101) is True
    assert evaluate_condition(100, "range", 90, 110) is True
    assert evaluate_condition(100, "range", 100, None) is False
    assert evaluate_condition(None, "below", 100) is False


async def test_monitor_rule_lifecycle_and_cooldown(temp_db):
    from app.core.timeutil import utcnow
    from app.services import monitoring
    from app.services.notifications import notifier

    sent: list[tuple[str, str]] = []

    async def fake_sender(target_id: str, content: str) -> bool:
        sent.append((target_id, content))
        return True

    notifier.register_sender("private", fake_sender)
    try:
        rid = await monitoring.create_rule(
            "bazaar",
            "ENCHANTED_DIAMOND",
            "below",
            1000,
            extra_filters={"metric": "sell_price"},
            check_interval=60,
            cooldown=3600,
            owner_qq="111",
            targets=[("private", "111")],
        )
        rules = await monitoring.list_rules()
        assert rules[0]["id"] == rid and rules[0]["condition"] == "below"
        targets = await monitoring.list_targets(rid)
        assert targets[0]["target_type"] == "private" and targets[0]["target_id"] == "111"

        async def provider(rule):
            return 900.0, {"status": "ok", "item_name": "Enchanted Diamond"}

        now = utcnow()
        r1 = await monitoring.check_rule(rid, value_provider=provider, now=now)
        assert r1["status"] == "triggered" and r1["triggered"] is True
        assert r1["notified"] == 1 and len(sent) == 1
        assert "Enchanted Diamond" in sent[0][1] and "到价了" in sent[0][1]

        # 冷却期内不重复提醒
        r2 = await monitoring.check_rule(
            rid, value_provider=provider, now=now + timedelta(minutes=10)
        )
        assert r2["suppressed_by_cooldown"] is True
        assert r2["notified"] == 0 and len(sent) == 1

        # 冷却结束后可再次提醒
        r3 = await monitoring.check_rule(
            rid + 0, value_provider=provider, now=now + timedelta(hours=2)
        )
        # 注意 cooldown 3600s，2 小时后应再次触发
        assert r3["notified"] == 1 and len(sent) == 2

        events = await monitoring.get_events(rid, limit=10)
        assert len(events) >= 3
        assert any(e["triggered"] for e in events)

        # 暂停后自动检查跳过（手动检查仍可执行）
        await monitoring.set_paused(rid, True)
        skipped = await monitoring.check_rule(rid, value_provider=provider)
        assert skipped["status"] == "paused"
        manual = await monitoring.check_rule(rid, manual=True, value_provider=provider)
        assert manual["status"] in ("triggered", "cooldown", "ok")

        # 多目标
        assert await monitoring.add_target(rid, "group", "999") is True
        assert await monitoring.add_target(rid, "group", "999") is False
        assert len(await monitoring.list_targets(rid)) == 2
        assert await monitoring.remove_target(rid, "group", "999") is True

        assert await monitoring.delete_rule(rid) is True
        assert await monitoring.get_rule(rid) is None
    finally:
        notifier._senders.pop("private", None)


async def test_notification_dedupe_and_retry(temp_db):
    from datetime import datetime

    from sqlalchemy import select

    from app.core.timeutil import utcnow
    from app.database.models_business import NotificationLog
    from app.services.notifications import notifier

    calls = {"n": 0}

    async def sender(target_id: str, content: str) -> bool:
        calls["n"] += 1
        return True

    notifier.register_sender("private", sender)
    try:
        assert await notifier.send("evt-1", "private", "111", "hello") is True
        assert await notifier.send("evt-1", "private", "111", "hello") is True
        assert calls["n"] == 1  # 相同事件+目标去重
        hist = await notifier.history(10)
        assert len(hist) == 1 and hist[0]["status"] == "sent"
    finally:
        notifier._senders.pop("private", None)

    # 失败 → 记录 failed → 退避后重试成功
    async def failing(target_id: str, content: str) -> bool:
        raise RuntimeError("qq offline")

    notifier.register_sender("private", failing)
    try:
        assert await notifier.send("evt-2", "private", "222", "retry me") is False
    finally:
        notifier._senders.pop("private", None)

    async with temp_db() as session:
        rows = (await session.execute(select(NotificationLog))).scalars().all()
        row = next(r for r in rows if r.event_id == "evt-2")
        assert row.status == "failed" and row.retry_count == 1
        row.next_retry_at = utcnow() - timedelta(seconds=5)
        await session.commit()

    notifier.register_sender("private", sender)
    try:
        res = await notifier.retry_failed()
        assert res["retried"] == 1 and res["succeeded"] == 1
    finally:
        notifier._senders.pop("private", None)
    async with temp_db() as session:
        row = (
            await session.execute(select(NotificationLog).where(NotificationLog.event_id == "evt-2"))
        ).scalar_one()
        assert row.status == "sent" and row.sent_at is not None


async def test_ah_index_never_overwritten_by_higher_single_page_price(temp_db):
    from app.services import auction as ah
    from app.core.timeutil import utcnow

    def raw(price: float, iid: str = "HYPERION") -> dict:
        return {
            "uuid": f"auc-{price}-{iid}",
            "auctioneer": "seller",
            "item_name": "Hyperion",
            "tier": "MYTHIC",
            "bin": True,
            "starting_bid": price,
            "end": 4102444800000,
            "item_bytes": build_item_bytes({"item_id": iid}),
        }

    await ah._index_page([raw(500_000_000)])
    idx = await ah.get_price_index()
    assert idx["HYPERION"]["lowest_bin"] == 500_000_000

    # 单页增量遇到更高价：不得覆盖全局最低价
    await ah._index_page([raw(900_000_000)])
    idx = await ah.get_price_index()
    assert idx["HYPERION"]["lowest_bin"] == 500_000_000

    # 全量扫描全局最低（可升可降）
    stats = await ah._apply_scan_index(
        {
            "HYPERION": {"lowest_bin": 480_000_000.0, "item_name": "Hyperion", "sample_count": 3},
            "NEW_ITEM": {"lowest_bin": 1234.0, "item_name": "New Item", "sample_count": 1},
        },
        utcnow(),
        full_scan=True,
    )
    idx = await ah.get_price_index()
    assert stats["indexed"] == 2
    assert idx["HYPERION"]["lowest_bin"] == 480_000_000
    assert idx["NEW_ITEM"]["lowest_bin"] == 1234.0
    assert idx["HYPERION"]["sample_count"] == 3


async def test_monitor_command_limits_targets_and_count(temp_db, monkeypatch):
    """普通用户不能让提醒发到别的群或别人那里，也不能无限添加；管理员不受限制。"""
    from app.bot import core
    from app.bot.commands import monitor  # noqa: F401 - 登记指令
    from app.core.config.settings import settings
    from app.services import monitoring, permissions

    await permissions.invalidate_cache()
    monkeypatch.setattr(settings, "superusers", "10001")
    monkeypatch.setattr(settings, "web_max_monitors", 2)
    replies: list[str] = []

    class FakeBot(core.Bot):
        async def _deliver(self, target_type, target_id, message, event):
            replies.append(message.extract_plain_text())
            return ""

    async def say(text: str, qq: str = "5", group: str | None = None) -> str:
        replies.clear()
        event = core.MessageEvent(qq, core.Message(text), group_id=group, role="owner")
        assert await core.handle(FakeBot(), event)
        return "\n".join(replies)

    async def targets(rule_id: int) -> set[tuple[str, str]]:
        return {(t["target_type"], t["target_id"]) for t in await monitoring.list_targets(rule_id)}

    assert "已添加监控 #1" in await say("/monitor add bazaar ENCHANTED_DIAMOND below 1100")
    for where in (None, "777"):  # 在群里也只能指定这个群
        assert "只能通知自己" in await say("/monitor target add 1 group 888888", group=where)
        assert "只能通知自己" in await say("/监控 目标 添加 1 private 666666", group=where)
    assert await targets(1) == {("private", "5")}

    assert "已添加通知目标" in await say("/monitor target add 1 group 777", group="777")
    assert "已移除通知目标" in await say("/monitor target del 1 private 5")
    assert "已添加通知目标" in await say("/monitor target add 1 private 5", group="777")
    assert "已添加通知目标" in await say("/monitor target add 1 group 888888", qq="10001")
    assert await targets(1) == {("private", "5"), ("group", "777"), ("group", "888888")}

    assert "已添加监控 #2" in await say("/monitor add bazaar ENCHANTED_DIAMOND below 1100", group="777")
    assert "最多添加 2 个监控" in await say("/monitor add bazaar ENCHANTED_DIAMOND below 1100")
    assert len(await monitoring.list_rules(owner_qq="5")) == 2
    for _ in range(3):
        assert "已添加监控" in await say("/monitor add bazaar ENCHANTED_DIAMOND below 1100", qq="10001")

"""第二十六阶段：/ah 查玩家、/ahs 搜索、/inspect 单件物品，集市卡片补充的信息。"""

from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.bot import query
from app.core.exceptions import APIError
from app.core.timeutil import now_ms, utcnow
from app.renderer import cards, engine, sample
from app.services import output_system as out
from app.services.auction import detail
from test_phase13_sources import cofl  # noqa: F401

A, B, SELLER = "a" * 32, "b" * 32, "c" * 32


def _raw(uuid=A, *, hours=5.0, bin_=True, highest=0, claimed=False, bids=()):
    """官方接口的一条拍卖。"""
    return {
        "uuid": uuid, "auctioneer": SELLER, "start": now_ms() - 3_600_000, "end": now_ms() + int(hours * 3_600_000), "item_name": "Hyperion", "item_lore": "§7Damage: §c+310\n\n§6§lLEGENDARY SWORD",
        "tier": "LEGENDARY", "starting_bid": 100, "highest_bid_amount": highest, "claimed": claimed, "bin": bin_, "item_bytes": {"type": 0, "data": ""}, "bids": list(bids),
    }  # fmt: skip


@pytest.fixture
def market():
    from app.bot.commands import market

    return market


@pytest.fixture
def official(monkeypatch):
    rows = []

    async def get(path, params):
        assert path == "/v2/skyblock/auction"
        return {"auctions": rows}

    monkeypatch.setattr(detail.settings, "hypixel_api_key", "test")
    monkeypatch.setattr(detail.hypixel, "_get", get)
    return rows


async def test_player_auctions_are_split_by_state(market, official, temp_db):
    official += [
        _raw(A), _raw(B, hours=2, bin_=False, highest=250, bids=[{"bidder": SELLER, "amount": 250, "timestamp": 1}]),
        _raw("1" * 32, hours=9, highest=100), _raw("2" * 32, hours=-1), _raw("3" * 32, hours=-1, highest=70, claimed=True),
    ]  # fmt: skip
    ctx = await market.player_auctions_ctx(SELLER, "Steve")
    assert ctx["auctions"] == [B, A]  # 快到期的在前面
    assert [r["price"] for r in ctx["rows"]] == [250, 100] and ctx["total_price"] == 350
    assert (ctx["sold"], ctx["sold_price"], ctx["expired"]) == (1, 100, 1)  # 一口价卖出后还没到结束时间；领取过的不算
    cards.render("ah.player", ctx)
    assert "已售出未领取 1 件" in await out.render("ah.player", **ctx)


async def test_player_auctions_without_a_key(cofl, monkeypatch):
    calls, responses = cofl
    monkeypatch.setattr(detail.settings, "hypixel_api_key", "")

    def page(params):
        end = utcnow() + timedelta(hours=5 if params["page"] == "0" else -5)
        return [{"auctionId": f"{i:032}", "itemName": "Hyperion", "tag": "HYPERION", "startingBid": 5, "highestBid": 0, "bin": True, "end": end.isoformat()} for i in range(10)]

    responses[f"/player/{SELLER}/auctions"] = page
    rows, source = await detail.by_player(SELLER)
    assert (len(rows), source, len(calls)) == (10, "SkyCofl", 2)  # 第二页都结束了，不再往下读


async def test_one_item_merges_both_sources(market, cofl, official, monkeypatch):
    official.append(_raw(A))
    cofl[1][f"/auction/{A}"] = {"uuid": A, "itemName": "Hyperion", "tag": "HYPERION", "tier": "LEGENDARY", "bin": True, "startingBid": 100, "highestBidAmount": 0, "count": 1, "end": "2026-01-01T00:00:00", "itemCreatedAt": "2026-12-25T19:45:36", "enchantments": [{"type": "looting_new", "level": 5}], "flatNbt": {"uuid": "u-1"}, "bids": []}

    async def names(uuids):
        return {SELLER: "Steve"}

    monkeypatch.setattr(market.mc_player, "resolve_uuids_to_names", names)
    ctx = await market.inspect_ctx(A)
    assert (ctx["item_id"], ctx["seller"], ctx["item_uuid"], ctx["status"]) == ("HYPERION", "Steve", "u-1", "active")
    assert ctx["enchantments"] == ["Looting V"] and ctx["created_at"] == "2026-12-26 03:45:36" and "§c+310" in ctx["lore"]
    cards.render("inspect.result", ctx)

    async def broken(*_a, **_k):
        raise APIError("连不上")

    monkeypatch.setattr(detail.hypixel, "_get", broken)  # 官方连不上时仍有 SkyCofl 的资料
    ctx = await market.inspect_ctx(A)
    assert ctx["lore"] == "" and ctx["enchantments"]
    cards.render("inspect.result", ctx)


def test_inspect_uses_the_quoted_list_first():
    def event(qq, quoted=None):
        return SimpleNamespace(group_id=1, get_user_id=lambda: qq, reply_id=str(quoted or ""))

    token = query.current_event.set(event("5"))
    try:
        query._remember([A], {"message_id": 101})
        query._remember([B], {"message_id": 102})
    finally:
        query.current_event.reset(token)
    assert query.last_list(event("5")) == [B]
    assert query.last_list(event("5", 101)) == [A]
    assert query.last_list(event("6", 101)) == [A]  # 别人引用也可以
    assert query.last_list(event("6")) is None


def test_search_rows_keep_the_seller_only_when_it_is_the_same(market):
    def row(seller, price=1, uuid=A):
        return {"item_name": "God Potion", "price": price, "seller": seller, "uuid": uuid, "remaining_seconds": 60}

    got = market._merge([row("Ann"), row("Ann", uuid=B), row("Ann", 2), row("Bob", 2), row(SELLER, 3)])
    assert [(r["seller"], r["same"], r["auction"]) for r in got] == [("Ann", 2, A), ("", 2, A), ("", 1, A)]


def test_lore_keeps_colors():
    line = engine._lore_line("§7Damage: §c+310 §6§lLEGENDARY")
    assert [(t, b) for t, _, b in line] == [("Damage: ", False), ("+310 ", False), ("LEGENDARY", True)]
    assert line[1][1] == engine.mc_color("red")


def test_last_day_numbers():
    from app.services.bazaar.lookup import _last_day

    now = utcnow()
    points = [{"at": now - timedelta(hours=h), "buy": 100 + h, "sell": 90 - h} for h in range(48, -1, -2)]
    got = _last_day(points, now)
    assert (got["low_buy_day"], got["high_sell_day"]) == (100, 90) and got["buy_change_day"] < 0 < got["sell_change_day"]
    assert _last_day(points[-4:], now) == {}  # 没有 24 小时前的记录时不写


def test_bazaar_card_pairs_orders_with_the_right_side():
    ctx = {**out.sample_context("bazaar.result"), "buy_orders": 2443, "sell_orders": 622}  # 官方的 buyOrders 是待售的订单
    card = cards.build("bazaar.result", sample.context("bazaar.result", ctx))
    stats = next(s for s in card.sections if s.title == "挂单数量").blocks[0].items
    assert (stats[0][0], stats[0][3]) == ("待售", "2,443 个订单") and (stats[1][0], stats[1][3]) == ("求购", "622 个订单")
    cards.render("bazaar.result", {**ctx, **dict.fromkeys(("low_buy_day", "high_sell_day", "buy_change_day", "sell_change_day", "ask_value", "bid_value", "ask_total", "npc_price"))})


@pytest.mark.parametrize("key", ["ah.player", "inspect.result", "ah.result"])
def test_new_cards_draw_with_sample_data(key):
    cards.render(key, sample.context(key, out.sample_context(key)))

"""第二十五阶段：市长卡片的头像、特殊市长的顺序、走势图。"""

from datetime import datetime, timedelta, timezone

import pytest

from app.core.exceptions import APIError
from app.gamedata import load
from app.renderer import assets, cards, engine, sample
from app.services import output_system as out
from tests.test_phase13_sources import cofl  # noqa: F401

NOW = datetime(2026, 12, 24, 0, 0)


# ---------- 市长 ----------


def test_every_mayor_has_a_head_and_a_color():
    heads, data = load("icon_heads"), load("mayors")
    names = {*data["colors"], *data["special"]["order"], *data["special"]["perks"]}
    assert len(names) >= 13 and all(f"MAYOR_{n.upper()}" in heads for n in names)
    assert {f"MAYOR_{n.upper()}" for n in names} <= set(assets.common())  # 启动后会先下载


async def test_mayor_heads_are_drawn_flat_with_two_layers(monkeypatch):
    from app.renderer import skin

    seen = []

    async def item_head(texture, size, flat=False):
        seen.append((texture, flat))

    monkeypatch.setattr(skin, "item_head", item_head)
    await assets._find("MAYOR_PAUL")
    assert seen == [(load("icon_heads")["MAYOR_PAUL"], True)]
    assert await assets._find("MAYOR_SOMEBODY") == (None, False)  # 新市长还没有头像时写第一个字


def test_mayor_cards_ask_for_every_head():
    def heads(key, **more):
        return engine.needs(cards.build(key, sample.context(key, {**out.sample_context(key), **more})))[0]

    assert {"MAYOR_PAUL", "MAYOR_DIANA", "MAYOR_MARINA", "MAYOR_DERPY"} <= heads("mayor.result")
    assert {"MAYOR_DERPY", "MAYOR_JERRY"} <= heads("sm.result")
    # 没有选举时显示上一次的结果
    assert "MAYOR_MARINA" in heads("mayor.result", candidates=[], election_open=False)


async def test_last_election_is_kept_when_none_is_open(monkeypatch):
    from app.services import mayor as m

    def one(name, votes):
        return {"key": name.lower(), "name": name, "votes": votes, "perks": [{"name": "A", "description": "§aB", "minister": True}]}

    raw = {"success": True, "mayor": {**one("Aatrox", 0), "election": {"year": 533, "candidates": [one("Cole", 25), one("Aatrox", 75)]}}}
    norm = m.normalize_election(raw)

    async def get_election(force=False):
        return norm

    monkeypatch.setattr(m, "get_election", get_election)
    ctx = await m.mayor_context(now_utc=datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc))
    assert [(r["name"], r["pct_text"]) for r in ctx["last_candidates"]] == [("Aatrox", "75.0%"), ("Cole", "25.0%")]
    assert not ctx["candidates"] and not ctx["election_open"]
    assert ctx["term_left_text"] == "4 天 11 小时 15 分 0 秒" and ctx["election_wait_text"] == "14 小时 15 分 0 秒"
    cards.render("mayor.result", ctx)


# ---------- 走势 ----------


def _hourly(count, volume):
    return [{"min": 100.0 + i, "avg": 200.0, "volume": volume, "time": (NOW - timedelta(hours=count - 1 - i)).isoformat()} for i in range(count)]


@pytest.mark.parametrize(("volume", "step"), [(12, 1), (4, 3), (1, 6)])
async def test_busy_items_get_a_finer_chart(cofl, monkeypatch, volume, step):  # noqa: F811
    from app.services import auction, coflnet

    monkeypatch.setattr(auction, "utcnow", lambda: NOW)
    await coflnet._history_cache.clear()
    _, responses = cofl
    responses["/item/price/HYPERION/history/week"] = _hourly(168, volume)
    responses["/auctions/tag/HYPERION/active/bin"] = [{"uuid": "a", "bin": True, "startingBid": 123, "tag": "HYPERION"}]
    t = await auction.price_trend("Hyperion", 168)
    assert len(t["points"]) == 168 // step and t["lowest_bin"] == 123
    assert sum(n for _, n in t["volumes"]) == t["samples"] == 168 * volume
    assert len(t["days"]) == 7 and t["days"][-1]["avg"] == 200


async def test_trend_works_without_the_lowest_price(cofl, monkeypatch):  # noqa: F811
    from app.services import auction, coflnet

    async def broken(*_a, **_k):
        raise APIError("连不上")

    monkeypatch.setattr(auction, "utcnow", lambda: NOW)
    monkeypatch.setattr(coflnet, "active_bins", broken)
    await coflnet._history_cache.clear()
    cofl[1]["/item/price/HYPERION/history/week"] = _hourly(100, 5)
    t = await auction.price_trend("Hyperion", 168)
    assert t["available"] and t["lowest_bin"] is None


def test_prices_and_margins_are_exact():
    assert [cards._price(v) for v in (None, 4.25, 1356.4, 99_999, 512_000_000)] == ["—", "4.2", "1,356", "99,999", "512.00M"]
    assert cards._margin(110, 100, 0) == pytest.approx(10) and cards._margin(100, 100, 1.25) < 0
    assert [cards._change(a, 100) for a in (102, 98, 100.01, None)] == [("+2.0%", engine.XP), ("-2.0%", engine.RED), ("0.0%", engine.MUTED), "—"]


def test_volume_is_unknown_with_a_single_record():
    from app.services.bazaar.lookup import traded

    assert traded([{"at": NOW, "buy_week": 700}], "buy_week", NOW - timedelta(hours=1)) is None


@pytest.mark.parametrize("values", [[5.0] * 40, [-3.0 + i / 10 for i in range(40)], [0.0] * 40])
def test_chart_handles_flat_and_negative_values(values):
    times = [1_798_000_000_000 + i * 3_600_000 for i in range(40)]
    chart = engine.Chart(times, [("利润率", values, engine.XP)], lambda v, d=0: f"{v:.{d}f}%", bars=("成交", times, [0] * 39 + [3], engine.AQUA))
    engine.render(engine.Card("测试", sections=[engine.Section("走势", [chart])]))
    assert chart._ticks()[0] <= min(values) and chart._ticks()[-1] >= max(values)

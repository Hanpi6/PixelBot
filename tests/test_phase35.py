"""phase35：/missing 缺少的护符、升级费用和成交价。"""

from __future__ import annotations

import time

import pytest

from app.core.exceptions import APIError
from app.gamedata import load
from app.renderer import cards
from app.services import coflnet, market_prices
from app.services.output_system import samples
from app.services.skyblock import accessories as acc

BOOK = load("accessories")["items"]
R3K = 10_000_000


def _prices(**known):
    table = {acc.R3K: R3K, **known}
    return lambda i: (table[i], True) if i in table else None


def _rows(bag, price, member=None, stash=(), only="all"):
    kw = {"only": only}
    """所有页的行：{编号: 行}"""
    first = acc.report(member or {}, bag, list(stash), price, {}, 1, **kw)
    pages = [first] + [acc.report(member or {}, bag, list(stash), price, {}, n, **kw) for n in range(2, first["pages"] + 1)]
    return first, {r["id"]: r for p in pages for g in p["groups"] for r in g["rows"]}


def _have(i, up=False):
    tier = BOOK[i]["tier"]
    return {"item_id": i, "rarity": acc.raised(tier).lower() if up else tier.lower(), **({"rarity_upgrades": 1} if up else {})}


def test_data_is_complete():
    data = load("accessories")
    assert len(BOOK) > 400 and not set(BOOK) & set(data["ignored"])
    assert {x["tier"] for x in BOOK.values()} <= set(acc.POWER)
    assert all(x["family"] in BOOK for x in BOOK.values())
    assert set(data["how"]) <= set(BOOK)
    # NEU 漏掉的升级关系由配方补上
    assert BOOK["FISH_AFFINITY_HEIRLOOM"]["family"] == BOOK["FISH_AFFINITY_TALISMAN"]["family"]
    assert BOOK["WOLF_ARTIFACT"]["family"] == BOOK["WOLF_TALISMAN"]["family"]
    # 不能购买也不能合成的，都写了取得方式
    for i, x in BOOK.items():
        if x.get("bound") and not x.get("craft"):
            assert data["how"].get(i) or data["how"].get(x["family"]), i


def test_upgrade_deducts_the_owned_one_and_differs_from_buying():
    need = BOOK["CANDY_ARTIFACT"]["family"], BOOK["BAIT_RING"]["craft"]
    assert need[1] == {"ENCHANTED_RAW_FISH": 128, "BAIT_TALISMAN": 1}
    price = _prices(ENCHANTED_RAW_FISH=1000, BAIT_TALISMAN=300_000, BAIT_RING=500_000)
    _, rows = _rows([_have("BAIT_TALISMAN")], price)
    row = rows["BAIT_RING"]
    assert (row["how"], row["cost"], row["gain"], row["r3k"]) == ("craft", 128_000, 3, 0)
    assert row["other"]["cost"] == 500_000 and "直接购买需 500.00K" in row["text"]


def test_buying_again_includes_r3k_when_the_old_one_was_recombobulated():
    price = _prices(CANDY_ARTIFACT=1_400_000, CANDY_RING=300_000, ENCHANTED_RAW_FISH=1000, BAIT_RING=500_000)
    _, rows = _rows([_have("CANDY_RING", up=True), _have("BAIT_TALISMAN", up=True)], price)
    bought, crafted = rows["CANDY_ARTIFACT"], rows["BAIT_RING"]
    assert (bought["cost"], bought["r3k"], bought["gain"], bought["rarity"]) == (1_400_000 + R3K, R3K, 4, "legendary")
    assert "含 R3K 10.00M" in bought["text"]
    assert crafted["r3k"] == 0 and crafted["other"]["cost"] == 500_000 + R3K  # 合成会保留 R3K


def test_several_of_the_lower_one_only_deducts_one():
    _, rows = _rows([_have("MASTER_SKULL_TIER_1")], _prices(MASTER_SKULL_TIER_1=100, MASTER_SKULL_TIER_3=10_000, MASTER_SKULL_TIER_4=10_000_000))
    assert rows["MASTER_SKULL_TIER_3"]["cost"] == 1500  # 16 个 1 级，已有 1 个
    assert "MASTER_SKULL_TIER_2" not in rows  # 和 1 级的魔法力量相同，不算提升


def test_cheaper_higher_tier_skips_the_middle():
    _, rows = _rows([], _prices(CANDY_TALISMAN=500, CANDY_RING=300, CANDY_ARTIFACT=9000))
    assert "CANDY_TALISMAN" not in rows and rows["CANDY_RING"]["gain"] == 8 and rows["CANDY_ARTIFACT"]["gain"] == 4


def test_soulbound_is_never_priced_and_conditions_are_shown():
    everything = lambda i: (1000.0, True)  # noqa: E731
    _, rows = _rows([], everything)
    assert rows["JACOBUS_REGISTER"]["cost"] is None and rows["JACOBUS_REGISTER"]["level"] == "hard"
    machine = rows["POCKET_ESPRESSO_MACHINE"]
    assert machine["level"] == "mid" and "需 Enderman Slayer 4 级" in machine["text"]
    _, rows = _rows([], everything, {"slayer": {"slayer_bosses": {"enderman": {"xp": 2_000_000}}}})
    assert rows["POCKET_ESPRESSO_MACHINE"]["level"] == "easy"


def test_order_pages_and_every_family_is_covered():
    price = lambda i: (float(len(i) * 1000), len(i) % 5 > 0)  # noqa: E731
    data, seen = acc.report({}, [], [], price, {}, 1, "all"), []
    for n in range(1, data["pages"] + 1):
        page = acc.report({}, [], [], price, {}, n, "all")
        got = [r for g in page["groups"] for r in g["rows"]]
        assert 0 < len(got) <= 20
        seen += got
    assert len(seen) == data["count"] == len({r["id"] for r in seen})
    assert {BOOK[r["id"]]["family"] for r in seen} == {x["family"] for x in BOOK.values()}
    order = ["hard", "mid", "easy"]
    keys = [(order.index(r["level"]), r["cost"] or 0) for r in seen]
    assert keys == sorted(keys)  # 由难到易，每组由便宜到贵
    assert acc.report({}, [], [], price, {}, 999, "all")["page"] == data["pages"]


def test_r3k_list_and_filter():
    bag = [_have("CANDY_RING"), _have("BAIT_TALISMAN", up=True), _have("BOOK_OF_PROGRESSION"), _have("HEGEMONY_ARTIFACT")]
    data, rows = _rows(bag, _prices(), only="r3k")
    assert {i: r["gain"] for i, r in rows.items()} == {"HEGEMONY_ARTIFACT": 12, "CANDY_RING": 4}  # 用过的、不能用的不列
    assert data["r3k"] == {"price": R3K, "count": 2, "cost": 2 * R3K, "gain": 16}


def test_owned_elsewhere_costs_nothing():
    _, rows = _rows([], _prices(CANDY_ARTIFACT=5000), stash=[_have("CANDY_RING")])
    assert (rows["CANDY_RING"]["cost"], rows["CANDY_RING"]["level"]) == (0, "easy")
    assert rows["CANDY_ARTIFACT"]["gain"] == 4
    _, rows = _rows([], _prices(RIFT_PRISM=5), {"rift": {"access": {"consumed_prism": True}}})
    assert rows["RIFT_PRISM"]["gain"] == 8  # 0.27.3 起不能再食用，都要放在护符袋里


def test_new_accessories_are_listed_without_updating_the_data():
    names = {"BRAND_NEW_RING": {"name": "Brand New Ring", "tier": None, "category": "ACCESSORY"}, "LUCK_TALISMAN": {"name": "x", "tier": "RARE", "category": "ACCESSORY"}}
    data = acc.report({}, [], [], _prices(BRAND_NEW_RING=5, LUCK_TALISMAN=5), names, 1, "easy")
    ids = [r["id"] for g in data["groups"] for r in g["rows"]]
    assert "BRAND_NEW_RING" in ids and "LUCK_TALISMAN" not in ids


def test_card_shows_every_row():
    base = {"player": "Steve", "profile_name": "Mango", "cmd": "missing", "sold": True, "ready": True}
    card = cards.build("missing.result", {**base, **samples.MISSING, "readable": True})
    assert sum(len(b.items) for s in card.sections for b in s.blocks if hasattr(b, "numbered")) == acc.ROUTE_SIZE
    assert f"SkyBlock {load('sbxp')['version']}" in card.footer
    card = cards.build("missing.result", {**base, **samples.MISSING_ALL, "readable": True})
    assert sum(len(b.items) for s in card.sections for b in s.blocks if hasattr(b, "items")) >= 20
    for broken in ({"readable": False}, {**samples.MISSING, "readable": True, "ready": False}):
        assert "+" not in str(cards.build("missing.result", {**base, **broken}).sections)  # 读不到时不列数字


# ---------- 推荐路线 ----------


def _route(bag, price, member=None, stash=(), size=99):
    first = acc.report(member or {}, bag, list(stash), price, {}, 1, size=size)
    return first, [s for n in range(1, first["pages"] + 1) for s in acc.report(member or {}, bag, list(stash), price, {}, n, size=size)["steps"]]


def _paid(steps):
    return [(s["id"], s["how"], s["cost"], s["gain"]) for s in steps if s["cost"]]


def test_route_takes_the_cheapest_power_first():
    price = _prices(CANDY_TALISMAN=3_000, CANDY_RING=50_000, CANDY_ARTIFACT=40_000_000, LUCK_TALISMAN=1)
    data, steps = _route([], price)
    assert [s for s in _paid(steps) if s[0].startswith("CANDY")][:3] == [("CANDY_TALISMAN", "buy", 3_000, 5), ("CANDY_RING", "buy", 50_000, 3), ("CANDY_RING", "r3k", R3K, 4)]
    assert [s["index"] for s in steps] == list(range(1, len(steps) + 1))
    assert steps[-1]["sum"] == data["gain"] == sum(s["gain"] for s in steps) and data["cost"] == sum(s["cost"] or 0 for s in steps)
    earned = [s["index"] for s in steps if s["cost"] is None]
    assert earned == list(range(1, len(earned) + 1))  # 有空格时，自行完成的都在最前面


def test_route_adds_slots_when_the_bag_is_full():
    bag, price = [_have("CANDY_TALISMAN", up=True)], _prices(BAIT_TALISMAN=300_000)
    free = {s["id"]: s for s in reversed(_route(bag, price)[1])}
    full_data, full = _route(bag, price, size=1)
    assert free["BAIT_TALISMAN"]["cost"] == 300_000 and not free["BAIT_TALISMAN"]["slots"]
    paid = [s for s in full if s["slots"]]
    costs = load("accessories")["slots"]["costs"]
    assert paid[0]["cost"] >= costs[0] and paid[0]["index"] == 1 and not full[1]["slots"]  # 一次扩容 2 格，下一个不用再买
    assert full_data["slots"] == {"used": 1, "size": 1, "bought": 0, "max": 99}
    # 已经买满时，只剩不占新格子的
    _, steps = _route(bag, price, {"accessory_bag_storage": {"bag_upgrades_purchased": 99}}, size=1)
    assert {BOOK[s["id"]]["family"] for s in steps} <= {"CANDY_TALISMAN", BOOK["CANDY_TALISMAN"]["family"]}


def test_route_leaves_out_what_cannot_be_used_yet():
    price = _prices(POCKET_ESPRESSO_MACHINE=1000)
    data, steps = _route([], price)
    assert "POCKET_ESPRESSO_MACHINE" not in {s["id"] for s in steps} and data["locked"] >= 1 and data["unpriced"] > 1
    _, steps = _route([], price, {"slayer": {"slayer_bosses": {"enderman": {"xp": 2_000_000}}}})
    assert "POCKET_ESPRESSO_MACHINE" in {s["id"] for s in steps}


def test_route_moves_owned_ones_first_and_jumps_to_the_best_earned_tier():
    _, steps = _route([_have("ORGAN_DONOR_TALISMAN")], _prices(), stash=[_have("CANDY_RING")])
    assert (steps[0]["id"], steps[0]["how"], steps[0]["cost"]) == ("CANDY_RING", "move", 0)
    donor = [s for s in steps if s["id"].startswith("ORGAN_DONOR") and s["how"] == "earn"]
    assert [s["id"] for s in donor] == ["ORGAN_DONOR_ARTIFACT"] and "7 级" in donor[0]["text"]


def test_book_of_progression_follows_the_level():
    book = {"item_id": "BOOK_OF_PROGRESSION", "rarity": "legendary"}
    _, steps = _route([book], _prices(), {"leveling": {"experience": 41_900}})
    [step] = [s for s in steps if s["id"] == "BOOK_OF_PROGRESSION"]
    assert step["gain"] == 6 and "500 级（目前 419 级）" in step["text"] and step["rarity"] == "mythic"
    _, steps = _route([{**book, "rarity": "mythic"}], _prices(), {"leveling": {"experience": 56_400}})
    assert "BOOK_OF_PROGRESSION" not in {s["id"] for s in steps}


def test_special_gives_nothing_and_abicase_counts_contacts():
    assert acc.power("RIFT_PRISM", "SPECIAL") == 0
    phone = {"nether_island_player_data": {"abiphone": {"active_contacts": ["a"] * 21}}}
    assert _route([_have("ABICASE")], _prices(), phone)[0]["power"] == 8 + 10


# ---------- 成交价 ----------


@pytest.fixture
def store(monkeypatch):
    kept = {}

    async def get(key):
        return kept.get(key)

    async def put(key, value, ttl=None):
        kept[key] = value

    monkeypatch.setattr(market_prices.pc, "get_json", get)
    monkeypatch.setattr(market_prices.pc, "set_json", put)
    monkeypatch.setattr(market_prices, "_SOLD_PAUSE", 0)
    return kept


async def test_sold_prices_resume_after_a_failure(store, monkeypatch):
    asked = []

    async def median(tag):
        asked.append(tag)
        if tag == "C" and len(asked) == 3:
            raise APIError("连不上")
        return None if tag == "B" else (100.0, 3.0)

    monkeypatch.setattr(coflnet, "sold_median", median)
    assert await market_prices.refresh_sold_prices(["A", "B", "C", "D"]) == {"updated": 2, "left": 2}
    assert await market_prices.get_sold_prices() == {"A": 100.0, "B": None}
    assert await market_prices.refresh_sold_prices(["A", "B", "C", "D"]) == {"updated": 2, "left": 0}
    assert asked == ["A", "B", "C", "C", "D"]  # 查过的 12 小时内不再查
    store[market_prices._SOLD_KEY]["A"][1] = time.time() - 5 * 86400
    assert "A" not in await market_prices.get_sold_prices()  # 太旧的不用


async def test_median_ignores_items_without_sales(monkeypatch):
    async def fake(path, params=None):
        assert params == {"Recombobulated": "false"}
        return {"median": 5.0, "volume": 2.0} if path.endswith("/A") else {"median": 0, "volume": 0}

    monkeypatch.setattr(coflnet, "_get", fake)
    assert await coflnet.sold_median("A") == (5.0, 2.0) and await coflnet.sold_median("B") is None


def test_wanted_tags_skip_bazaar_and_soulbound():
    tags = acc.wanted({"PUFF_CRUX": {}})
    assert "CANDY_RING" in tags and "JACOBUS_REGISTER" not in tags and "PUFF_CRUX" not in tags and "METAL_HEART" in tags and "LAVA_BUCKET" not in tags

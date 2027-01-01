"""Phase 6 单元测试：Networth 估价、容器解析、Coop 去重与历史记录。"""

from __future__ import annotations

from tests.conftest import build_container_b64

UUID_A = "8f3a1c526d0e4b7a9c412e5f7a90b6d8"
UUID_B = "ac5b1c46f82040d599af34e402272175"
UUID_C = "00000000000000000000000000000001"


def _provider():
    from app.services.networth import PriceProvider

    def bz(price: float) -> dict:
        return {"sell_summary": [{"pricePerUnit": price, "amount": 100}], "quick_status": {}}

    products = {
        "HOT_POTATO_BOOK": bz(10_000),
        "FUMING_POTATO_BOOK": bz(50_000),
        "ENCHANTMENT_ULTIMATE_WISE_5": bz(1_000_000),
        "ENCHANTMENT_SHARPNESS_7": bz(2_000_000),
        "FIRST_MASTER_STAR": bz(5_000_000),
        "ENCHANTED_DIAMOND": bz(1000),
    }
    ah_index = {
        "HYPERION": {"lowest_bin": 500_000_000, "item_name": "Hyperion"},
        "PET:WOLF:LEGENDARY:100": {"lowest_bin": 50_000_000, "item_name": "Wolf"},
        "SHARED_ITEM": {"lowest_bin": 2000, "item_name": "Shared Item"},
    }
    items = {
        "HYPERION": {"name": "Hyperion", "can_auction": True, "can_trade": True, "soulbound": False, "upgrade_costs": [[{"essence_type": "WITHER", "amount": 1}]] * 5},
        "SOUL_ITEM": {"name": "Soul Item", "npc_sell_price": 1000, "can_auction": False, "can_trade": False},
        "UNKNOWN_ITEM": {"name": "Mystery", "can_auction": True, "can_trade": True},
        "ENCHANTED_DIAMOND": {"name": "Enchanted Diamond", "npc_sell_price": 1280, "can_auction": True},
        "SHARED_ITEM": {"name": "Shared Item", "can_auction": True},
    }
    return PriceProvider(products, ah_index, items)


def _profile():
    shared_a = build_container_b64([{"item_id": "SHARED_ITEM", "uuid": "shared-1"}])
    shared_b = build_container_b64([{"item_id": "SHARED_ITEM", "uuid": "shared-1"}])
    member_a = {
        "currencies": {"coin_purse": 1000},
        "inventory": {
            "inv_contents": {
                "data": build_container_b64(
                    [
                        {
                            "item_id": "HYPERION",
                            "modifier": "heroic",
                            "stars": 6,
                            "hpb": 12,
                            "enchantments": {"ultimate_wise": 5},
                        },
                        {"item_id": "SOUL_ITEM"},
                        {"item_id": "UNKNOWN_ITEM", "count": 2},
                    ]
                )
            }
        },
        "pets_data": {
            "pets": [{"type": "WOLF", "tier": "LEGENDARY", "exp": 10**12, "active": True}]
        },
        "shared_inventory": {"carnival_mask_inventory_contents": {"data": shared_a}},
    }
    member_b = {
        "currencies": {"coin_purse": 500},
        "inventory": {
            "inv_contents": {
                "data": build_container_b64(
                    [
                        {"item_id": "ENCHANTED_DIAMOND", "count": 64},
                        {"item_id": "ENCHANTED_BOOK", "enchantments": {"sharpness": 7}},
                    ]
                )
            }
        },
        "shared_inventory": {"carnival_mask_inventory_contents": {"data": shared_b}},
    }
    return {
        "profile_id": "profile-1",
        "cute_name": "Pomegranate",
        "selected": True,
        "banking": {"balance": 10_000},
        "members": {UUID_A: member_a, UUID_B: member_b, UUID_C: {}},
    }


def test_personal_networth_pricing_and_adjustments():
    from app.services.networth import compute_personal

    profile = _profile()
    pricer = _provider()
    res = compute_personal(profile, UUID_A, pricer)

    # Hyperion 500M + HPB 10*10k + FPB 2*50k*0.6 + 附魔 1M*0.85 + 第1大师星 5M = 506.01M
    # 再加上共享物品 2000（/nw 算进个人，/coop 全队只算一次）
    assert res["tradable_total"] == pytest_approx(556_012_000)
    assert res["soulbound_total"] == 1000
    assert res["coin_purse"] == 1000
    assert res["total"] == pytest_approx(556_014_000)

    hyperion = next(i for i in res["items"] if i["item_id"] == "HYPERION")
    assert hyperion["source"] == "ah_lowest_bin"
    assert hyperion["unit_price"] == pytest_approx(506_010_000)
    assert sum(a["value"] for a in hyperion["adjustments"]) == pytest_approx(6_010_000)

    soul = next(i for i in res["items"] if i["item_id"] == "SOUL_ITEM")
    assert soul["soulbound"] is True and soul["source"] == "npc"

    pet = next(i for i in res["items"] if i["item_id"] == "PET")
    assert pet["source"] == "ah_pet" and pet["unit_price"] == 50_000_000

    # 未知物品不伪装成 0，而是进入 unpriced 并给出原因
    unpriced = {u["item_id"]: u for u in res["unpriced"]}
    assert "UNKNOWN_ITEM" in unpriced
    assert unpriced["UNKNOWN_ITEM"]["count"] == 2
    assert unpriced["UNKNOWN_ITEM"]["reason"]
    assert res["by_source"]["ah_pet"] == pytest_approx(50_000_000)
    assert res["by_source"]["ah_lowest_bin"] == pytest_approx(506_012_000)


def test_personal_networth_book_and_bazaar():
    from app.services.networth import compute_personal

    profile = _profile()
    res = compute_personal(profile, UUID_B, _provider())
    # 64*1000 + 附魔书 2M + 共享物品 2000 + 现金 500
    assert res["tradable_total"] == pytest_approx(2_066_000)
    assert res["total"] == pytest_approx(2_066_500)
    book = next(i for i in res["items"] if i["item_id"] == "ENCHANTED_BOOK")
    assert book["source"] == "enchant_book" and book["unit_price"] == 2_000_000


def test_coop_networth_deduplicates_shared_and_bank():
    from app.services.networth import compute_coop, compute_personal

    profile = _profile()
    pricer = _provider()
    a = compute_personal(profile, UUID_A, pricer)
    b = compute_personal(profile, UUID_B, pricer)
    coop = compute_coop(profile, pricer)

    # 共享资产在两位成员的 shared_inventory 中重复出现，只计一次
    assert coop["shared_total"] == 2000
    assert len(coop["shared"]["items"]) == 1
    assert coop["bank"] == 10_000
    assert coop["members_total"] == pytest_approx(a["total"] + b["total"] - 2 * 2000)
    assert coop["coop_total"] == pytest_approx(a["total"] + b["total"] - 2000 + 10_000)
    # 缺失成员明确列出，不假设能访问
    assert UUID_C in coop["missing_members"]
    assert coop["available_members"] == 2 and coop["member_count"] == 3
    shares = sum(m["share_pct"] for m in coop["members"])
    assert 99.9 <= shares <= 100.1
    # 成员个人 total 内部已含各自 purse，不重复计
    assert coop["members"][0]["uuid_short"] in (UUID_A[:8], UUID_B[:8])


def test_coop_networth_member_real_names():
    from app.services.networth import compute_coop

    coop = compute_coop(
        _profile(),
        _provider(),
        member_names={UUID_A: "Alpha", UUID_B: "Beta"},
    )
    by_uuid = {m["uuid"]: m for m in coop["members"]}
    assert by_uuid[UUID_A]["name"] == "Alpha"
    assert by_uuid[UUID_A]["player_name"] == "Alpha"
    assert by_uuid[UUID_A]["display_name"] == "Alpha"
    assert by_uuid[UUID_B]["name"] == "Beta"
    # 未解析到名称的成员回退到 UUID 前缀，不会误用查询者名字
    assert by_uuid[UUID_C]["name"] == ""
    assert by_uuid[UUID_C]["display_name"].startswith(UUID_C[:8])


async def test_coop_format_shows_member_names(temp_db):
    from app.services import output_system as out
    from app.services.networth import compute_coop
    from app.services.skyblock import format as fmt

    coop = compute_coop(
        _profile(),
        _provider(),
        member_names={UUID_A: "Alpha", UUID_B: "Beta"},
    )
    text = await out.render("coop.result", **fmt.coop_ctx(coop, "QueryPlayer"))
    assert "1. Alpha" in text or "1. Beta" in text
    assert "Alpha" in text and "Beta" in text
    assert "QueryPlayer" in text
    # 每个成员行使用各自名字，而非全部显示为查询者
    member_lines = [ln for ln in text.splitlines() if ln.strip().startswith(("1.", "2.", "3."))]
    assert len(member_lines) >= 2
    assert not all("QueryPlayer" in ln for ln in member_lines)


def test_unknown_items_do_not_silently_vanish():
    from app.services.networth import PriceProvider, compute_personal

    pricer = PriceProvider({}, {}, {})
    profile = {
        "profile_id": "p",
        "cute_name": "Empty",
        "members": {
            UUID_A: {
                "currencies": {"coin_purse": 100},
                "inventory": {
                    "inv_contents": {"data": build_container_b64([{"item_id": "VERY_RARE_THING"}])}
                },
            }
        },
    }
    res = compute_personal(profile, UUID_A, pricer)
    assert res["total"] == 100
    assert res["unpriced"][0]["item_id"] == "VERY_RARE_THING"
    assert res["tradable_total"] == 0


async def test_networth_history_saved_and_throttled(temp_db):
    from sqlalchemy import select

    from app.database.models_business import CoopNetworthHistory, NetworthHistory
    from app.services import networth as nw
    from app.services.networth import compute_coop, compute_personal

    async def saved(model):
        async with nw.db.async_session_factory() as session:
            return (await session.execute(select(model))).scalars().all()

    profile = _profile()
    pricer = _provider()
    personal = compute_personal(profile, UUID_A, pricer)
    await nw._save_personal_history(personal)
    await nw._save_personal_history(personal)  # 最小间隔内不重复写入
    hist = await saved(NetworthHistory)
    assert len(hist) == 1 and hist[0].total == pytest_approx(556_014_000)

    coop = compute_coop(profile, pricer)
    await nw._save_coop_history(coop)
    await nw._save_coop_history(coop)
    chist = await saved(CoopNetworthHistory)
    assert len(chist) == 1 and chist[0].coop_total == pytest_approx(coop["coop_total"])
    assert chist[0].member_count == 3


class pytest_approx:
    """避免依赖 pytest 浮点 approx 的快捷包装。"""

    def __init__(self, expected: float, rel: float = 1e-6):
        self.expected = expected
        self.rel = rel

    def __eq__(self, other: object) -> bool:
        try:
            return abs(float(other) - self.expected) <= abs(self.expected) * self.rel + 1e-6
        except (TypeError, ValueError):
            return False

    def __repr__(self) -> str:
        return f"approx({self.expected})"


def test_npc_only_for_untradeable_and_recent_sold_fallback():
    from app.services.networth import PriceProvider

    pricer = PriceProvider(
        {},
        {},
        {
            "AUCTION_GEAR": {
                "name": "Auction Gear",
                "npc_sell_price": 5000,
                "can_auction": None,
                "can_trade": None,
            },
            "SOULBOUND_GEAR": {"name": "Soulbound Gear", "npc_sell_price": 8000, "soulbound": True},
            "RECENT_ITEM": {"name": "Recent Item", "can_auction": True},
        },
        recent_prices={"RECENT_ITEM": {"price": 123456.0, "sold_at": None}},
    )
    # 可拍卖但缺 AH 数据：不使用 NPC 兜底（避免 5k 基础 + 修正误导），明确未估价
    gear = pricer.price_item({"item_id": "AUCTION_GEAR", "upgrade_level": 10}, 1)
    assert gear["ok"] is False
    assert "NPC" in gear["reason"]

    # 不可交易/灵魂绑定物品允许 NPC 售价
    soul = pricer.price_item({"item_id": "SOULBOUND_GEAR"}, 1)
    assert soul["ok"] is True and soul["source"] == "npc" and soul["total"] == 8000

    # AH 近期成交价作为兜底并标注来源
    recent = pricer.price_item({"item_id": "RECENT_ITEM"}, 2)
    assert recent["ok"] is True and recent["source"] == "ah_recent_sold"
    assert recent["base_price"] == 123456.0 and recent["total"] == 246912.0


def test_skyhelper_prices_handlers_and_pet_interpolation():
    from app.services.networth import PriceProvider

    market = {
        "HYPERION": 500_000_000,
        "RECOMBOBULATOR_3000": 10_000_000,
        "ENCHANTMENT_ULTIMATE_WISE_5": 1_000_000,
        "HOT_POTATO_BOOK": 100_000,
        "LVL_1_LEGENDARY_TIGER": 5_000_000,
        "LVL_100_LEGENDARY_TIGER": 20_000_000,
        "PET_ITEM_GOLD_CLAWS": 4_000_000,
        "ACCESSORY_ENRICHMENT": 6_000_000,
        "ESSENCE_WITHER": 1_000,
        "FIRST_MASTER_STAR": 15_000_000,
        "CROWN_OF_AVARICE": 1_000_000_000,
        "CROWN_OF_AVARICE_1B": 2_000_000_000,
    }
    meta = {
        "HYPERION": {
            "name": "Hyperion",
            "category": "SWORD",
            "can_auction": True,
            "upgrade_costs": [[{"type": "ESSENCE", "essence_type": "WITHER", "amount": 150}]],
        },
        "CROWN_OF_AVARICE": {"name": "Crown of Avarice", "category": "HELMET", "can_auction": True},
    }
    pricer = PriceProvider({}, {}, meta, market_prices=market)

    # 基础价 + 重铸/附魔/热土豆/1 星精髓（150×1000×0.75=112.5k）+ 第1大师星
    item = {
        "item_id": "HYPERION",
        "rarity_upgrades": 1,
        "hot_potato_count": 10,
        "upgrade_level": 6,
        "enchantments": {"ultimate_wise": 5},
    }
    priced = pricer.price_item(item, 1)
    assert priced["ok"] and priced["source"] == "skyhelper"
    expected = (
        500_000_000
        + 8_000_000  # recomb 0.8
        + 1_000_000  # hpb
        + 850_000  # enchant 0.85
        + 112_500  # essence star
        + 15_000_000  # first master star
    )
    assert priced["unit_price"] == pytest_approx(expected)

    # 宠物按经验在 LVL_1~LVL_100 间线性插值；带宠物道具
    pet = {"item_id": "PET", "pet_info": {"type": "TIGER", "tier": "LEGENDARY", "exp": 0, "heldItem": "PET_ITEM_GOLD_CLAWS"}}
    p0 = pricer.price_item(pet, 1)
    assert p0["source"] == "skyhelper_pet"
    assert p0["base_price"] == pytest_approx(5_000_000)
    assert p0["unit_price"] == pytest_approx(9_000_000)  # +4M 道具
    pet_hi = {"item_id": "PET", "pet_info": {"type": "TIGER", "tier": "LEGENDARY", "exp": 10**12}}
    p100 = pricer.price_item(pet_hi, 1)
    assert p100["base_price"] == pytest_approx(20_000_000)

    # Crown of Avarice：按收集金币插值覆盖基础价，不重复叠加
    crown = pricer.price_item({"item_id": "CROWN_OF_AVARICE", "extra": {"collected_coins": 500_000_000}}, 1)
    assert crown["base_price"] == pytest_approx(1_500_000_000)
    assert crown["total"] == pytest_approx(1_500_000_000)


def test_museum_and_rune_not_double_counted():
    from app.services.networth import PriceProvider, compute_personal

    market = {
        "ATTRIBUTE_SHARD_MANA_POOL": 1_000_000,
        "CRUX_TALISMAN_7": 2_000_000_000,
        "RUNE_HARMONY_3": 100_000_000,
    }
    pricer = PriceProvider({}, {}, {}, market_prices=market)
    profile = {
        "profile_id": "p",
        "cute_name": "Test",
        "selected": True,
        "members": {
            UUID_A: {
                "currencies": {"coin_purse": 0},
                "inventory": {
                    "inv_contents": {
                        "data": build_container_b64([{"item_id": "RUNE", "runes": {"harmony": 3}}])
                    }
                },
                "rift": {"inventory": {
                    "inv_contents": {"data": build_container_b64([{"item_id": "CRUX_TALISMAN_7"}])},
                }},
                "attributes": {"stacks": {"mana_pool": 10}},
            }
        },
    }
    res = compute_personal(
        profile,
        UUID_A,
        pricer,
        museum_items=[("博物馆 Museum", {"item_id": "CRUX_TALISMAN_7"})],
    )
    by_container = res["by_container"]
    # 符文仅按解析后的 RUNE_HARMONY_3 计一次 base，不额外叠加 Rune 修正
    rune = next(i for i in res["items"] if i["item_id"] == "RUNE")
    assert rune["total"] == pytest_approx(100_000_000)
    assert not rune["adjustments"]
    # 属性碎片和 Rift 不计入，只有博物馆那一件
    assert res["total"] == pytest_approx(2_100_000_000)
    assert by_container.get("博物馆 Museum") == pytest_approx(2_000_000_000)
    assert res["soulbound_total"] >= 2_000_000_000

"""Phase 5 单元测试：等级换算、NBT 解析、玩家摘要解析、物品库与卡片渲染。"""

from __future__ import annotations

import pytest

from tests.conftest import build_container_b64, build_item_bytes


def test_skyblock_level_exact():
    from app.services.skyblock import leveling as lv

    # 每 100 SkyBlock XP = 1 级（steve 样本 56270 XP → 562 级 70%）
    r = lv.skyblock_level(56270)
    assert r["level"] == 562
    assert r["progress"] == 70.0
    assert lv.skyblock_level(None)["level"] is None


def test_skill_levels_and_caps():
    from app.services.skyblock import leveling as lv

    # 满级 60：累计经验 111,672,425
    r = lv.skill_level("SKILL_COMBAT", 387_813_821)
    assert r["level"] == 60 and r["maxed"] is True and r["cap"] == 60
    # Farming 上限 60（MAXED cap）
    assert lv.skill_level("SKILL_FARMING", 155_169_094)["cap"] == 60
    # Foraging：50 + 收集送的 3 级 + 最多可以买的 4 级（买了几级读不到，按经验算）
    extra = {"SKILL_FORAGING_extra_level_cap": 3}
    r2 = lv.skill_level("SKILL_FORAGING", 153_022_330, extra)
    assert r2["cap"] == 57 and r2["level"] == 57 and r2["maxed"] is True and r2["guessed"]
    none = lv.skill_level("SKILL_FORAGING", 153_022_330)
    assert none["level"] == 54 and none["maxed"] is False and none["xp_to_next"] == 0
    few = lv.skill_level("SKILL_FORAGING", 71_803_410, {"SKILL_FORAGING_extra_level_cap": 2})
    assert few["level"] == 53 and few["guessed"] and few["xp_to_next"] > 0
    assert lv.skill_level("SKILL_FORAGING", 33_721_127, extra)["guessed"] is False
    # 符文 25 级上限（独立经验表）
    r3 = lv.skill_level("SKILL_RUNECRAFTING", 1_293_456)
    assert r3["cap"] == 25 and r3["level"] <= 25
    # 0 经验在 0 级
    assert lv.skill_level("SKILL_MINING", 0)["level"] == 0


def test_slayer_level_by_xp():
    from app.services.skyblock import leveling as lv

    r = lv.slayer_level("zombie", 1_000_755)
    assert r["level"] == 9 and r["maxed"]  # 经验表是累计值，1,000,000 就是 9 级
    b = lv.slayer_level("blaze", 402_007)
    assert (b["level"], b["xp_to_next"], b["progress"]) == (8, 597_993, 40.2)
    v = lv.slayer_level("vampire", 3170)
    assert v["level"] == 5 and v["maxed"]
    assert lv.slayer_level("unknown_boss", 100)["level"] is None


def test_catacombs_and_class_level():
    from app.services.skyblock import leveling as lv

    r = lv.catacombs_level(1_404_678_835)
    assert r["level"] == 50 and r["maxed"] is True
    c = lv.dungeon_level(695_502_824)
    assert c["level"] == 50


def test_pet_level():
    from app.services.skyblock import leveling as lv

    assert lv.pet_level("WOLF", "legendary", 0)["level"] == 1
    r = lv.pet_level("WOLF", "legendary", 10**12)
    assert r["level"] == 100 and r["maxed"] is True
    g = lv.pet_level("GOLDEN_DRAGON", "legendary", 10**12)
    assert g["max_level"] == 200 and g["level"] == 200


def test_nbt_decode_item_fields():
    from app.services.skyblock.nbt import decode_item_bytes

    b64 = build_item_bytes(
        {
            "item_id": "HYPERION",
            "uuid": "u-1",
            "modifier": "Heroic",
            "stars": 8,
            "hpb": 15,
            "rarity_upgrades": 1,
            "enchantments": {"ultimate_wise": 5, "sharpness": 7},
            "soulbound": True,
        }
    )
    r = decode_item_bytes(b64)
    assert r is not None
    assert r["item_id"] == "HYPERION"
    assert r["uuid"] == "u-1"
    assert r["modifier"] == "heroic"
    assert r["upgrade_level"] == 8
    assert r["hot_potato_count"] == 15
    assert r["enchantments"] == {"ultimate_wise": 5, "sharpness": 7}
    assert r["soulbound"] is True
    assert decode_item_bytes(None) is None
    assert decode_item_bytes("not-base64!!!") is None


def test_parse_container_items_and_petinfo():
    from app.services.skyblock.nbt import parse_container_items

    b64 = build_container_b64(
        [
            {"item_id": "ENCHANTED_DIAMOND", "count": 64},
            {
                "item_id": "PET",
                "pet_info": {"type": "WOLF", "tier": "LEGENDARY", "exp": 1000},
            },
        ]
    )
    items = parse_container_items(b64)
    assert len(items) == 2
    assert items[0]["item_id"] == "ENCHANTED_DIAMOND" and items[0]["count"] == 64
    assert items[1]["pet_info"]["type"] == "WOLF"


def test_parse_member_summary_missing_fields_are_none():
    from app.services.skyblock.player import parse_member_summary

    profile = {
        "profile_id": "pid",
        "cute_name": "Test",
        "selected": True,
        "members": {"8f3a1c526d0e4b7a9c412e5f7a90b6d8": {"leveling": {"experience": 56270}}},
    }
    s = parse_member_summary(profile, "8f3a1c526d0e4b7a9c412e5f7a90b6d8")
    assert s["sb_level"] == 562
    assert s["coin_purse"] is None  # 未出现 → None，不伪装 0
    assert s["fairy_souls_collected"] is None
    assert s["skills"] == {}
    assert s["pets"] == []


def test_parse_member_summary_full_sample():
    from app.services.skyblock.player import parse_member_summary

    member = {
        "leveling": {"experience": 56270},
        "currencies": {"coin_purse": 216_605_806.9, "essence": {"DIAMOND": {"current": 5}}},
        "player_data": {
            "experience": {
                "SKILL_COMBAT": 100000,
                "SKILL_FORAGING_extra_level_cap": 3,
                "SKILL_FARMING": 2000,
            }
        },
        "slayer": {"slayer_bosses": {"zombie": {"xp": 1_000_755, "claimed_levels": {"level_1": True}}}},
        "dungeons": {
            "dungeon_types": {"catacombs": {"experience": 1000, "tier_completions": {"1": 3}}},
            "player_classes": {"mage": {"experience": 100}},
        },
        "pets_data": {
            "pets": [
                {"type": "WOLF", "tier": "LEGENDARY", "exp": 5000, "active": True, "heldItem": "PET_ITEM"}
            ]
        },
        "collection": {"WHEAT": 100},
        "fairy_soul": {"total_collected": 10},
        "accessory_bag_storage": {"highest_magical_power": 500},
        "inventory": {"bag_contents": {"talisman_bag": {"data": build_container_b64([{"item_id": "DAY_CRYSTAL"}])}}},
    }
    profile = {
        "profile_id": "pid",
        "cute_name": "Main",
        "selected": True,
        "members": {"8f3a1c526d0e4b7a9c412e5f7a90b6d8": member},
    }
    s = parse_member_summary(profile, "8f3a1c526d0e4b7a9c412e5f7a90b6d8")
    assert set(s["skills"].keys()) == {"SKILL_COMBAT", "SKILL_FARMING"}  # 跳过 extra_cap 字段
    assert s["slayer"]["zombie"]["level"] == 9
    assert s["catacombs_level"] == 6  # 1000 XP 累计到 6 级（50+75+110+160+230+330=955）
    assert s["dungeon_floors"][0]["completions"] == 3
    assert s["pets"][0]["level"] >= 1 and s["active_pet"]["type"] == "WOLF"
    assert s["collections"] == {"WHEAT": 100}
    assert s["accessory"]["magical_power"] == 500
    assert s["fairy_souls_collected"] == 10
    assert s["minions"]["crafted_total"] is None  # 存档里没有写，不当成 0


def test_item_db_lookup_with_injected_memory(monkeypatch):
    from app.services.skyblock import items as item_db

    monkeypatch.setattr(
        item_db,
        "_mem",
        {
            "HYPERION": {
                "id": "HYPERION",
                "name": "Hyperion",
                "tier": "MYTHIC",
                "category": "SWORD",
                "npc_sell_price": None,
                "can_auction": True,
                "can_trade": True,
                "soulbound": False,
            },
            "ENCHANTED_DIAMOND": {
                "id": "ENCHANTED_DIAMOND",
                "name": "Enchanted Diamond",
                "tier": "UNCOMMON",
                "category": "ITEM",
                "npc_sell_price": 1280.0,
                "can_auction": True,
                "can_trade": True,
                "soulbound": False,
            },
        },
    )

    async def _run():
        assert await item_db.item_name("HYPERION") == "Hyperion"
        assert await item_db.npc_price("ENCHANTED_DIAMOND") == 1280.0
        hits = await item_db.search_items("diamond")
        assert any(h["id"] == "ENCHANTED_DIAMOND" for h in hits)

    import asyncio

    asyncio.run(_run())

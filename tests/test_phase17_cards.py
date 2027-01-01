"""Phase 17：游戏资料表、RTCA、含装饰品和非绑定的总资产、称号和在线状态、卡片字体和图标。"""

from __future__ import annotations

import asyncio
import io
from types import SimpleNamespace

import pytest
from PIL import Image

from tests.conftest import build_container_b64

UUID = "8f3a1c526d0e4b7a9c412e5f7a90b6d8"
OTHER = "a" * 32
M = 1_000_000


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """不联网：图标、头像、称号都读不到时，查询也要正常。"""
    from app.core.config.settings import settings

    monkeypatch.setattr(settings, "card_item_icons", False)


# ---------- 游戏资料 ----------


def test_gamedata_files_are_consistent():
    from app.gamedata import color, level_color, load

    for boss, info in load("slayers")["bosses"].items():
        assert info["xp"] == sorted(info["xp"]) and len(info["rewards"]) == len(info["xp"]), boss
        assert all(stat in load("game")["stats"] for r in info["rewards"] for stat in r), boss
    assert len(load("dungeons")["xp"]) == load("dungeons")["max_level"]
    assert sum(load("dungeons")["xp"]) == 569_809_640
    assert (level_color(39), level_color(40), level_color(564), level_color(None)) == ("gray", "white", "dark_red", "gray")
    assert color("gold") == (255, 170, 0)


def test_slayer_levels_and_bonuses():
    from app.services.skyblock import leveling as lv

    data = {"zombie": 1_000_755, "spider": 1_003_505, "wolf": 1_000_558, "enderman": 1_000_894, "vampire": 3170, "blaze": 302_007}
    levels = {k: lv.slayer_level(k, v)["level"] for k, v in data.items()}
    assert levels == {"zombie": 9, "spider": 9, "wolf": 9, "enderman": 9, "vampire": 5, "blaze": 7}
    total = lv.slayer_rewards(levels)
    assert {k: total[k] for k in ("health", "speed", "crit_damage", "intelligence", "strength", "true_defense")} == {"health": 79, "speed": 3, "crit_damage": 19, "intelligence": 13, "strength": 3, "true_defense": 1}
    assert lv.slayer_rewards({"new_boss": 3, "zombie": None}) == {}


def test_overflow_and_rtca():
    from app.services.skyblock import dungeons
    from app.services.skyblock import leveling as lv

    full, at47 = sum(lv.DUNGEON_XP_INC), sum(lv.DUNGEON_XP_INC[:47])
    cata = lv.dungeon_level(full + 845.53 * M)
    assert (cata["level"], cata["overflow_level"], round(cata["current_xp"] / M, 2), cata["maxed"]) == (50, 54, 45.53, True)
    xp = {"healer": full + 127 * M, "mage": at47 + 1.16 * M, "berserk": at47 + 69.41 * M, "archer": full, "tank": at47 + 21.72 * M}
    plan = dungeons.runs_to_average(xp, 300_000, {"shared": 0.3, "classes": dict.fromkeys(xp, 0.1)})
    assert plan["total"] == 1208 and plan["per_class"] == {"healer": 0, "mage": 497, "berserk": 280, "archer": 0, "tank": 431}


def test_rtca_reads_boosts_from_profile():
    from app.services.skyblock import dungeons

    member = {
        "inventory": {
            "inv_armor": {"data": build_container_b64([{"item_id": "POWER_WITHER_CHESTPLATE", "enchantments": {"growth": 7}}, {"item_id": "GOLDEN_NECRON_HEAD", "enchantments": {"hecatomb": 10}}])},
            "bag_contents": {"talisman_bag": {"data": build_container_b64([{"item_id": "SCARF_STUDIES"}, {"item_id": "SCARF_GRIMOIRE"}])}},
        },
        "attributes": {"stacks": {"catacombs_graduate": 32}},
        "player_data": {"perks": {"heart_of_gold": 5, "cold_efficiency": 3}},
    }
    b = dungeons.read_boosts(member)
    assert b["shared"] == pytest.approx(0.04 + 0.06 + 0.2)
    assert b["classes"] == pytest.approx({"healer": 0.1, "mage": 0.06, "berserk": 0, "archer": 0, "tank": 0})
    assert dungeons.read_boosts({})["shared"] == 0


def test_official_skill_table_overrides_and_adds(monkeypatch):
    from app.services.skyblock import leveling as lv

    for name in ("SKILL_NAMES", "SKILL_CAPS", "_SKILL_TABLES"):
        monkeypatch.setattr(lv, name, dict(getattr(lv, name)))
    lv.apply_official_skills({
        "SAILING": {"name": "Sailing", "maxLevel": 2, "levels": [{"level": 1, "totalExpRequired": 50.0}, {"level": 2, "totalExpRequired": 175.0}]},
        "MINING": {"name": "Mining", "maxLevel": 70, "levels": [{"level": 1, "totalExpRequired": 50.0}]},  # 不完整，忽略
    })  # fmt: skip
    r = lv.skill_level("SKILL_SAILING", 100)
    assert (r["name"], r["level"], r["cap"], r["progress"]) == ("Sailing", 1, 2, 40.0)
    assert lv.SKILL_CAPS["SKILL_MINING"] == 60


# ---------- 存档解析到卡片 ----------


def _member():
    return {
        "leveling": {"experience": 56_430},
        "currencies": {"coin_purse": 1000},
        "profile": {"bank_account": 500},
        "slayer": {"slayer_bosses": {
            "blaze": {"xp": 402_007, "boss_kills_tier_0": 1, "boss_kills_tier_3": 657, "boss_kills_tier_4": 2},
            "warden": {"xp": 10, "boss_kills_tier_0": 2},  # 资料表里没有的新 Boss
        }},
        "dungeons": {
            "dungeon_types": {"catacombs": {"experience": 700_000_000, "tier_completions": {"7": 10, "total": 10}, "fastest_time": {"7": 281_619}, "fastest_time_s_plus": {"7": 290_000}}, "master_catacombs": {"tier_completions": {"7": 5}}},
            "player_classes": {"mage": {"experience": 600_000_000}, "tank": {"experience": 1000}}, "selected_dungeon_class": "mage", "secrets": 150,
        },
        "player_data": {"experience": {"SKILL_COMBAT": 1000}},
        "skill_tree": {"experience": {"mining": 97_000}},
        "nether_island_player_data": {"kuudra_completed_tiers": {"none": 3, "highest_wave_none": 9}},
        "inventory": {"inv_armor": {"data": build_container_b64([{"item_id": "BOOTS"}, {"item_id": "HELMET"}])}},
    }  # fmt: skip


async def test_profile_to_every_card(monkeypatch):
    from app.core.cpu import run_cpu
    from app.renderer import cards
    from app.services.skyblock import dungeons, player
    from app.services.skyblock import format as fmt

    member = _member()
    s = player.parse_member_summary({"profile_id": "p", "cute_name": "Mango", "members": {UUID: member}}, UUID)
    result = {"uuid": UUID, "selected": s, "profiles": [s], "fetched_at": None, "member": member}

    slayer = fmt.slayer_ctx(result, "Steve")
    assert [(b["level"], [t["kills"] for t in b["tiers"]]) for b in slayer["slayers"]] == [(8, [1, 0, 0, 657, 2]), (None, [2])]
    assert slayer["slayers"][1]["name"] == "Warden" and slayer["total_xp"] == 402_017

    rtca = await run_cpu(dungeons.rtca, s, member)
    d = fmt.dungeon_ctx(result, "Steve", rtca)
    assert (d["runs"], d["secrets_per_run"], d["catacombs_detail"]["overflow_level"]) == (15, 10, 50)
    assert len(d["classes"]) == 5 and [p["floor"] for p in d["rtca"]["plans"]] == ["M7"] and d["rtca"]["cata"] is None  # 700M 已经满级
    assert d["floors"][0]["fastest_s_plus"] == "4:50" and d["class_average"] < d["classes"][1]["level"]

    sb = {**fmt.overview_ctx(result, "Steve"), "cmd": {"skill": "skill", "dungeon": "dungeon", "slayer": "slayer", "pet": "pet", "networth": "nw"}}
    assert sb["networth"] is None and sb["hotm"] == 5 and [g["icon"] for g in sb["gear"]] == ["HELMET", "BOOTS"] and sb["top_floor"] == {"name": "M7", "count": 5}
    for key, ctx in (("slayer.result", slayer), ("dungeon.result", d), ("dungeon.result", fmt.dungeon_ctx(result, "Steve")), ("sb.result", sb), ("skill.result", fmt.skill_ctx(result, "Steve"))):
        for font in ("default", "minecraft", "已删除的字体"):
            assert Image.open(io.BytesIO(cards.render(key, ctx, font=font))).width == 1400


def _pricer():
    from app.services.networth import PriceProvider

    prices = {
        "HYPERION": 1000 * M, "DYE_NECRON": 100 * M, "SOUL_SWORD": 50 * M, "PARTY_HAT": 10 * M, "HELM": 5 * M, "HELM_SKINNED_COOL_SKIN": 45 * M,
        "LVL_1_LEGENDARY_WOLF": 1 * M, "LVL_100_LEGENDARY_WOLF": 20 * M, "LVL_100_LEGENDARY_WOLF_SKINNED_HUSKY": 60 * M, "LVL_1_LEGENDARY_WOLF_SKINNED_HUSKY": 41 * M, "ENCHANTED_COAL": 100,
    }  # fmt: skip
    meta = {"PARTY_HAT": {"name": "Party Hat", "category": "COSMETIC"}, "HYPERION": {"name": "Hyperion", "tier": "LEGENDARY"}}
    return PriceProvider({}, {}, meta, market_prices=prices)


def test_networth_with_and_without_cosmetics():
    from app.services.networth import compute_personal
    from app.services.skyblock import format as fmt

    p = _pricer()
    dyed = p.price_item({"item_id": "HYPERION", "dye_item": "DYE_NECRON", "display_name": "Heroic Hyperion", "rarity": "mythic"})
    assert dyed["cosmetic"] == 90 * M and dyed["total"] == 1090 * M and dyed["item_name"] == "Heroic Hyperion" and dyed["rarity"] == "mythic"
    assert p.price_item({"item_id": "HYPERION", "rarity_upgrades": 1})["rarity"] == "mythic"
    assert p.price_item({"item_id": "HELM", "skin": "COOL_SKIN"})["cosmetic"] == 40 * M
    assert p.price_item({"item_id": "PARTY_HAT"})["cosmetic"] == 10 * M

    member = {
        "currencies": {"coin_purse": 1 * M, "essence": {}}, "profile": {"bank_account": 2 * M}, "leveling": {"experience": 100},
        "pets_data": {"pets": [{"type": "WOLF", "tier": "LEGENDARY", "exp": 1e12, "skin": "HUSKY", "heldItem": None}]},
        "inventory": {"inv_contents": {"data": build_container_b64([{"item_id": "HYPERION"}, {"item_id": "SOUL_SWORD", "soulbound": True}, {"item_id": "PARTY_HAT"}])}, "sacks_counts": {"ENCHANTED_COAL": 50}},
    }  # fmt: skip
    r = compute_personal({"profile_id": "p", "cute_name": "Mango", "banking": {"balance": 3 * M}, "members": {UUID: member}}, UUID, p)
    ctx = fmt.networth_ctx(r, "Steve")
    assert ctx["networth_cosmetic"] == 1000 * M + 50 * M + 10 * M + 60 * M + 5000 + 6 * M
    assert ctx["networth_cosmetic"] - ctx["networth"] == 50 * M  # 帽子 10M + 宠物皮肤 40M
    assert ctx["networth"] - ctx["networth_unbound"] == 50 * M  # 灵魂绑定的剑
    assert [(g["name"], g["count"]) for g in ctx["groups"]] == [("物品", 3), ("宠物", 1), ("袋子", 1), ("装饰品", 2)]
    assert sum(g["total"] for g in ctx["groups"][:-1]) + 6 * M == pytest.approx(ctx["networth"])  # 各类相加等于总数
    assert ctx["groups"][1]["top"][0]["icon"] == "PET_WOLF" and ctx["sb_level"] == 1


def test_item_name_and_rarity_from_nbt():
    from nbt import nbt as n

    from app.services.skyblock import nbt as parser

    tag, display, name, lore = n.TAG_Compound(name="tag"), n.TAG_Compound(name="display"), n.TAG_String(name="Name", value="§dHeroic Hyperion §6✪✪✪✪✪§c➎"), n.TAG_List(name="Lore", type=n.TAG_String)
    for line in ("§7Gear Score: 1", "§7This item is a rare find", "§d§l§ka§r §d§lMYTHIC DUNGEON SWORD §ka"):
        lore.tags.append(n.TAG_String(value=line))
    display.tags += [lore, name]
    tag.tags.append(display)
    out: dict = {}
    parser._lore_flags(tag, out)
    assert out["display_name"] == "Heroic Hyperion" and out["rarity"] == "mythic"


# ---------- 称号和在线状态 ----------


def test_rank_parsing():
    from app.renderer.engine import rank_parts
    from app.services.hypixel.identity import parse_rank, rank_text

    r = parse_rank({"newPackageRank": "MVP_PLUS", "monthlyPackageRank": "SUPERSTAR", "rankPlusColor": "DARK_GREEN", "monthlyRankColor": "AQUA"})
    assert (rank_text(r), r["color"], r["plus_color"]) == ("[MVP++]", "aqua", "dark_green")
    assert parse_rank({"newPackageRank": "MVP_PLUS", "monthlyPackageRank": "NONE"})["plus_color"] == "red"
    assert rank_text(parse_rank({"rank": "YOUTUBER", "newPackageRank": "VIP"})) == "[YOUTUBE]"
    assert rank_text(parse_rank({"prefix": "§d[PIG§b+++§d]"})) == "[PIG+++]"
    assert parse_rank({"newPackageRank": "NONE"}) is None and rank_text(None) == ""
    assert "".join(t for t, _ in rank_parts(r, "Steve")) == "[MVP++] Steve" and rank_parts(None, "Steve") == [("Steve", (170, 170, 170))]


async def test_online_offline_unknown(monkeypatch):
    from app.services.hypixel import identity

    session, player = {"online": True, "gameType": "SKYBLOCK", "mode": "hub"}, {"lastLogin": 10, "lastLogout": 5}

    async def fetch_session(uuid):
        return session

    async def fetch_player(uuid):
        return player

    monkeypatch.setattr(identity.api, "fetch_session", fetch_session)
    monkeypatch.setattr(identity.api, "fetch_player", fetch_player)

    async def look():
        await identity._online.clear()
        await identity._players.clear()
        return (await identity.load_identity(UUID))["status"]

    assert await look() == "online"
    session = {"online": False}
    assert await look() == "unknown"  # 登录之后没有下线，却显示不在线：玩家隐藏了状态
    player = {"lastLogin": 10, "lastLogout": 20}
    assert await look() == "offline"
    player = {}
    assert await look() == "unknown"

    async def broken(uuid):
        raise RuntimeError("boom")

    monkeypatch.setattr(identity.api, "fetch_player", broken)
    monkeypatch.setattr(identity.api, "fetch_session", broken)
    assert await look() == "unknown"
    assert (await identity.load_identity(None))["status"] == "unknown"


# ---------- 合作存档 ----------


def test_coop_uses_rank_and_sorts_members():
    from app.renderer import cards, engine
    from app.services.networth import compute_coop
    from app.services.skyblock import format as fmt

    def member(coins):
        return {"currencies": {"coin_purse": coins}, "inventory": {"inv_contents": {"data": build_container_b64([{"item_id": "PARTY_HAT"}])}}}

    coop = compute_coop({"cute_name": "Mango", "banking": {"balance": 7}, "members": {UUID: member(5), OTHER: member(9 * M)}}, _pricer(), member_names={UUID: "Steve", OTHER: "XiaoMai"})
    ctx = fmt.coop_ctx(coop, "Steve", {OTHER: {"rank": {"text": "MVP", "plus": "+", "color": "aqua", "plus_color": "red"}, "status": "online"}})
    assert [(m["index"], m["name"], m["rank_text"], m["total"]) for m in ctx["members"]] == [(1, "XiaoMai", "[MVP+]", 9 * M), (2, "Steve", "", 5)]
    assert ctx["coop_total"] == 9 * M + 12 and ctx["coop_cosmetic"] == 29 * M + 12
    card = cards.build("coop.result", ctx, UUID)
    assert card.player == "" and engine.needs(card)[1] == {UUID, OTHER}  # 没有玩家标题，只读成员头像


# ---------- 头像、图标、字体 ----------


def test_head_shows_second_layer():
    from app.renderer import skin

    tex = Image.new("RGBA", (64, 64))
    tex.paste((200, 0, 0, 255), (8, 8, 16, 16))
    assert skin.face(tex, 80).getpixel((0, 0)) == (200, 0, 0, 255)  # 没有第二层时铺满
    tex.paste((0, 0, 200, 255), (40, 8, 48, 12))
    img = skin.face(tex, 80)
    assert img.getpixel((2, 2)) == (0, 0, 200, 255) and img.getpixel((40, 60))[:3] == (200, 0, 0)
    assert img.getpixel((0, 70))[3] == 0  # 脸比第二层小一圈


async def test_icons_are_downloaded_once_and_failures_are_harmless(tmp_path, monkeypatch):
    from app.core.config.settings import settings
    from app.renderer import assets

    buf = io.BytesIO()
    Image.new("RGBA", (256, 256), (1, 2, 3, 255)).save(buf, format="PNG")
    calls, finish = [], asyncio.Event()

    async def request(client, method, url, **kw):
        item = url.rsplit("/", 1)[1]
        calls.append(item)
        if item == "SLOW":
            await finish.wait()
        body = {"HYPERION": buf.getvalue(), "SLOW": buf.getvalue(), "BAD": b"<html>"}.get(item, b"")
        return SimpleNamespace(status_code=200 if body else 404, content=body)

    monkeypatch.setattr(settings, "card_item_icons", True)
    monkeypatch.setattr(assets, "_DIR", tmp_path)
    monkeypatch.setattr(assets, "_WAIT", 1.5)
    monkeypatch.setattr(assets, "_paused_until", 0.0)
    assets._memory.clear()
    assets._missing.clear()
    monkeypatch.setattr(assets._api, "request", request)
    monkeypatch.setattr(assets, "http_manager", SimpleNamespace(client=None))
    got = await assets.icons({"HYPERION", "BAD", "NONE", "SLOW", "../../etc/passwd"})
    assert set(got) == {"HYPERION"} and got["HYPERION"].size == (96, 96)
    assert [p.name for p in tmp_path.iterdir()] == ["HYPERION.png"] and "passwd" not in calls
    finish.set()  # 没赶上的图在后台下载完，下次就有
    await asyncio.gather(*assets._jobs.values())
    calls.clear()
    assets._memory.clear()
    assert set(await assets.icons({"HYPERION", "BAD", "NONE", "SLOW"})) == {"HYPERION", "SLOW"} and calls == []


async def test_card_font_setting(temp_db):
    from app.renderer import cards
    from app.services import app_settings
    from app.services import output_system as out

    labels = {c["value"]: c["label"] for c in __import__("app.renderer.theme", fromlist=["x"]).choices()}
    assert labels["minecraft"] == "Minecraft cnFont+Custom enFont" and next(iter(labels)) == "default"
    assert app_settings._coerce("card_font", "minecraft") == "minecraft"
    with pytest.raises(ValueError):
        app_settings._coerce("card_font", "nope")
    ctx = out.sample_context("skill.result")
    assert cards.render("skill.result", ctx, font="default") != cards.render("skill.result", ctx, font="minecraft")


def test_numbers_are_never_cut_off():
    """数字放不下时缩小字号，不能变成「1,35…」。"""
    from app.renderer import engine, theme

    for font in theme.themes():
        theme.use(font)
        stats = engine.Stats([(f"T{i}", "12,350") for i in range(6)], cols=6, size=34)
        drawn = []
        pen = SimpleNamespace(text=lambda x, y, text, f, *a, **k: drawn.append((text, f.length(text))))
        stats.draw(pen, 0, 0, 580)
        assert [d for d in drawn if d[0] == "12,350" and d[1] <= 90] and not any("…" in d[0] for d in drawn), font
    theme.use("default")

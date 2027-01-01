"""phase18：总资产对照、升级指南、倒卖排行、群开关等。"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from app.services.networth import PriceProvider, compute_personal
from app.services.skyblock.format import networth_numbers
from app.services.skyblock.player import _parse_museum_items

UUID = "a" * 32


def test_networth_matches_skyhelper():
    """同一份真实存档、同一张价格表，结果要和 SkyHelper 一样（允许差 0.05%）。"""
    data = json.loads(gzip.decompress((Path(__file__).parent / "networth_parity/profile.json.gz").read_bytes()))
    museum = _parse_museum_items({"members": {UUID: data["museum"]}})[UUID]
    result = compute_personal({"members": {UUID: data["member"]}}, UUID, PriceProvider({}, {}, data["meta"], market_prices=data["prices"]), museum_items=museum)
    numbers, expected = networth_numbers(result), data["expected"]
    close = lambda ours, theirs: abs(ours - theirs) <= theirs * 0.0005  # noqa: E731
    assert close(result["total"], expected["networth"])
    assert close(result["tradable_total"] + result["coin_purse"], expected["unsoulbound"])
    assert close(numbers["networth"], expected["noncosmetic"])


def test_networth_leaves_out_what_other_sites_leave_out():
    """已融合的属性碎片、Rift 物品、价格表里没有的物品都不计入。"""
    from test_phase6_networth import build_container_b64

    prices = {"ATTRIBUTE_SHARD_MANA_POOL": 1e6, "HYPERION": 1e9}
    container = {"data": build_container_b64([{"item_id": "HYPERION"}, {"item_id": "OLD_THING"}])}
    member = {
        "currencies": {"coin_purse": 0},
        "inventory": {"inv_contents": container},
        "rift": {"inventory": {"inv_contents": container}},
        "attributes": {"stacks": {"mana_pool": 24}},
    }
    pricer = PriceProvider({}, {"OLD_THING": {"lowest_bin": 9e9}}, {}, market_prices=prices)
    result = compute_personal({"members": {UUID: member}}, UUID, pricer)
    assert result["total"] == 1e9
    assert [u["item_id"] for u in result["unpriced"]] == ["OLD_THING"]


# ---------- 地牢 ----------


def test_cata_runs_and_rtca_use_m7():
    from app.services.skyblock import dungeons
    from app.services.skyblock import leveling as lv

    maxed = {"cata": {"ring": True, "hecatomb": 0.02, "explorer": 0.0}}
    assert dungeons.cata_xp(300_000, 25, maxed) == 504_000  # 专家戒指 + Hecatomb X 的 M7，和 adjectils 计算器一致
    assert dungeons.runs_to_cata(504_000 * 3 - 1, 300_000, 100, maxed) == {"total": 3, "xp_per_run": 504_000}
    fresh = dungeons.runs_to_cata(10_000_000, 28_000, 0, {"cata": {"ring": False, "hecatomb": 0, "explorer": 0}})
    assert fresh["total"] > 10_000_000 / fresh["xp_per_run"]  # 前 25 把的加成还没满，要多打几把

    at40 = float(sum(lv.DUNGEON_XP_INC[:40]))
    r = dungeons.rtca({"catacombs_detail": {"xp": at40}, "dungeon_classes": {}, "dungeon_floors": [{"name": "F7", "completions": 30}]}, {})
    assert [p["floor"] for p in r["plans"]] == ["M7"] and r["cata"]["left"] == sum(lv.DUNGEON_XP_INC[40:50])
    f7, m7 = r["cata"]["runs"]
    assert (f7["floor"], m7["floor"]) == ("F7", "M7") and f7["total"] > m7["total"] > 0


# ---------- 玩家名 ----------


def test_dashes_stand_for_underscores():
    from app.services.minecraft.player import clean_name

    assert clean_name("zi--min") == clean_name("zi——min") == clean_name("zi—min") == "zi__min"
    assert clean_name(" MC-tianci ") == "MC_tianci"
    dashed = "069a79f4-44e9-4726-a5be-fca90e38aaf5"
    assert clean_name(dashed) == dashed


# ---------- 群开关 ----------


def _group_event(text: str, *, qq: int = 5, role: str = "member"):
    from app.bot.core import Message, MessageEvent

    return MessageEvent(str(qq), Message(text), group_id="777", message_id="1", role=role)


async def test_group_switch(temp_db, monkeypatch):
    from app.bot.core import Ignored

    from app.bot.commands import group_switch
    from app.bot.handlers.access import guard
    from app.services import command_registry, permissions
    from app.services.notifications import Notifier

    monkeypatch.setattr(permissions.settings, "superusers", "9", raising=False)
    monkeypatch.setattr(permissions.settings, "group_access_mode", "open", raising=False)
    await permissions.invalidate_cache()
    owner, admin = {"role": "owner"}, {"qq": 9}

    async def heard(text: str, **who) -> bool:
        try:
            await guard(_group_event(text, **who))
            return True
        except Ignored:
            return False

    async def pushed() -> bool:
        return not await Notifier._is_banned("group", "777")

    # /enable、/disable 只有机器人管理员能用
    assert "只有机器人管理员" in await group_switch._switch(_group_event("/disable", **owner), False)
    assert await heard("/sb") and await pushed()
    assert "已停用" in await group_switch._switch(_group_event("/disable", **admin), False)
    assert (await permissions.get_group("777"))["is_blacklisted"]  # 所有群都能用时，停用就是加入黑名单
    assert not await heard("/sb") and not await heard("/sb", **admin) and not await pushed()
    assert not await heard("/enable", **owner) and not await heard("/mute", **owner) and await heard("/enable", **admin)
    assert "已启用" in await group_switch._switch(_group_event("/enable", **admin), True)
    assert await heard("/sb") and await pushed()

    # 只回复白名单群时，启用停用就是加入、移出白名单，没启用的群也不推送
    monkeypatch.setattr(permissions.settings, "group_access_mode", "whitelist", raising=False)
    assert await heard("/sb") and await pushed()
    await group_switch._switch(_group_event("/disable", **admin), False)
    group = await permissions.get_group("777")
    assert not group["is_whitelisted"] and not group["is_blacklisted"]
    assert not await heard("/sb") and not await heard("/unmute", **owner) and not await pushed()
    await group_switch._switch(_group_event("/enable", **admin), True)

    # /mute 只停推送；/mute all 什么都不发，但群还在白名单
    assert "只有群主和管理员" in await group_switch._mute(_group_event("/mute"), "push")
    assert "停止主动推送" in await group_switch._mute(_group_event("/mute", **owner), "push")
    assert await heard("/sb") and not await pushed()
    assert "完全静音" in await group_switch._mute(_group_event("/mute all", **owner), "all")
    assert not await heard("/sb") and not await heard("/sb", **admin) and not await pushed()
    assert (await permissions.get_group("777"))["is_whitelisted"]
    assert not await heard("/unmute") and not await heard("unmute", **owner) and await heard("/unmute", **owner)
    assert "/unmute" in await group_switch._switch(_group_event("/enable", **admin), True)  # 提醒还在静音
    assert "已取消静音" in await group_switch._mute(_group_event("/unmute", **owner), "off")
    assert await heard("/sb") and await pushed()

    labels = {c["key"]: c["permission"] for c in command_registry.DEFAULT_COMMANDS}
    assert labels["enable"] == labels["disable"] == "admin" and labels["mute"] == labels["unmute"] == "group"


async def test_help_hides_admin_commands_from_members(temp_db, monkeypatch):
    from app.bot.commands import help as help_mod
    from app.services import permissions

    sent = {}

    async def fake_reply(matcher, key, ctx, **kw):
        sent.update(names={c["name"] for g in ctx["groups"] for c in g["commands"]})

    monkeypatch.setattr(help_mod, "reply", fake_reply)
    from app.bot.core import Message

    async def names(**kw):
        await permissions.invalidate_cache()
        await help_mod.handle_help(None, _group_event("/help", **kw), Message(""))
        return sent["names"]

    admin_only = {"/enable", "/disable", "/qqadmin", "/adminstatus", "/customcmd", "/notify", "/sub", "/ahrefresh"}
    member = await names()
    assert not member & (admin_only | {"/mute", "/unmute"}) and {"/sb", "/exp", "/flip"} <= member
    assert {"/mute", "/unmute"} <= await names(role="owner") and not (await names(role="owner")) & admin_only
    async with temp_db() as session:
        from app.database.models_auth import QQUser

        session.add(QQUser(qq_id="9", is_admin=True))
        await session.commit()
    assert "/qqadmin" in await names(qq=9)


# ---------- 集市 ----------


async def test_flip_pages_with_averages_and_volumes(temp_db, monkeypatch):
    from datetime import timedelta

    from app.bot.commands import market
    from app.core.timeutil import utcnow
    from app.database.models_business import BazaarPriceHistory as H
    from app.services import bazaar

    def product(i: int):
        levels = lambda price: [{"pricePerUnit": price, "amount": 500, "orders": 5}]  # noqa: E731
        return {"product_id": f"ITEM_{i}", "buy_summary": levels(120 + i), "sell_summary": levels(100), "quick_status": {"buyPrice": 120 + i, "sellPrice": 100, "buyMovingWeek": 700_000, "sellMovingWeek": 1_400_000}}

    async def all_products(force: bool = False):
        return {"last_updated": 1_798_300_000_000, "products": {f"ITEM_{i}": product(i) for i in range(230)}}

    monkeypatch.setattr(bazaar, "get_bazaar_all", all_products)
    monkeypatch.setattr(bazaar, "_display_name", lambda pid: _value(pid.title()))
    await bazaar._stats_cache.clear()
    now = utcnow()
    async with temp_db() as session:
        for hours, buy in ((1, 100.0), (25, 200.0), (100, 300.0), (24 * 9, 9999.0)):
            session.add(H(product_id="ITEM_229", buy_price=buy, sell_price=buy / 2, buy_moving_week=630_000, sell_moving_week=1_400_000, sampled_at=now - timedelta(hours=hours)))
        await session.commit()

    ctx = await market.flip_ctx(1, None)
    assert (len(ctx["flips"]), ctx["pages"], ctx["total"], ctx["flips"][0]["product_id"]) == (20, 10, 200, "ITEM_229")
    top = ctx["flips"][0]
    assert (top["buy_1d"], top["buy_7d"], top["sell_7d"]) == (100, 200, 100)  # 9 天前的不算
    assert (top["buy_volume_1d"], top["sell_volume_1d"], top["buy_volume_7d"]) == (160_000, 200_000, 700_000)
    other = ctx["flips"][1]
    assert other["buy_1d"] is None and other["buy_volume_1d"] == 100_000  # 没有历史时用日均
    last = await market.flip_ctx(99, market.parse_amount("1m"))
    assert last["page"] == 10 and last["flips"][-1]["index"] == 200 and last["flips"][0]["budget_qty"] == 10_000
    rich = (await market.flip_ctx(1, market.parse_amount("100b")))["flips"]  # 本金再多，也不超过一天的成交量
    assert [f["budget_qty"] for f in rich[:2]] == [160_000, 100_000]
    assert rich[0]["budget_profit"] == 160_000 * rich[0]["order_book_profit_per_unit"]
    assert ctx["price_time"]
    assert [market.parse_amount(x) for x in ("50,000", "1.5b", "2K")] == [50_000, 1.5e9, 2000]


async def _value(v):
    return v


# ---------- 经验进度 ----------


def test_sbxp_reads_profile():
    from app.gamedata import load
    from app.services.skyblock import sbxp

    data = load("sbxp_tables")
    assert sbxp.find_category("战斗") == sbxp.find_category("Slaying") == "slaying" and sbxp.find_category("Steve") is None

    member = {
        "leveling": {
            "experience": 12_345, "highest_pet_score": 100, "mining_fiesta_ores_mined": 9_999_999, "completions": {"NUCLEUS_RUNS": 80},
            "completed_tasks": [
                "FAST_TRAVEL_END", "BANK_UPGRADE_SUPER_DELUXE", "SPOOKY_FESTIVAL_GOLD", "SPOOKY_FESTIVAL_SPOOKY_HOOK_4", "DRAGON_ESSENCE_ONE_PUNCH_3", "DIAMOND_ESSENCE_RHINESTONE_INFUSION_9",
                "KILL_ARACHNE_TIER_2", "KILL_SUPERIOR_DRAGON", "KILL_OLD_DRAGON", "PERSONAL_BANK_TWO", "SONG_VIE_EN_ROSE_90", "SONG_VIE_EN_ROSE_100", "COMPLETE_CATACOMBS5", "COMPLETE_MASTER_CATACOMBS1",
                "TROPHY_SEA_FROG_GOLD", "TROPHY_BULLFROG_BRONZE", "TROPHY_VANILLE_DIAMOND", "SAFARI_MILESTONE_ICY_10", "SOMETHING_NEW_1",
            ],
        },
        "player_data": {"experience": {"SKILL_COMBAT": 10**9, "SKILL_SOCIAL": 10**9}, "unlocked_coll_tiers": ["WHEAT_1", "WHEAT_-1"], "crafted_generators": ["WHEAT_1", "WHEAT_11"]},
        "slayer": {"slayer_bosses": {"zombie": {"xp": 1_000_000, "boss_kills_tier_0": 3, "boss_kills_tier_4": 1}}},
        "bestiary": {"milestone": {"last_claimed_milestone": 512}},
        "attributes": {"stacks": {"mana_steal": 99, "mana_steal_new": 1, "not_known_yet": 5}},
        "dungeons": {"dungeon_types": {"catacombs": {"experience": 10**10, "tier_completions": {"1": 24}}, "master_catacombs": {"tier_completions": {"1": 1}}}},
    }  # fmt: skip
    mate = {"player_data": {"unlocked_coll_tiers": ["WHEAT_2"], "crafted_generators": ["WHEAT_1", "WHEAT_12"]}}
    got = sbxp.earned(member, team=[member, mate], garden={"garden_experience": 280, "unlocked_plots_ids": ["a"], "resources_collected": {"INK_SACK:3": 240}, "composter_data": {"upgrades": {"speed": 8}}}, museum=["ABYSSAL"])
    want = {
        "fast_travel": 15, "bank": 30, "spooky": 40, "shop_spooky": 5, "essence_dragon": 3, "essence_diamond": 1, "arachne": 40, "dragons": 75, "personal_bank": 35, "harp": 7, "floors": 80,
        "trophy_frogs": 15, "trophy_fish": 32, "safari_milestones": 10, "skills": 1000, "collections": 8, "minions": 1 + 12 + 24, "pets": 300, "slayer_levels": 725, "slayer_kills": 100, "bestiary": 5630,
        "catacombs": 1220, "boss_collections": 15, "attributes": 1, "plots": 5, "crop_milestones": 2, "composter": 9, "garden_level": 30,
    }  # fmt: skip
    assert {k: got[k] for k in want} == want and got["museum"] > data["museum"]["ABYSSAL"]
    assert "accessories" not in got and "hotm" not in got  # 读不到的不当成 0

    p = sbxp.progress(member, team=[member, mate])
    event = next(c for c in p["categories"] if c["key"] == "event")
    by = {t["key"]: t["earned"] for t in event["tasks"]}
    assert by["fiesta"] == 200 and by["seasoning"] is None and event["unknown"] >= 1  # 不会超过上限
    v = sbxp.view(p, "event")
    assert v["level"] == 123 and v["category"]["key"] == "event" and "tasks" not in v["categories"][0]


# ---------- 卡片 ----------


def test_header_font_is_fixed_and_compressed_cards_are_small():
    import io

    from PIL import Image

    from app.renderer import cards, engine, sample, theme
    from app.services import output_system as out

    def picture(font, compress=False):
        card, assets = sample.prepare(cards.build("sb.result", out.sample_context("sb.result")), {})
        return cards.draw(card, assets, font, compress)

    a, b, small = picture("default"), picture("minecraft"), picture("default", True)
    head = lambda png: Image.open(io.BytesIO(png)).convert("RGB").crop((0, 0, engine.W, engine.HEADER)).tobytes()  # noqa: E731
    assert head(a) == head(b) and a != b
    assert Image.open(io.BytesIO(small)).size == Image.open(io.BytesIO(a)).size and len(small) < len(a) * 0.45
    theme.use("default")
    with theme.using("minecraft"):
        assert theme._current.get() == "minecraft"
    assert theme._current.get() == "default"

    for plus in ("black", "dark_red", "red", "gold", "yellow", "white", "aqua", "dark_blue"):
        back, ink = engine._plus_colors({"plus_color": plus})
        assert abs(engine._light(back) - engine._light(ink)) > 70, plus


def test_tag_text_fits_the_tag_in_every_font():
    """标题栏和列表里的标签：换哪一套字体，字高都占标签的一半多一点，左右留白相同。"""
    from app.renderer import engine, theme

    for name in theme.themes():
        with theme.using(name):
            for h in (36, 64):
                for text in ("564", "MVP", "Lv100", "等级"):
                    f, ((left, width),) = engine._pill((text,), h)
                    a, b = f.ink(text)
                    # 点阵中文字只能整数倍放大，小标签里没有刚好的大小，只要求不超出；现在的标签都是英文和数字
                    low, high = (0.45, 0.65) if text.isascii() else (0.3, 0.8)
                    assert low <= f.cap(text) / h <= high, (name, h, text)
                    assert left + a == width - left - b, (name, h, text)


def test_last_seen_text():
    from app.core.timeutil import utcnow
    from app.services.hypixel.identity import last_seen

    now = int(utcnow().timestamp() * 1000)
    assert last_seen({"status": "online"}) == "在线" and last_seen(None) == ""
    assert last_seen({"status": "offline", "last_logout": now}).startswith("最后上线 ")
    assert last_seen({"status": "offline", "last_logout": 1_600_000_000_000}).startswith("最后上线 2020-")
    assert last_seen({"status": "unknown", "last_logout": None}) == "上线时间未公开"


def test_recent_dungeon_runs():
    from app.services.skyblock import dungeons

    hour, day = 3_600_000, 86_400_000
    now = 20_000 * day + 5 * hour
    run = lambda ago, kind="master_catacombs", tier=7, rid=None: {"run_id": rid or f"{ago}{kind}{tier}", "completion_ts": now - int(ago * hour), "dungeon_type": kind, "dungeon_tier": tier}  # noqa: E731
    runs = [run(1), run(1), run(2, "catacombs", 0), run(4), run(6), run(23.9), run(24.1), run(90), {"run_id": "k", "completion_ts": now - hour, "type": "KUUDRA"}]
    daily = {"current_day_stamp": 20_000, "completed_runs_count": 3}

    r = dungeons.recent_runs({"dungeons": {"treasures": {"runs": runs}, "daily_runs": daily}}, now)
    assert r["source"] == "runs" and r["total"] == 5 and r["today"] == 3
    assert r["floors"] == [{"name": "M7", "runs": 4}, {"name": "入口", "runs": 1}] and r["last"] == now - hour
    assert r["reset"] == 20_001 * day  # UTC 0 点，北京时间 8:00

    # 记录读不到，或者比今日场次还少：改用今日场次
    for treasures in ({}, {"runs": [run(1)]}):
        r = dungeons.recent_runs({"dungeons": {"treasures": treasures, "daily_runs": daily}}, now)
        assert r["source"] == "daily" and r["total"] == 3
    old = dungeons.recent_runs({"dungeons": {"daily_runs": {**daily, "current_day_stamp": 19_999}}}, now)
    assert old["total"] == 0
    assert dungeons.recent_runs({"dungeons": {}}, now) is None and dungeons.recent_runs({}, now) is None


def test_sbxp_reads_scattered_sources():
    from app.services.skyblock import sbxp

    member = {
        "leveling": {"completed_tasks": [], "experience": 100},
        "foraging_core": {"whispers": {"forest": {"total": 600_000}, "desert": {"total": 12_500_000}}},
        "player_data": {"garden_chips": {"a": 1, "b": 11, "c": 20}},
        "glacite_player_data": {"corpses_looted": {"lapis": 300, "umber": 30, "tungsten": 30, "vanguard": 1}},
        "objectives": {"tutorial": ["dna_analysis_rewardskyblock_xp_1", "dna_analysis_rewardskyblock_xp_2"], "rift_a": {"status": "COMPLETE"}, "rift_b": {"status": "ACTIVE"}},
        "foraging": {"hina": {"tasks": {"tier_claimed": 4}}},
    }
    garden = {"commission_data": {"unique_npcs_served": 44, "total_completed": 131}, "garden_upgrades": {"GROWTH_SPEED": 4, "PLOT_LIMIT": 2, "MAX_OCCUPANCY": 1}}
    got = sbxp.earned(member, garden=garden)
    assert got["forest_whispers"] == 250 and got["desert_whispers"] == 620
    assert got["chips"] == 1 + 16 + 41 and got["sowdust"] == 31  # 0 + 6.55M + 25M
    assert got["corpses"] == 5 + 10 + 15 + 20 and got["dna"] == 30 and got["rift_guide"] == 3 and got["chapters"] == 50
    assert got["visitors"] == 3 * 6 + 3 * 8 and got["greenhouse"] == 30 and got["visitor_upgrades"] == 5
    assert got["taming"] == got["fossils"] == 0  # 有任务名单时，没有资料就是还没开始
    assert "taming" not in sbxp.earned({}) and "visitors" not in sbxp.earned(member)

    tasks = {t["key"]: t for c in sbxp.progress(member, garden=garden)["categories"] for t in c["tasks"]}
    assert {k for k, t in tasks.items() if t["earned"] is None} == {"museum", "seasoning", "mob_types", "ship", "hootie", "starlyn", "beacon", "skills", "collections", "minions", "catacombs", "classes", "bestiary", "hotm", "cotm", "powder", "attributes", "accessories", "pets", "fairy_souls", "hub_fishing", "powers", "timecharms", "anita", "hoppity"}
    assert tasks["chapters"]["least"] and not tasks["dna"]["least"]


# ---------- 游戏更新 ----------


def _catalogue(monkeypatch, change):
    """换成改过的经验资料。"""
    import copy

    from app.gamedata import load
    from app.services.skyblock import sbxp, sbxp_rules

    data = copy.deepcopy(load("sbxp"))
    change(data)
    fake = lambda name: data if name == "sbxp" else load(name)  # noqa: E731
    monkeypatch.setattr(sbxp, "load", fake)
    monkeypatch.setattr(sbxp_rules, "load", fake)


def test_gamedata_is_consistent():
    """写错 sbxp.json 时，这里会说明是哪一项。"""
    from app.services.skyblock import sbxp_rules

    assert sbxp_rules.check() == []


def test_check_reports_mistakes(monkeypatch):
    from app.services.skyblock import sbxp_rules

    def change(data):
        tasks = {t["key"]: t for c in data["categories"] for t in c["tasks"]}
        tasks["hotm"]["max"] = 1000  # 规则加起来是 1175
        tasks["pets"]["from"] = [{"calc": "count", "path": "a.b"}]
        tasks["ship"].pop("unread")
        tasks["composter"]["from"][0]["steps"] = "no_such_table"

    _catalogue(monkeypatch, change)
    found = "\n".join(sbxp_rules.check())
    assert all(w in found for w in ("hotm（山心） 的 max 是 1000，但规则加起来是 1175", "count 缺少 xp", "ship（钓鱼船） 没有 from", "no_such_table"))


def test_new_and_removed_tasks_need_only_data(monkeypatch):
    from app.services.skyblock import sbxp

    member = {
        "leveling": {"completed_tasks": ["COPPER_ESSENCE_SHINE_3", "COPPER_ESSENCE_SHINE_1", "ROCK_MILESTONE_1"], "experience": 1000},
        "stats": {"fish": 9999}, "accessory_bag_storage": {"highest_magical_power": 9000},
    }  # fmt: skip
    before = sbxp.gaps(member)
    assert {g["name"] for g in before} == {"COPPER_ESSENCE_SHINE_1", "COPPER_ESSENCE_SHINE_3", "accessories"}
    top = {t["key"]: t for c in sbxp.progress(member)["categories"] for t in c["tasks"]}["accessories"]
    assert top["earned"] == top["max"] == 9000  # 上限跟着玩家变大，不会显示 2184/2184

    def change(data):
        data["categories"].append({"key": "new", "name": "新类别", "en": "New", "aliases": ["new"], "icon": "PAPER", "tasks": [
            {"key": "essence_copper", "name": "Copper 商店", "max": 120, "how": "买加成", "from": [{"calc": "task", "prefix": "COPPER_ESSENCE_", "steps": "perk_tiers"}]},
            {"key": "fish", "name": "钓鱼", "max": 50, "how": "每 100 条 1", "capped": True, "zero_if": "leveling", "from": [{"calc": "count", "path": "stats.fish", "per": 100, "xp": 1}]},
        ]})  # fmt: skip
        for c in data["categories"]:
            c["tasks"] = [{**t, "retired": True} if t["key"] in ("rock", "dolphin") else t for t in c["tasks"] if t["key"] != "nucleus"]

    _catalogue(monkeypatch, change)
    tasks = {t["key"]: t for c in sbxp.progress(member)["categories"] for t in c["tasks"]}
    assert tasks["essence_copper"]["earned"] == 5 and tasks["fish"]["earned"] == 50 and "nucleus" not in tasks
    assert tasks["rock"]["max"] == tasks["rock"]["earned"] == 20 and "dolphin" not in tasks  # 移除的项目：拿到过才显示
    assert [g["name"] for g in sbxp.gaps(member)] == ["accessories"]
    assert sbxp.find_category("NEW") == "new" and sbxp.view(sbxp.progress(member), "new")["category"]["pct"] > 0


async def test_gaps_are_remembered_until_data_is_fixed(temp_db, monkeypatch):
    from app.services.skyblock import sbxp

    found = [{"kind": "id", "name": "COPPER_ESSENCE_SHINE_1"}, {"kind": "max", "name": "accessories", "have": 9000, "max": 2184}]
    await sbxp.remember_gaps([])
    assert await sbxp.known_gaps() == []
    await sbxp.remember_gaps(found)
    await sbxp.remember_gaps([{"kind": "max", "name": "accessories", "have": 8000, "max": 2184}])  # 比较小的不覆盖
    got = await sbxp.known_gaps()
    assert [g["name"] for g in got] == ["COPPER_ESSENCE_SHINE_1", "accessories"] and got[1]["have"] == 9000 and got[1]["title"] == "魔法力量"

    def change(data):
        tasks = {t["key"]: t for c in data["categories"] for t in c["tasks"]}
        tasks["accessories"]["max"] = 9000
        tasks["essence_gold"]["from"].append({"calc": "task", "prefix": "COPPER_ESSENCE_", "steps": "perk_tiers"})

    _catalogue(monkeypatch, change)
    assert await sbxp.known_gaps() == []


def test_update_guide_matches_the_code():
    """docs/游戏更新指南.md 提到的文件、名称和算法都要存在。"""
    import re
    from pathlib import Path

    from app.services.skyblock import sbxp, sbxp_rules

    root = Path(__file__).resolve().parents[1]
    text = (root / "docs" / "游戏更新指南.md").read_text(encoding="utf-8")
    mentioned = re.findall(r"`((?:app|tests|scripts|docs|frontend)/[^`]+?)`(?: 的 `(\w+)`)?", text)
    assert len(mentioned) > 40
    missing = [f"{path} {name}" for path, name in mentioned if not (root / path).exists() or (name and not re.search(rf"\b{name}\b", (root / path).read_text(encoding="utf-8")))]
    assert missing == []
    assert all(f"`{name}`" in text for name in {*sbxp_rules.CALCS, "task"})
    assert f"**{sbxp.version()}**" in text
    assert sbxp.version().count(".") >= 3  # 查询结果下方要写完整的版本号

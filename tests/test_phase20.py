"""phase20：集市时长和列表、拍卖行合并、宠物缺口、资源包、QQ 黑名单、合作存档以前的成员。"""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timedelta

import pytest
from PIL import Image
from test_phase13_sources import cofl  # noqa: F401
from test_phase18 import _group_event
from test_phase9_permissions_settings import admin_client  # noqa: F401

NOW = datetime(2026, 12, 28)


# ---------- 集市 ----------


def test_bazaar_find_and_names():
    from app.services.bazaar import lookup

    items = {"ENCHANTED_DIAMOND": {"name": "Enchanted Diamond", "tier": "UNCOMMON"}, "ENCHANTED_DIAMOND_BLOCK": {"name": "Enchanted Diamond Block", "tier": "RARE"}}
    products = [*items, "ENCHANTMENT_ULTIMATE_CHIMERA_1", "ENCHANTMENT_ULTIMATE_CHIMERA_5", "ENCHANTMENT_WITHER_HUNTER_0", "ESSENCE_WITHER"]
    volume = {"ENCHANTMENT_ULTIMATE_CHIMERA_1": 9, "ENCHANTMENT_ULTIMATE_CHIMERA_5": 2, "ENCHANTED_DIAMOND_BLOCK": 5}
    find = lambda q: lookup.find(q, products, items, lambda p: volume.get(p, 0))  # noqa: E731
    assert find("enchanted diamond").best == "ENCHANTED_DIAMOND" and find("enchanted diamond").others == ["ENCHANTED_DIAMOND_BLOCK"]
    assert find("chimera").best == "ENCHANTMENT_ULTIMATE_CHIMERA_1"  # 没写等级时用成交最多的
    assert find("chimera V").best == find("chimera 5").best == "ENCHANTMENT_ULTIMATE_CHIMERA_5"
    assert find("wither").best is None and set(find("wither").others) == {"ENCHANTMENT_WITHER_HUNTER_0", "ESSENCE_WITHER"}  # 好几个都像，全部列出
    assert find("no such thing") == lookup.Found() and find("") == lookup.Found()
    assert lookup.display_name("ENCHANTMENT_ULTIMATE_CHIMERA_5", {}) == "Chimera V" and lookup.rarity("ENCHANTED_DIAMOND", items) == "uncommon"


def test_time_span_words():
    from app.services.bazaar import lookup

    assert [lookup.parse_span(w) for w in ("1h", "7d", "1m", "1y", "3天")] == [(1, "1 小时"), (168, "7 天"), (720, "1 个月"), (8760, "1 年"), (72, "3 天")]
    assert lookup.parse_span("0d") is None and lookup.parse_span("chimera") is None
    assert lookup.take_span(["chimera", "7d"]) == (["chimera"], (168, "7 天")) and lookup.take_span(["7d"]) == (["7d"], None)


def test_average_and_volume_of_a_window():
    from app.services.bazaar import lookup

    days = [NOW + timedelta(days=i) for i in range(4)]
    assert lookup.rolling_mean(days, [1, 3, 5, 7], 24) == [1, 2, 4, 6]
    # 官方只给最近 7 天的总量：每天固定成交 10 个时，任何时长都要算对
    points = [{"at": NOW - timedelta(hours=h), "week": 70} for h in range(24 * 30, -1, -1)]
    for d in (1, 7, 10, 28):
        assert lookup.traded(points, "week", NOW - timedelta(days=d)) == pytest.approx(10 * d, rel=0.01)
    assert lookup.traded([], "week", NOW) is None and lookup.traded([{"at": NOW, "week": None}], "week", NOW - timedelta(days=1)) is None


async def test_window_falls_back_and_reports_real_length(monkeypatch):
    from app.core.timeutil import utcnow
    from app.services.bazaar import lookup

    monkeypatch.setattr(lookup.settings, "coflnet_enabled", False)
    now = utcnow()

    async def recorded(_product, _since):
        return [{"sampled_at": now - timedelta(hours=h), "buy_price": 110, "sell_price": 90, "buy_moving_week": 700, "sell_moving_week": 70} for h in (48, 24)]

    got = await lookup.window("X", 720, {"buy_price": 110, "sell_price": 90}, recorded)
    assert got["avg"] == 100 and not got["complete"] and got["hours"] == pytest.approx(48, abs=0.1)  # 只有两天的记录，就写两天
    assert (got["high"], got["low"], len(got["points"])) == (110, 90, 3)


# ---------- 拍卖行 ----------


def test_ahtrend_groups_hours_from_the_last_sale():
    from app.services.auction import _merge

    rows = [{"at": NOW + timedelta(hours=h), "min": 100 + h, "volume": 1} for h in range(13)]
    got = _merge(rows, 6)
    assert [g["min"] for g in got] == [100, 101, 107] and sum(g["volume"] for g in got) == 13 and got[-1]["at"] == rows[-1]["at"]


async def test_god_potion_searches_both_ids(cofl, monkeypatch):
    """游戏改版后有两个同名物品，只查旧编号会查不到。"""
    from app.services import coflnet
    from app.services.skyblock import items

    async def named(sync_if_empty=True):
        return {"GOD_POTION": {"name": "God Potion"}, "GOD_POTION_2": {"name": "God Potion"}, "HYPERION": {"name": "Hyperion"}}

    monkeypatch.setattr(items, "get_items_map", named)
    coflnet._listing_cache.clear_nowait()
    calls, responses = cofl
    responses["/auctions/active/filter"] = {"items": [{"uuid": "a", "itemName": "God Potion", "tag": "GOD_POTION_2", "startingBid": 5, "bin": True}], "totalCount": 1}
    tags = await coflnet.same_name_tags("GOD_POTION")
    rows, total = await coflnet.listings(tags, min_price=None, max_price=None, stars=None, enchant=None)
    assert tags == ["GOD_POTION", "GOD_POTION_2"] and total == 1 and rows[0]["price"] == 5 and calls[-1][1]["tags"] == "GOD_POTION,GOD_POTION_2"
    coflnet._listing_cache.clear_nowait()


async def test_auction_list_merges_and_pages(temp_db):
    from app.bot.commands import market

    same = {"item_name": "Heroic Hyperion", "price": 5, "remaining_seconds": 90}
    rows = market._merge([same, {**same, "remaining_seconds": 30}, {**same, "price": 6}])
    assert [(r["price"], r["same"]) for r in rows] == [(5, 2), (6, 1)]
    page = await market._paged([{"n": i} for i in range(450)], 99, "ah", "hyperion")
    assert (page["pages"], page["count"], len(page["rows"]), page["rows"][0]["index"], page["next"]) == (10, 200, 20, 181, "")
    assert (await market._paged([{}] * 21, 1, "ah", "hyperion"))["next"] == "/ah hyperion p2"


# ---------- 卡片 ----------


def test_pet_gaps():
    from app.services.skyblock.format import _pet_gaps

    missing, upgrades = _pet_gaps([{"type": "ENDER_DRAGON", "tier": "EPIC"}, {"type": "ENDER_DRAGON", "tier": "COMMON"}, {"type": "GOLDEN_DRAGON", "tier": "LEGENDARY"}])
    assert [(u["from"], u["to"]) for u in upgrades if u["name"] == "Ender Dragon"] == [("epic", "legendary")]
    names = {m["name"] for m in missing}
    assert "Golden Dragon" not in names | {u["name"] for u in upgrades} and "Ender Dragon" not in names and len(names) > 50


def test_compressed_cards_keep_small_colored_text():
    from app.renderer.engine import _shrink

    img = Image.radial_gradient("L").resize((400, 400)).convert("RGB")
    img.paste((255, 85, 255), (0, 0, 12, 8))
    r, g, b = _shrink(img).convert("RGB").getpixel((5, 4))
    assert r > 240 and g < 110 and b > 240  # 粉色不能变成灰色


# ---------- 资源包 ----------


def _png(color, size=(16, 16)) -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", size, color).save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def packs(tmp_path, monkeypatch):
    from app.renderer import pack

    monkeypatch.setattr(pack, "DIR", tmp_path / "packs")
    monkeypatch.setattr(pack, "_index", {})
    monkeypatch.setattr(pack, "_stamp", None)
    monkeypatch.setattr(pack, "_checked", 0.0)
    return pack


def _zip(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


def test_resource_pack_formats(packs):
    data = _zip({
        "assets/x/textures/item/hyperion.png": _png("red"), "assets/x/textures/gui/menu.png": _png("red"),
        "assets/minecraft/optifine/cit/bow/term.properties": b"type=item\nitems=bow\ntexture=./pics/t1\ncomponents.custom_data.id=TERMINATOR\n",
        "assets/minecraft/optifine/cit/bow/pics/t1.png": _png("blue", (16, 48)),
        "assets/minecraft/mcpatcher/cit/a.properties": b"nbt.ExtraAttributes.id=regex:^(WHEAT|INK_SACK:3)$\n", "assets/minecraft/mcpatcher/cit/a.png": _png("green"),
        "assets/minecraft/optifine/cit/evil.properties": b"texture=../../../../../../secret\nnbt.ExtraAttributes.id=EVIL\n",
    })  # fmt: skip
    assert packs.upload(0, data[:100]) == 100 and packs.upload(1, data[100:]) == len(data)
    assert packs.finish(len(data)) >= 4
    assert packs.refresh() and packs.active() and not packs.refresh()
    assert packs.image("HYPERION").getpixel((0, 0)) == (255, 0, 0, 255)
    assert packs.image("TERMINATOR").size == (16, 16)  # 动画只取第一格
    assert packs.image("WHEAT") and packs.image("INK_SACK:3") and packs.image("EVIL") is None and packs.image("MENU") is None
    assert packs.remove() and packs.refresh() and not packs.active()


def test_bad_resource_packs_keep_the_old_one(packs):
    good = _zip({"assets/x/textures/item/hyperion.png": _png("red")})
    packs.upload(0, good)
    packs.finish(len(good))
    for data, size in ((b"not a zip", 9), (_zip({"pack.mcmeta": b"{}"}), None), (good, 5)):
        packs.upload(0, data)
        with pytest.raises(ValueError):
            packs.finish(size or len(data))
    with pytest.raises(ValueError):
        packs.upload(3, b"x")  # 没有第一段
    packs.refresh()
    assert packs.image("HYPERION") is not None and [p.name for p in packs.DIR.iterdir()] == ["pack.zip"]


async def test_pack_upload_api(admin_client, packs):
    data = _zip({"assets/x/textures/item/hyperion.png": _png("red")})
    assert (await admin_client.post("/api/admin/cards/pack?part=0", content=data)).json() == {"size": len(data)}
    assert (await admin_client.post(f"/api/admin/cards/pack/finish?size={len(data)}")).json() == {"items": 1}
    assert (await admin_client.get("/api/admin/cards")).json()["pack"] == {"names": ["pack.zip"], "items": 1}
    assert (await admin_client.post("/api/admin/cards/pack?part=0", content=b"")).status_code == 413
    assert (await admin_client.delete("/api/admin/cards/pack")).json() == {"removed": True}


async def test_icons_prefer_own_pack_then_furfsky_then_official(packs, tmp_path, monkeypatch):
    import asyncio

    from app.core.cache import TTLCache
    from app.renderer import assets

    asked, ready = [], asyncio.Event()

    async def texture(item):
        asked.append((item, assets._style()))
        await ready.wait()
        return Image.new("RGBA", (16, 16), "blue") if item == "TERMINATOR" else None

    async def cofl_icon(item):
        return Image.new("RGBA", (16, 16), "green")

    monkeypatch.setattr(assets, "_DIR", tmp_path / "icons")
    monkeypatch.setattr(assets, "_texture", texture)
    monkeypatch.setattr(assets, "_cofl", cofl_icon)
    monkeypatch.setattr(assets.settings, "card_item_icons", True)
    for name, value in (("_paused_until", 0.0), ("_failures", 0), ("_jobs", {}), ("_upgrades", {}), ("_upgrade_gate", asyncio.Semaphore(6)), ("_packs_down_until", 0.0), ("_WAIT_PACKS", 0.2)):
        monkeypatch.setattr(assets, name, value)
    for name in ("_memory", "_styled", "_plain", "_missing"):
        monkeypatch.setattr(assets, name, TTLCache(maxsize=16, default_ttl=60))
    color = lambda img: img.getpixel((0, 0))[:3]  # noqa: E731
    first = await assets.icons({"TERMINATOR", "HYPERION", "PET_BEE"})
    assert {color(i) for i in first.values()} == {(0, 128, 0)}  # 等不到资源包的图时先用原来的
    assert assets._packs_down_until > 0
    ready.set()
    await asyncio.gather(*assets._upgrades.values())
    second = await assets.icons({"TERMINATOR", "HYPERION"})
    assert color(second["TERMINATOR"]) == (0, 0, 255) and color(second["HYPERION"]) == (0, 128, 0)
    assert sorted(asked) == [("HYPERION", "furfsky"), ("TERMINATOR", "furfsky")]  # 没有的不会一直重试；宠物不问

    assert color((await assets.icons({"STARRED_TERMINATOR"}))["STARRED_TERMINATOR"]) == (0, 0, 255) and len(asked) == 2  # 带星的用同一张
    monkeypatch.setattr(assets, "_packs_down_until", 0.0)
    assets._styled.clear()
    assets._path("TERMINATOR", "furfsky").unlink()
    assert color((await assets.icons({"TERMINATOR"}))["TERMINATOR"]) == (0, 0, 255)  # 来得及时第一次就用资源包的

    data = _zip({"assets/x/textures/item/hyperion.png": _png("red")})
    packs.upload(0, data)
    packs.finish(len(data))
    own = await assets.icons({"TERMINATOR", "HYPERION"})
    await asyncio.gather(*assets._upgrades.values())
    assert color(own["HYPERION"]) == (255, 0, 0) and asked[-1] == ("TERMINATOR", "hypixel")  # 自己的包没有时用官方的


# ---------- QQ 黑名单 ----------


@pytest.fixture
async def blacklist(temp_db, monkeypatch):
    from app.bot.core import Ignored

    from app.bot.handlers import access
    from app.services import permissions

    for key, value in (("superusers", "9"), ("group_access_mode", "open"), ("blacklist_notify", True)):
        monkeypatch.setattr(permissions.settings, key, value, raising=False)
    monkeypatch.setattr(access, "_noticed", {})
    sent = []

    async def send(event_id, target_type, target_id, content, **_):
        sent.append((target_type, target_id, content))
        return True

    monkeypatch.setattr(access.notifier, "send", send)
    await permissions.invalidate_cache()

    async def heard(text: str, qq: int = 5) -> bool:
        try:
            await access.guard(_group_event(text, qq=qq))
            return True
        except Ignored:
            return False

    yield heard, sent
    await permissions.invalidate_cache()


async def test_blacklisted_qq_is_ignored_and_reported(blacklist, monkeypatch):
    from app.bot.handlers import access
    from app.services import permissions

    heard, sent = blacklist
    assert await heard("/sb") and await permissions.set_banned("5", True) and not await permissions.set_banned("5", True)
    assert not await heard("大家好") and not await heard("/没有这个指令") and sent == []  # 普通聊天不提醒
    assert not await heard("/sb steve") and [s[:2] for s in sent] == [("private", "9")]
    assert "/sb steve" in sent[0][2] and "（5）" in sent[0][2] and "777" in sent[0][2]
    assert not await heard("/nw") and len(sent) == 1  # 10 分钟内只提醒一次
    access._noticed.clear()
    monkeypatch.setattr(access.settings, "blacklist_notify", False)
    assert not await heard("/sb") and len(sent) == 1  # 关掉提醒以后仍然不理他

    async def broken(_event):
        raise RuntimeError

    monkeypatch.setattr(access, "_report_banned", broken)
    assert not await heard("/sb")  # 提醒出错时也不能用
    assert await permissions.set_banned("5", False) and await heard("/sb")
    with pytest.raises(ValueError):
        await permissions.set_banned("9", True)


async def test_qqadmin_ban(blacklist):
    from app.bot.commands.admin_ops import _do_ban
    from app.services import app_settings, permissions

    assert "已将 12345 加入黑名单" in await _do_ban(["add", "12345"], "8") and await permissions.is_banned("12345")
    assert "12345" in await _do_ban([], "8") and "已经在" in await _do_ban(["add", "12345"], "8")
    assert "移出黑名单" in await _do_ban(["del", "12345"], "8") and not await permissions.is_banned("12345")
    assert "用法" in await _do_ban(["add", "abc"], "8")
    assert "已关闭" not in await _do_ban(["notify", "off"], "8") and app_settings.settings.blacklist_notify  # 只有超级管理员能改
    assert "已关闭" in await _do_ban(["notify", "off"], "9") and not app_settings.settings.blacklist_notify


# ---------- 合作存档 ----------


def test_coop_only_counts_current_members():
    from app.services.networth import PriceProvider, compute_coop
    from app.services.skyblock import format as fmt
    from app.services.skyblock.player import find_profile, parse_member_summary

    a, b, c, d = ("a" * 32, "b" * 32, "c" * 32, "d" * 32)
    money = lambda n, **profile: {"currencies": {"coin_purse": n}, "inventory": {}, "profile": profile}  # noqa: E731
    old = {"profile_id": "p1", "cute_name": "Mango", "selected": True, "members": {
        a: money(10), b: money(20, coop_invitation={"confirmed": True}), c: money(400, deletion_notice={"timestamp": 1786665600000}), d: money(0, coop_invitation={"confirmed": False}),
    }}  # fmt: skip
    new = {"profile_id": "p2", "cute_name": "Kiwi", "members": {c: money(5)}}
    pricer = PriceProvider({}, {}, {}, market_prices={})
    now = compute_coop(old, pricer)
    assert {m["uuid"] for m in now["members"]} == {a, b} and now["coop_total"] == 30
    past = fmt.coop_history_ctx(compute_coop(old, pricer, former=True, member_names={c: "XiaoMai"}), "Steve")
    assert [(m["index"], m["name"], m["left"], m["total"]) for m in past["members"]] == [(1, "XiaoMai", "2026-08-14 08:00:00 退出", 400), (2, "dddddddd…", "收到邀请，没有加入", 0)]
    assert find_profile([old, new], c)[0] is new and find_profile([old, new], a)[0] is old  # 已经退出的存档不当成正在玩的
    assert find_profile([old, new], c, "mango")[0] is old
    assert parse_member_summary(old, a)["members_count"] == 2


def test_overview_shows_museum_and_factions():
    from app.services.skyblock import format as fmt
    from app.services.skyblock import sbxp

    assert sbxp.museum_level(None) is None and sbxp.museum_level([]) == {"level": 0, "donated": 0, "xp": 0}
    side = fmt._crimson({"faction": "barbarians", "mages_reputation": -20.0, "barbarians_reputation": 7000.0, "dojo": None})
    assert (side["faction"], side["mages_title"], side["barbarians_title"]) == ("野蛮人", "", "尊敬 Honored")
    assert fmt._crimson({"faction": None, "mages_reputation": None, "barbarians_reputation": None}) is None

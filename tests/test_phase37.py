"""phase 37：物品栏、末影箱、背包、日历作物、宠物糖果和不公开的指令。"""

from __future__ import annotations

import base64
import gzip
import io
from datetime import datetime, timezone

from nbt import nbt

from app.renderer import cards
from app.services import command_registry as cr
from app.services import output_system as out
from app.services.skyblock import calendar, storage
from app.services.skyblock.nbt import parse_container_items, parse_slots

NOW = datetime(2026, 12, 28, 9, 20, 26, tzinfo=timezone.utc)


def _pack(slots: list[tuple[str, str, int] | None]) -> dict[str, str]:
    """[(物品编号, 稀有度, 数量) 或 None] → 存档里的格式。"""
    file = nbt.NBTFile()
    box = nbt.TAG_List(name="i", type=nbt.TAG_Compound)
    for s in slots:
        one = nbt.TAG_Compound()
        if s:
            one.tags.append(nbt.TAG_Byte(name="Count", value=s[2]))
            tag, extra, show = nbt.TAG_Compound(name="tag"), nbt.TAG_Compound(name="ExtraAttributes"), nbt.TAG_Compound(name="display")
            extra.tags.append(nbt.TAG_String(name="id", value=s[0]))
            lore = nbt.TAG_List(name="Lore", type=nbt.TAG_String)
            lore.tags.append(nbt.TAG_String(value=f"§a§l{s[1]}"))
            show.tags += [lore, nbt.TAG_String(name="Name", value=f"§a{s[0].title()}")]
            tag.tags += [extra, show]
            one.tags.append(tag)
        box.tags.append(one)
    file.tags.append(box)
    raw = io.BytesIO()
    file.write_file(buffer=raw)
    return {"data": base64.b64encode(gzip.compress(raw.getvalue())).decode()}


def _member() -> dict:
    inv = [("HYPERION", "LEGENDARY", 1), None, ("COAL", "COMMON", 64)] + [None] * 7 + [("BONE", "RARE", 2)] + [None] * 25
    return {
        "inventory": {
            "inv_contents": _pack(inv), "inv_armor": _pack([("BOOTS", "EPIC", 1), None, None, ("HELMET", "EPIC", 1)]), "equipment_contents": _pack([None, ("CLOAK", "RARE", 1), None, None]),
            "ender_chest_contents": _pack([None] * 45 + [("BONE", "RARE", 2)] + [None] * 44),
            "backpack_contents": {"0": _pack([("COAL", "COMMON", 1)] * 9), "10": _pack([None] * 36)}, "backpack_icons": {"0": _pack([("SMALL_BACKPACK", "UNCOMMON", 1)])},
        },
        "accessory_bag_storage": {"selected_power": "bloody", "highest_magical_power": 900}, "fairy_soul": {"fairy_exchanges": 8},
    }  # fmt: skip


def test_slots_keep_their_position():
    data = _pack([None, ("COAL", "COMMON", 64), None])["data"]
    assert [i and (i["item_id"], i["count"]) for i in parse_slots(data)] == [None, ("COAL", 64), None]
    assert [i["item_id"] for i in parse_container_items(data)] == ["COAL"] and parse_slots(None) == [] and parse_slots("???") == []


def test_inventory_reads_every_part():
    c = storage.inventory_ctx(_member(), None)
    assert c["readable"] and c["power"] == {"name": "Bloody", "icon": "BEATING_HEART"} and c["magical_power"] == 900
    assert c["backpacks"] == {"unlocked": 11, "max": 18, "used": 2}  # 兑换 8 次只有 6 个，但第 11 个正在使用
    assert c["ender"] == {"pages": 2, "max": 9, "slots": 90}
    assert [a["item"] and a["item"]["icon"] for a in c["armor"]] == ["HELMET", None, None, "BOOTS"] and [a["item"] and a["item"]["rarity"] for a in c["equipment"]] == [None, "rare", None, None]
    assert len(c["hotbar"]) == 9 and len(c["items"]) == 27 and c["hotbar"][2]["count"] == 64 and c["items"][1]["icon"] == "BONE"
    closed = storage.inventory_ctx({}, None)
    assert not closed["readable"] and closed["ender"] is None and closed["backpacks"]["unlocked"] == 1


def test_ender_chest_and_backpacks_by_number():
    m = _member()
    second = storage.ender_ctx(m, 2)
    assert second["found"] and second["items"][0]["icon"] == "BONE" and second["after"] is None and [b["used"] for b in second["boxes"]] == [0, 1]
    assert not storage.ender_ctx(m, 9)["found"] and not storage.ender_ctx({}, None)["readable"]
    first, last, gap = storage.backpack_ctx(m, None), storage.backpack_ctx(m, 11), storage.backpack_ctx(m, 5)
    assert (first["number"], first["after"], first["name"], len(first["items"])) == (1, 11, "Small Backpack", 9)
    assert last["found"] and last["after"] is None and not gap["found"] and gap["after"] == 11


def test_storage_cards_and_text_with_nothing_in_them():
    base = {k: v for k, v in out.sample_context("inventory.result").items() if k in ("player", "profile_name", "mode", "sb_level", "sb_progress", "emblem", "data_time")}
    for member in ({}, _member()):
        inv = {**base, **storage.inventory_ctx(member, None), "cmd": {"enderchest": "ec", "backpack": "bp", "invview": "invview"}}
        boxes = [("inventory.result", inv)] + [(f"{k}.result", {**base, **f(member, n), "next": "", "view": "x"}) for k, f in (("enderchest", storage.ender_ctx), ("backpack", storage.backpack_ctx)) for n in (None, 7)]
        for key, ctx in boxes:
            assert cards.render(key, ctx).startswith(b"\x89PNG")
            text = out.render_default(key, **ctx)
            assert ("无法读取" in text or "没有背包资料" in text) is (not member)


def test_pet_candy_total_and_badge():
    from app.services.skyblock.format import pet_ctx
    from app.services.skyblock.player import parse_member_summary

    pets = [{"type": "SHEEP", "tier": "EPIC", "exp": 100, "candyUsed": 3, "active": True}, {"type": "WOLF", "tier": "RARE", "exp": 1, "candyUsed": 10}, {"type": "BAT", "tier": "RARE", "exp": 0}]
    s = parse_member_summary({"profile_id": "p", "cute_name": "Mango", "members": {"u": {"pets_data": {"pets": pets}}}}, "u")
    c = pet_ctx({"selected": s, "uuid": "u", "profiles": []}, "Steve")
    assert (c["candy_total"], c["candy_pets"], c["active"]["candy"]) == (13, 2, 3) and c["active"]["xp_to_next"] > 0
    assert cards._pet_row(c["active"])["badge"] == "3/10" and [cards._pet_row(p)["badge"] for p in c["pets"] if p["name"] == "Bat"] == [""]


def test_calendar_lists_contest_crops():
    plan = calendar.Plan({1_798_449_300: ["Wheat", "Melon", "Cactus"]}, None, {1_798_452_900: {"crops": ["Potato"], "predicted": True}})
    v = calendar.calendar_view(NOW, None, plan)
    day, after = v["days"][16], v["days"][19]
    assert [x["name"] for x in day["crops"]] == ["Wheat", "Melon", "Cactus"] and not day["contest_over"] and not day["predicted"]
    assert after["predicted"] and v["link"] == calendar.ELITE_LINK and v["days"][13]["contest_over"] and not v["days"][15]["crops"]
    assert calendar.calendar_view(NOW, None)["link"] == ""


def test_year_line_shows_month_day_and_clock():
    v = calendar.events_view(NOW, None)
    assert v["date_text"] == "Early Autumn 17 06:31"
    card = cards.build("events.result", {**v, "cmd": {"events": "events", "fc": "fc"}})
    assert card.sub == "" and card.sections[0].blocks[0].title.startswith("第 534 年")
    for pct in (0.0, 100.0):
        assert cards.render("events.result", {**v, "pct": pct, "cmd": {"events": "events", "fc": "fc"}}).startswith(b"\x89PNG")


async def test_private_commands_only_show_for_superusers(temp_db, monkeypatch):
    from types import SimpleNamespace

    from app.bot.commands import help as page
    from app.services import portal

    assert "'watch'" not in str(site := await portal.public_commands()) and "'inventory'" in str(site)
    seen: list[set[str]] = []

    async def reply(_cmd, _key, ctx, **_):
        seen.append({w for w in ("/watch", "/coopbankhistory", "/inventory") if w in str(ctx)})

    async def yes(*_a, **_k):
        return True

    monkeypatch.setattr(page, "reply", reply)
    for name in ("access_allowed", "is_admin", "feature_allowed"):
        monkeypatch.setattr(page.permissions, name, yes)
    event = SimpleNamespace(get_user_id=lambda: "1", group_id=None)
    for boss in (False, True):
        monkeypatch.setattr(page.permissions, "is_superuser", lambda _qq, boss=boss: boss)
        await page.handle_help(None, event, SimpleNamespace(extract_plain_text=lambda: ""))
    hidden = {"/watch", "/coopbankhistory"}
    assert not hidden & seen[0] and hidden <= seen[1] and "/inventory" in seen[0]
    assert (await cr.route_text("/coopbankhistory Steve"))["kind"] == "pass" and (await cr.route_text("/watch Steve"))["kind"] != "block"


# ---------- 单件物品的说明 ----------


def test_pet_level_stops_at_the_last_level():
    """升到满级要 max_level - 1 次；龙的总数和 NEU 2026-08-09 的更新一致。"""
    from app.services.skyblock import leveling as lv

    last, full = lv.pet_level("SHEEP", "legendary", 25_353_229), lv.pet_level("SHEEP", "legendary", 25_353_230)
    assert (last["level"], last["xp_to_next"], last["maxed"], last["xp_max"]) == (99, 1, False, 25_353_230)
    assert (full["level"], full["xp_to_next"], full["maxed"]) == (100, 0, True)
    assert lv.pet_level("GOLDEN_DRAGON", "legendary", 0)["xp_max"] == 214_023_230
    assert lv.pet_level("BINGO", "legendary", 0)["xp_max"] == lv.pet_level("SHEEP", "common", 0)["xp_max"]


def test_slot_numbers():
    at = storage.slot_index
    assert [at("inv", w) for w in ("1", "27", "a", "I")] == [9, 35, 0, 8] and [at("ec", w) for w in ("1", "45")] == [0, 44]
    assert [at("inv", w) for w in ("0", "28", "j", "", "²")] == [None] * 5 and [at("bp", w) for w in ("46", "a", "0")] == [None] * 3


def test_lore_is_kept_for_the_slots_on_the_card():
    m = _member()
    inv, ender, pack = storage.pack_lore(m, "inv"), storage.pack_lore(m, "ec", 2), storage.pack_lore(m, "bp", 1)
    assert storage.item_at(inv, 0)["lore"] == ["§aHyperion", "§a§lLEGENDARY"] and storage.item_at(inv, 1) is None and storage.item_at(inv, 10)["icon"] == "BONE"
    assert storage.item_at(ender, 0)["icon"] == "BONE" and storage.item_at(pack, 8)["icon"] == "COAL" and storage.item_at(pack, 44) is None
    assert "lore" not in parse_slots(m["inventory"]["inv_contents"]["data"])[0]


def test_tooltip_uses_game_colors_and_icons():
    from PIL import Image

    from app.renderer import engine as e

    assert e._codes("§a§lA§7b§r c") == [("A", (85, 255, 85), "l"), ("b", (170, 170, 170), ""), (" c", (255, 255, 255), "")]
    tip = e.Tooltip(["§dName \ue003", "", "§8§o斜体§r §m--§r §ka", "§c✪"], "divine", "Steve，物品栏 1")
    assert tip.needs() == {"TOOLTIP_SUPREME", "GLYPHS_STATS"}
    plain = tip.image(e.Assets(), "")
    icons = {"TOOLTIP_SUPREME": Image.new("RGBA", (100, 100), (1, 2, 3, 255)), "GLYPHS_STATS": Image.new("RGBA", (56, 42), (255, 255, 255, 255))}
    full = tip.image(e.Assets(icons=icons), "")
    assert full.getpixel((full.width // 2, 2)) == (1, 2, 3) and full.size[1] == plain.size[1]
    assert "\ue003" not in out.render_default("itemview.result", name="x", lore=["§dName \ue003 x"], player="a", place="b") and "§" not in out.render_default("itemview.result", name="x", lore=["§dName"], player="a", place="b")


async def test_interface_textures_come_from_the_official_pack(monkeypatch):
    import io as _io
    from types import SimpleNamespace

    from PIL import Image

    from app.renderer import assets

    asked = []

    async def request(_client, _method, url, **_k):
        asked.append(url.partition("/textures/gui/")[2])
        raw = _io.BytesIO()
        Image.new("RGBA", (100, 100), (9, 9, 9, 255)).save(raw, "PNG")
        return SimpleNamespace(status_code=200, content=raw.getvalue())

    monkeypatch.setattr(assets._packs, "request", request)
    monkeypatch.setattr(assets.http_manager, "_client", object(), raising=False)
    monkeypatch.setattr(type(assets.http_manager), "client", property(lambda _s: None), raising=False)
    img, own = await assets._find("TOOLTIP_EPIC")
    assert own and img.size == (100, 100) and sorted(asked) == ["sprites/tooltip/epic_background.png", "sprites/tooltip/epic_frame.png"]
    assert (await assets._find("GLYPHS_STATS"))[1] and asked[-1] == "stats.png" and {"TOOLTIP_COMMON", "GLYPHS_ICONS"} <= set(assets.common())


def test_a_quoted_box_never_falls_back_to_another_player(monkeypatch):
    from types import SimpleNamespace

    from app.bot import query

    def event(user, quoted=None):
        return SimpleNamespace(group_id=1, get_user_id=lambda: user, reply_id=str(quoted or ""))

    monkeypatch.setattr(query, "_lists", type(query._lists)(maxsize=9, default_ttl=60))
    token = query.current_event.set(event("5"))
    try:
        query._remember({"player": "A"}, {"message_id": 7}, "inv")
    finally:
        query.current_event.reset(token)
    assert query.last_box(event("5"), "inv") == {"player": "A"} == query.last_box(event("6", 7), "inv")
    assert query.last_box(event("5", 8), "inv") is None and query.last_box(event("5"), "ec") is None and query.last_list(event("5")) is None


async def test_box_queries_carry_what_the_view_commands_need(temp_db, monkeypatch):
    from app.bot.commands import skyblock_extra as cmd
    from app.bot.query import Query

    async def summary(_uuid, _profile):
        return {"member": _member(), "selected": {}, "uuid": "u"}

    monkeypatch.setattr(cmd.sb_player, "query_player_summary", summary)
    monkeypatch.setattr(cmd.fmt, "base_ctx", lambda _r, player: {"player": player})
    for load, word, kind, number, index, icon in ((cmd._boxes("enderchest", "ec", storage.ender_ctx), "2", "ec", 2, 0, "BONE"), (cmd._boxes("backpack", "bp", storage.backpack_ctx), None, "bp", 1, 8, "COAL"), (cmd._inventory, None, "inv", 0, 2, "COAL")):
        _, ctx = await load(Query("u", "Steve", option=word))
        got, seen = ctx["box"]
        assert (got, seen["player"], seen["number"]) == (kind, "Steve", number) and storage.item_at(seen["slots"], index)["icon"] == icon
    _, closed = await cmd._boxes("backpack", "bp", storage.backpack_ctx)(Query("u", "Steve", option="5"))
    assert "box" not in closed and closed["view"] == "bpview"

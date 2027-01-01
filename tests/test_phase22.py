"""phase22：披风的备用目录、游戏简写、卡片排版、市长推送的能力说明、用词。"""

from __future__ import annotations

import json
import re

import pytest
from PIL import Image

U = "8f3a1c52-6d0e-4b7a-9c41-2e5f7a90b6d8"


async def test_worn_cape_has_a_name_when_every_site_is_down(temp_db, monkeypatch):
    from app.core.http_client import http_manager
    from app.gamedata import load
    from app.services.minecraft import player

    async def down(*_a, **_k):
        raise RuntimeError("down")

    async def wearing():
        return next(c for c in load("capes")["capes"] if c["name"] == "Cherry Blossom")["urls"][0]

    async def nothing():
        return ""

    await http_manager.start()
    for api in (player._capes_api, player._laby_api, player._crafty_api):
        monkeypatch.setattr(api, "request", down)
    found, complete = await player.get_capes(U, wearing())
    assert not complete and [(c["name"], c["active"]) for c in found] == [("Cherry Blossom", True)]
    assert await player.get_capes(U, nothing()) == ([], False)
    await http_manager.close()


def _mc(**over):
    from app.renderer import cards
    from app.services.output_system import sample_context

    card = cards.build("mc.result", {**sample_context("mc.result"), "figure": None, **over})
    account = next(s for s in card.sections if s.title == "账号")
    return {i[0]: i[1] for i in account.blocks[0].items}


def test_mc_card_wording():
    stats = _mc()
    assert stats["曾用名"] == "6 个" and stats["UUID"] == U and stats["使用中的披风"] == "Migrator"
    stats = _mc(history=[], name_count=1, history_known=True, capes=[], capes_note="")
    assert stats["曾用名"] == "无" and stats["官方披风"] == "无"
    stats = _mc(history=[], name_count=1, history_known=False, capes=[], capes_note="部分披风数据查询失败")
    assert stats["曾用名"] == "查询失败" and stats["官方披风"] == "查询失败"


async def test_game_words(temp_db):
    from app.services import command_registry as cr
    from app.services.hypixel import stats

    async def text(raw):
        return (await cr.route_text(raw, await cr.get_commands(force=True))).get("text")

    for word, key in (("wl", "warlords"), ("bsg", "blitz"), ("sh", "smash"), ("suhc", "speeduhc"), ("pb", "paintball"), ("ab", "arena"), ("vz", "vampirez"), ("cw", "crazywalls"), ("ww", "woolgames"), ("cvc", "copsandcrims"), ("tkr", "turbokart")):
        assert next(g["key"] for g in stats.games() if word in g["aliases"]) == key
    assert await text("/warlords Steve") == "/wl Steve"  # 旧的写法还能用
    assert (await text("/sc Steve")).startswith("/skycrypt")  # 和 SkyCrypt 撞名，留给 SkyCrypt


def test_every_game_card_with_data():
    from app.renderer import cards
    from app.services.hypixel import stats
    from app.services.output_system.samples import game_raw

    for game in stats.games():
        ctx = stats.game_ctx(game_raw(game), game["key"], "Steve")
        card = cards.build("stats.result", ctx)
        cards.draw(card)
        halves = [s for s in card.sections if s.half]
        assert len(halves) % 2 == 0, game["key"]
        for a, b in zip(halves[::2], halves[1::2]):  # 同一排的两个面板一样高
            assert a.blocks[0].measure(560) == b.blocks[0].measure(560), (game["key"], a.title)
        titles = [s.title for s in card.sections]
        assert all(g["title"] in titles for g in ctx["groups"])


def test_head_has_no_shadow():
    from app.renderer import skin

    tex = Image.new("RGBA", (64, 64))
    tex.paste((200, 160, 140, 255), (8, 8, 16, 16))
    tex.paste((20, 200, 20, 255), (40, 8, 48, 11))  # 只有上面三行是帽子
    assert {c for _, c in skin.face(tex, 256).getcolors()} == {(0, 0, 0, 0), (200, 160, 140, 255), (20, 200, 20, 255)}


async def test_pose_sides():
    from app.renderer import skin

    tex = Image.new("RGBA", (64, 64), (90, 90, 200, 255))
    one, two = await skin.pose(tex, height=200), await skin.pose(tex, back=True, height=200)
    assert two.width == one.width * 2 and one.height == two.height == 200


async def test_mayor_push_explains_perks(temp_db):
    from app.services import output_system as out

    ctx = {"mayor_name": "Aatrox", "candidates": [], "perks": [{"name": "Pathfinder", "description": "Gain +20 Magic Find."}], "minister": {"name": "Finnegan", "perk_name": "Grand Feast", "perk_description": "Lasts a full year."}}
    text = await out.render("mayor.push", **{**out.sample_context("mayor.push"), **ctx})
    assert "Gain +20 Magic Find." in text and "Finnegan" in text and "Lasts a full year." in text


_CASUAL = re.compile("读不到|没公开|还没有|没改过|想看|看详细|要查谁|带横线|用的是|不用再|就能|就是|放不下|发不出|太多了|厉害")


@pytest.mark.parametrize("source", ["templates", "commands", "guide"])
def test_wording_is_neutral(source):
    from app.gamedata import load
    from app.services.command_registry import defaults_admin, defaults_core, defaults_market
    from app.services.output_system import DEF_MAP

    if source == "templates":
        texts = {k: d["default"] for k, d in DEF_MAP.items()}
    elif source == "commands":
        texts = {c["key"]: json.dumps(c, ensure_ascii=False) for m in (defaults_core, defaults_market, defaults_admin) for c in m.COMMANDS}
    else:
        texts = {"sbxp": json.dumps({k: v for k, v in load("sbxp").items() if not k.startswith("_")}, ensure_ascii=False)}
    found = {k: _CASUAL.findall(t) for k, t in texts.items() if _CASUAL.search(t)}
    assert not found


def test_cape_records_are_explained():
    """没有记录不等于没有披风，图片和文字都要说明。"""
    from app.renderer import cards
    from app.services import output_system as out

    ctx = out.sample_context("mc.result")
    for shown in (cards.build("mc.result", ctx).footer, out.render_default("mc.result", **ctx)):
        assert "玩家佩戴过，且佩戴时被网站查询到" in shown

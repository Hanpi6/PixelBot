"""Phase 16：图片卡片、真实 ID、绑定后免输入、拆分后的指令、精简推送。"""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from app.bot.core import ActionFailed, Message
from app.bot.core import Finished
from PIL import Image

UUID = "8f3a1c526d0e4b7a9c412e5f7a90b6d8"
OTHER = "a" * 32
NAMES = {"steve": (UUID, "Steve"), "xiaomai": (OTHER, "XiaoMai"), "apple": ("b" * 32, "Apple")}


@pytest.fixture
def mojang(monkeypatch):
    from app.core.exceptions import APINotFoundError
    from app.services.minecraft import player as mc

    async def to_uuid(name):
        if name.lower() not in NAMES:
            raise APINotFoundError(f"玩家不存在：{name}")
        return NAMES[name.lower()][0]

    async def to_name(uuid):
        return next((n for u, n in NAMES.values() if u == uuid), None)

    monkeypatch.setattr(mc, "name_to_uuid", to_uuid)
    monkeypatch.setattr(mc, "uuid_to_name", to_name)


def event(qq="10001"):
    return SimpleNamespace(get_user_id=lambda: qq, user_id=int(qq))


# ---------- 卡片 ----------


def test_every_card_renders_with_sample_data():
    from app.renderer import cards
    from app.services import output_system as out

    for key in cards.CARDS:
        assert key in out.DEF_MAP, f"{key} 没有对应的文字模板"
        img = Image.open(io.BytesIO(cards.render(key, out._sample_context(out.DEF_MAP[key]))))
        assert img.format == "PNG" and (img.width == 1400 or key == "itemview.result") and 400 < img.height < 6000, key


def test_card_font_covers_english_digits_and_chinese():
    """曾经因为服务器字体缺英文和数字，整张卡片都是方块。"""
    from app.renderer import theme

    for name in theme.themes():
        theme.use(name)
        for role in ("text", "strong", "display"):
            f = theme.face(28, role)
            for ch in "ABCxyz0123456789.,:%+-_/'()农业挖矿战斗附魔驯服资产绑定總資產，。（）…→×":
                assert f._lang(ch), (name, role, ch)
        assert theme.clean("Hyperion ✪✪ 🔥§").startswith("Hyperion")
    theme.use("default")


def test_layout_handles_long_and_missing_values():
    from app.renderer import cards, engine, theme
    from app.services import output_system as out

    ctx = out._sample_context(out.DEF_MAP["networth.result"])
    long = {**ctx["items"][0], "name": "很长的名字 Very Long Item Name " * 5, "count": 64}
    ctx.update(coin_purse=None, bank_balance=None, personal_bank=None, networth=0, groups=[{"name": "物品", "total": 1, "count": 1, "more": 0, "top": [long, {**long, "pet_level": 100, "held_item": "x" * 80}]}])
    cards.render("networth.result", ctx, font="minecraft")
    cards.render("networth.result", {**ctx, "groups": []})
    sb = out._sample_context(out.DEF_MAP["sb.result"])
    empty = dict.fromkeys(("sb_level", "sb_progress", "networth", "networth_cosmetic", "purse", "bank", "personal_bank", "skill_average", "catacombs", "class_average", "magical_power", "fairy_souls", "secrets", "top_floor", "kuudra", "hotm", "hotf", "minions", "bestiary_milestone", "pet"))
    sb.update(empty, skills=[], slayers=[], next_up=[], gear=[], player="W" * 16)
    cards.render("sb.result", sb)
    f = theme.face(28)
    assert all(f.length(ln) <= 300 for ln in engine.wrap("Supercalifragilisticexpialidocious" * 3 + " 中文" * 40, f, 300))


def test_skin_face_and_model():
    from app.renderer import skin

    for h in (64, 32):
        tex = Image.new("RGBA", (64, h), (10, 20, 30, 255))
        assert skin.face(tex, 64).size == (64, 64)
        for back in (False, True):
            body = skin.model(tex, h == 64, Image.new("RGBA", (64, 32), (200, 0, 0, 255)), back, height=190)
            assert body.height == 190 and body.getbbox() is not None


# ---------- 认出要查谁 ----------


async def test_query_shows_real_name_and_uses_binding(temp_db, mojang):
    from app.bot.query import parse
    from app.services import player_bindings

    q = await parse(event(), "steve")
    assert (q.player, q.uuid, q.profile) == ("Steve", UUID, None)  # 输入小写，得到真实 ID
    assert await parse(event(), "") is None  # 没有绑定

    await player_bindings.add("10001", "steve")
    q = await parse(event(), "p2 文字")
    assert (q.player, q.page, q.as_text) == ("Steve", 2, True)
    q = await parse(event(), "Mango")
    assert (q.player, q.profile) == ("Steve", "Mango")  # 只写存档名是查自己的存档
    q = await parse(event(), "XIAOMAI Mango p3 card")
    assert (q.player, q.profile, q.page) == ("XiaoMai", "Mango", 3)
    q = await parse(event("10002"), "Apple")
    assert q.player == "Apple"  # 没有绑定的人写 Apple，当作玩家名


async def test_binding_renamed_player_uses_current_name(temp_db, mojang, monkeypatch):
    from app.bot.query import parse
    from app.services import player_bindings
    from app.services.minecraft import player as mc

    await player_bindings.add("10001", "steve")

    async def renamed(uuid):
        return "Steve_New"

    monkeypatch.setattr(mc, "uuid_to_name", renamed)
    assert (await parse(event(), "")).player == "Steve_New"

    async def offline(uuid):
        return None

    monkeypatch.setattr(mc, "uuid_to_name", offline)
    assert (await parse(event(), "")).player == "Steve_New"  # 查不到时用最近一次查到的名字


async def test_name_lookup_keeps_correct_case(monkeypatch):
    import json

    from app.services.minecraft import player as mc

    calls = []

    async def request(client, method, url, **kw):
        calls.append(url)
        return SimpleNamespace(status_code=200, text=json.dumps({"id": UUID, "name": "Steve"}))

    monkeypatch.setattr(mc._mojang_api, "request", request)
    monkeypatch.setattr(mc, "http_manager", SimpleNamespace(client=None))
    await mc._name_uuid_cache.clear()
    await mc._uuid_name_cache.clear()
    assert await mc.identify("steve") == (UUID, "Steve")
    assert await mc.identify("STEVE") == (UUID, "Steve") and len(calls) == 1


# ---------- 绑定指令 ----------


async def test_bind_and_unbind(temp_db, mojang, monkeypatch):
    from app.bot.commands import bind

    assert "尚未绑定" in await bind.bind_text("10001", "")
    assert "已绑定 Steve" in await bind.bind_text("10001", "steve")
    assert "玩家不存在" in await bind.bind_text("10001", "nobody")
    assert "只能包含英文" in await bind.bind_text("10001", "[CQ:at]")
    assert "原绑定" not in await bind.bind_text("10001", "STEVE")  # 再绑定同一个没有变化
    text = await bind.bind_text("10001", "xiaomai")  # 新的替换旧的
    assert "已绑定 XiaoMai" in text and "原绑定 Steve 已解除" in text
    text = await bind.bind_text("10001", "")
    assert "当前绑定：XiaoMai" in text and "Steve" not in text
    assert "已绑定 Steve" in await bind.bind_text("10001", "steve")
    text = await bind.unbind_text("10001", "")
    assert "已解除绑定 Steve" in text and "当前默认账号" not in text
    assert "未绑定 Steve" in await bind.unbind_text("10001", "Steve")
    await bind.unbind_text("10001", "")
    assert "尚未绑定" in await bind.unbind_text("10001", "")


# ---------- 回复 ----------


class FakeMatcher:
    def __init__(self, reject_image=False):
        self.sent, self.reject = [], reject_image

    async def send(self, msg):
        if self.reject and not isinstance(msg, str):
            raise ActionFailed(retcode=1200)
        self.sent.append(msg)

    async def finish(self, msg=None):
        if msg is not None:
            await self.send(msg)
        raise Finished


async def test_reply_card_text_and_fallback(temp_db, monkeypatch):
    from app.bot import query
    from app.core.config.settings import settings
    from app.services import output_system as out

    ctx = out._sample_context(out.DEF_MAP["skill.result"])

    async def run(m, **kw):
        with pytest.raises(Finished):
            await query.reply(m, "skill.result", ctx, **kw)
        return m.sent

    monkeypatch.setattr(settings, "reply_as_card", True)
    sent = await run(FakeMatcher())
    assert len(sent) == 1 and sent[0].type == "image"
    assert "Steve 的技能" in (await run(FakeMatcher(), as_text=True))[0]
    assert "Steve 的技能" in (await run(FakeMatcher(reject_image=True)))[0]  # QQ 拒收图片时改发文字
    monkeypatch.setattr(settings, "reply_as_card", False)
    assert "Steve 的技能" in (await run(FakeMatcher()))[0]
    monkeypatch.setattr(settings, "reply_as_card", True)

    def broken(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(query.cards, "draw", broken)
    assert "Steve 的技能" in (await run(FakeMatcher()))[0]


async def test_split_commands_and_old_pages(temp_db, mojang, monkeypatch):
    from app.bot.commands import skyblock
    from app.bot.query import Query

    summary = {
        "profile_id": "p1", "cute_name": "Mango", "game_mode": "ironman", "sb_level": 100, "sb_progress": 10,
        "skills": {"SKILL_COMBAT": {"name": "战斗 Combat", "level": 40, "cap": 60, "progress": 5.0, "maxed": False}, "SKILL_SOCIAL": {"name": "社交 Social", "level": 2, "cap": 25, "progress": 1.0, "maxed": False}},
        "dungeon_floors": [{"floor": 7, "name": "F7", "completions": 3, "best_score": 301.0, "fastest_ms": 125000.0}],
        "master_floors": [], "dungeon_classes": {}, "catacombs_level": 20, "pets": [], "slayer": {},
    }  # fmt: skip
    asked = []

    async def fake(uuid, profile=None):
        asked.append((uuid, profile))
        return {"uuid": uuid, "selected": summary, "profiles": [summary], "fetched_at": None}

    monkeypatch.setattr(skyblock.sb_player, "query_player_summary", fake)
    key, ctx = await skyblock._overview(Query(UUID, "Steve", "Mango"))
    assert key == "sb.result" and ctx["player"] == "Steve" and ctx["mode"] == "铁人"
    assert ctx["skill_average"] == 4  # 社交不计入平均；还没开始的 9 个技能算 0 级
    assert asked == [(UUID, "Mango")]
    assert (await skyblock._overview(Query(UUID, "Steve", page=3)))[0] == "dungeon.result"  # 旧写法 /sb 玩家 p3
    from app.services.skyblock import format as fmt

    assert fmt.dungeon_ctx(await fake(UUID), "Steve")["floors"][0]["fastest"] == "2:05"


async def test_old_command_names_still_work():
    from app.services import command_registry as cr

    for text in ("/sbcard steve", "/networth steve", "/sbmuseum steve", "/sbgarden steve", "/nw", "/技能", "/地牢 steve"):
        assert (await cr.route_text(text, await cr.get_commands()))["kind"] in ("pass", "rewrite"), text


async def test_help_command_message(temp_db, monkeypatch):
    from app.bot.commands import help as help_mod

    m = FakeMatcher()

    async def allowed(*a):
        return True

    monkeypatch.setattr(help_mod.help_cmd, "finish", m.finish)
    monkeypatch.setattr(help_mod.help_cmd, "send", m.send)
    monkeypatch.setattr(help_mod.permissions, "access_allowed", allowed)
    monkeypatch.setattr(help_mod.permissions, "feature_allowed", allowed)
    for arg in ("", "skill", "monitor"):
        with pytest.raises(Finished):
            await help_mod.handle_help(None, event(), Message(arg))
    assert m.sent[0].type == "image" and "/skill [玩家名]" in m.sent[1] and "/monitor list" in m.sent[2]


# ---------- 推送 ----------


async def test_push_is_short(temp_db):
    from datetime import datetime

    from app.services.notifications.templates import render_update
    from app.services.updates.common import summarize_status

    long = "We are aware of an issue. " * 20
    text = await render_update(
        {"source": "hypixel_status", "category": "incident", "title": "Login issues [investigating]", "summary": summarize_status("Login issues", long, "investigating"), "url": "https://stspg.io/x", "published_at": datetime(2026, 12, 26, 4, 0)}
    )
    assert text.startswith("🚧 Login issues\nHypixel 故障，正在调查，2026-12-26 12:00:00\nWe are aware") and len(text) < 200
    text = await render_update(
        {"source": "modrinth", "category": "new_version", "title": "Sodium 0.8.2", "summary": "x" * 900, "raw_content": "y" * 900, "url": "https://modrinth.com/mod/sodium", "details": {"game_versions": ["1.21.10", "1.21.4", "1.21.9", "1.21.8"], "loaders": ["fabric"]}},
        "Sodium",
    )
    assert text == "🧩 Sodium 0.8.2\nModrinth 新版本\n支持 1.21.10、1.21.9、1.21.8 等 4 个版本，Fabric\nhttps://modrinth.com/mod/sodium"

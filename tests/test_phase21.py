"""phase21：版本号订阅、推送测试、/mc 披风和历史 ID、/skin 发文件、/hyp、小游戏数据。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from nonebot.adapters.onebot.v11 import ActionFailed

U = "8f3a1c526d0e4b7a9c412e5f7a90b6d8"


# ---------- 订阅 ----------


async def test_skyblock_version_event_only_when_it_changes(temp_db, monkeypatch):
    from app.services.updates import hypixel

    now = {"version": "0.28.0.15", "lastUpdated": 1798000000000}

    async def public(path, *_a, **_k):
        assert path == "/v2/resources/skyblock/collections"
        return b"", now

    monkeypatch.setattr(hypixel, "fetch_public", public)
    first = (await hypixel.fetch_version())[0]
    assert (first.event_key, first.title) == ("version:0.28.0.15", "SkyBlock 0.28.0.15")
    assert (await hypixel.fetch_version())[0].event_key == first.event_key
    now["version"] = "0.28.1"
    changed = (await hypixel.fetch_version())[0]
    assert (changed.event_key, changed.title) == ("version:0.28.1", "SkyBlock 0.28.0.15 → 0.28.1")


async def test_push_test_goes_to_every_target(temp_db):
    from sqlalchemy import select

    from app.database.models_registry import NotificationLog
    from app.services import subscriptions

    sub = await subscriptions.add_subscription("skyblock_version", baseline=False, targets=[{"target_type": "group", "target_id": "777"}, {"target_type": "private", "target_id": "10001"}])
    for _ in range(2):  # 连续按两次都会发，不会被当成重复
        assert await subscriptions.test_push(sub["id"])
    async with temp_db() as session:
        logs = (await session.execute(select(NotificationLog))).scalars().all()
    assert len(logs) == 4 and all("推送测试" in x.content for x in logs)
    assert await subscriptions.test_push(9999) is None


# ---------- /mc ----------


async def test_capes_from_three_sites_are_merged(temp_db, monkeypatch):
    from app.core.http_client import http_manager
    from app.services.minecraft import player

    await http_manager.start()
    tex = "https://textures.minecraft.net/texture/"
    catalog = [{"type": t, "title": n, "url": tex + t, "alts": [tex + t + "-old"], "labyIds": [f"h-{t}"]} for t, n in (("a", "Migrator"), ("b", "Minecon2011"), ("c", "Vanilla"), ("d", "Pan"))]
    down: set[str] = set()

    async def capes(_c, _m, url, **_k):
        if "capes" in down:
            raise RuntimeError("down")
        body = catalog if url.endswith("/capes") else {"capes": [{"type": "a", "removed": False}, {"type": "d", "removed": True}]}
        return SimpleNamespace(status_code=200, text=json.dumps(body))

    async def laby(_c, _m, url, **_k):
        return SimpleNamespace(status_code=200, text=json.dumps({"CAPE": [{"image_hash": "h-b"}]}))

    async def crafty(_c, _m, url, **_k):
        if "crafty" in down:
            raise RuntimeError("down")
        return SimpleNamespace(status_code=200, text=json.dumps({"data": {"capes": [{"hash": "d", "removed": True}, {"hash": "c-old", "removed": False}]}}))

    async def wearing():
        return "http://textures.minecraft.net/texture/c-old"

    monkeypatch.setattr(player._capes_api, "request", capes)
    monkeypatch.setattr(player._laby_api, "request", laby)
    monkeypatch.setattr(player._crafty_api, "request", crafty)
    found, complete = await player.get_capes(U, wearing())
    assert complete and [(c["name"], c["active"]) for c in found] == [("Vanilla", True), ("Migrator", False), ("Minecon 2011", False)]

    async def unknown():
        return tex + "new"

    down.add("capes")  # 目录有缓存；拥有者读不到时还有另一个网站
    found, complete = await player.get_capes(U, unknown())
    assert complete and [c["name"] for c in found] == ["未知披风", "Minecon 2011", "Vanilla"]
    await http_manager.close()


def test_cape_texture_sizes():
    from PIL import Image

    from app.renderer import skin

    for size, face in (((64, 32), (10, 16)), ((128, 64), (20, 32)), ((46, 22), (10, 16)), ((92, 44), (20, 32))):
        assert skin.cape_face(Image.new("RGBA", size)).size == face


# ---------- /skin ----------


class Bot:
    def __init__(self, info=None, refuse=()):
        self.info, self.refuse, self.calls = info, refuse, []

    async def call_api(self, api, **data):
        if api == "get_group_file_system_info":
            if self.info is None:
                raise ActionFailed()
            return self.info
        self.calls.append((api, data))
        if api in self.refuse:
            raise ActionFailed()
        return {}


ROOM = {"used_space": 10, "total_space": 10_000, "file_count": 1, "limit_count": 100}


@pytest.mark.parametrize(
    ("group", "info", "refuse", "apis", "sent"),
    [
        (777, ROOM, (), ["upload_group_file"], True),
        (777, None, (), ["upload_group_file"], True),
        (777, {**ROOM, "used_space": 9_999}, (), ["send_group_msg"], True),
        (777, {**ROOM, "file_count": 100}, (), ["send_group_msg"], True),
        (777, ROOM, ("upload_group_file",), ["upload_group_file", "send_group_msg"], True),
        (777, ROOM, ("upload_group_file", "send_group_msg"), ["upload_group_file", "send_group_msg"], False),
        (None, None, (), ["upload_private_file"], True),
    ],
)
async def test_skin_file_falls_back_to_temporary_file(group, info, refuse, apis, sent):
    from app.bot.adapters.qq import qq
    from app.bot.core import Message, MessageEvent

    bot = Bot(info, refuse)
    event = MessageEvent("5", Message("/skin"), group_id=group and str(group), raw=(bot, {}))
    assert await qq.send_file(event, b"x" * 100, "Steve.png") is sent
    assert [api for api, _ in bot.calls] == apis
    last = bot.calls[-1][1]
    assert (last["message"][0].data if "message" in last else last)["name"] == "Steve.png"


# ---------- 小游戏 ----------


def test_levels_and_titles():
    from app.services.hypixel import stats

    # 起床战争：前四级 500、1000、2000、3500，之后每级 5000，每 100 级 487000
    assert [stats.exp_level("bedwars", x)[0] for x in (0, 499, 500, 1_500, 7_000, 486_999, 487_000, 487_500, 974_000)] == [0, 0, 1, 2, 4, 99, 100, 101, 200]
    assert stats.exp_level("skywars", 0)[0] == 1 and stats.exp_level("skywars", 26_760)[0] == 19 and stats.exp_level("skywars", 31_760)[0] == 20
    assert [stats.exp_level("woolgames", x)[0] for x in (0, 1_000, 10_000, 484_999, 485_000, 490_000)] == [1, 2, 5, 99, 100, 101]
    assert stats.network_level(0) == 1.0
    assert stats._title("duels", 2_310, "胜场")["value"] == "Master I" and stats._title("duels", 0, "胜场")["value"] == "没有段位"
    assert stats._title("buildbattle", 10**7, "分")["pct"] == 100
    assert stats._pit(0)["value"] == "1" and stats._pit(65_950)["value"].startswith("I-") and stats._pit(10**12)["value"] == "L-120"


def test_ratio_step_is_enough_and_minimal():
    from app.services.hypixel.stats import ratio, to_next

    for a, b in ((1204, 811), (5930, 702), (0, 5), (3, 3), (0, 1), (99_999, 1_234)):
        n = to_next(a, b)
        assert round(ratio(a + n, b), 6) >= round(ratio(a, b), 2) + 0.01 - 1e-6
        assert n == 1 or ratio(a + n - 1, b) < round(ratio(a, b), 2) + 0.01
    assert to_next(5, 0) is None


def test_every_game_can_be_shown():
    from app.renderer import cards
    from app.services.hypixel import stats

    seen: set[str] = set()
    for game in stats.games():
        assert not seen & set(game["aliases"]), game["key"]
        seen |= set(game["aliases"])
        empty = stats.game_ctx({"stats": {game["root"]: {"x": 1}}}, game["key"], "Steve")  # 只进去过一次
        cards.render("stats.result", empty)
        assert stats.game_ctx({"stats": {}}, game["key"], "Steve") is None
    hidden = stats.game_ctx({"stats": {"Bedwars": {"wins_bedwars": 3}}}, "bedwars", "Steve")
    assert {s["name"]: s["value"] for s in hidden["stats"]}["当前连胜"] == "未公开"
    assert hidden["versus"][0]["got"] == "3" and hidden["versus"][0]["next"] is None


async def test_every_game_has_its_own_command(temp_db):
    from app.services import command_registry as cr

    async def text(raw):
        return (await cr.route_text(raw, await cr.get_commands(force=True))).get("text")

    assert await text("/bw Steve") is None and await text("/bw") is None  # 本来就是指令，不用改写
    assert await text("/bedwars Steve 文字") == "/bw Steve 文字" and await text("/起床 Steve") == "/bw Steve"
    assert await text("/hyp Steve") == "/hypixel Steve"
    assert not {"stats", "战绩", "hystats"} & cr.STATIC_TOKENS


async def test_profile_reads_hidden_and_missing_data(monkeypatch):
    from app.core.exceptions import APIError
    from app.renderer import cards
    from app.services.hypixel import identity, stats
    from app.services.hypixel import player as api

    raw = {"_id": "56c05d5c0000000000000000", "networkExp": 0}

    async def one(*_a, **_k):
        return raw

    async def broken(*_a, **_k):
        raise APIError("坏了")

    monkeypatch.setattr(api, "fetch_player", one)
    monkeypatch.setattr(api, "fetch_guild", broken)
    monkeypatch.setattr(identity, "status_of", broken)
    stats._raw.clear_nowait()
    ctx = await stats.profile_ctx(U, "Steve")
    stats._raw.clear_nowait()
    assert ctx["guild"] is None and ctx["status"] == "unknown" and ctx["last_login"] == "" and ctx["first_login"].startswith("2016-02-14")
    cards.render("hypixel.result", {**ctx, "cmd": {"bedwars": "bw", "skywars": "sw"}})
    cards.render("hypixel.result", {**ctx, "guild": {}, "cmd": {"bedwars": "bw", "skywars": "sw"}})

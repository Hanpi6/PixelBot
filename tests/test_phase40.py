"""phase40：锻造时间的加成、开启确认、/etc、引用回复、QQ 昵称。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core.exceptions import APIError
from app.gamedata import load
from app.services import mayor
from app.services import output_system as out
from app.services.notifications import notifier
from app.services.output_system import samples
from app.services.skyblock import dungeons, extras, forge
from app.services.skyblock import leveling as lv

HOUR = 3_600_000


def _member(tree: dict, start: int = 1_000_000) -> dict:
    return {"skill_tree": tree, "forge": {"forge_processes": {"forge_1": {"1": {"id": "GEMSTONE_MIXTURE", "startTime": start}}}}}


# ---------- 锻造 ----------


@pytest.mark.parametrize(("tree", "hours"), [
    ({"nodes": {"mining": {"quick_forge": 20}}}, 2.8),
    ({"nodes": {"mining": {}, "mining_2": {"quick_forge": 20}}, "selected_skill_tree_slot": {"mining": 2}}, 2.8),  # 正在用第二套天赋
    ({"nodes": {"mining": {"quick_forge": 20}, "mining_2": {}}, "selected_skill_tree_slot": {"mining": 2}}, 4),
    ({"nodes": {"mining": {"quick_forge": 20, "toggle_quick_forge": False}}}, 4),
])
def test_quick_forge_follows_the_tree_in_use(tree, hours):
    [job] = extras.forge_jobs(_member(tree))
    assert job["end"] - job["start"] == pytest.approx(hours * HOUR, abs=1)


def test_cole_only_speeds_up_what_started_in_his_term():
    member = _member({"nodes": {"mining": {"quick_forge": 20}}})
    [after], [before], [unknown] = (extras.forge_jobs(member, c) for c in (999_999, 1_000_001, None))
    assert after["end"] - after["start"] == pytest.approx(2.1 * HOUR, abs=1) and before["end"] - before["start"] == pytest.approx(2.8 * HOUR, abs=1)
    assert "Cole 缩短 25%" in extras.forge_note([after]) and "Cole" not in extras.forge_note([before]) and "读取失败" in extras.forge_note([unknown])


async def test_cole_start_reads_mayor_and_minister(monkeypatch):
    now = {"name": "Aatrox", "perks": [{"name": "Pathfinder", "description": ""}], "minister": None, "election_year": 533}

    async def election(**_):
        if now["name"] == "down":
            raise APIError("x")
        return {"mayor": now}

    monkeypatch.setattr(mayor, "get_election", election)
    assert await forge.cole_start() == 0
    now["minister"] = {"name": "Cole", "perk_name": "Molten Forge", "perk_description": ""}
    assert await forge.cole_start() == int(mayor.election_window(533)[1].timestamp() * 1000)
    now["name"] = "down"
    assert await forge.cole_start() is None


async def test_confirmation_is_sent_in_private(temp_db, monkeypatch):
    sent = []

    async def deliver(kind, target, content):
        sent.append((kind, target, content))
        return target == "5", ""

    monkeypatch.setattr(notifier, "_deliver", deliver)
    pushes = [{"time": "x", "items": [{"slot": "1", "name": "Gemstone Mixture", "time": "2026-12-29 20:39:34"}]}]
    assert await forge.confirm("5", "Steve", pushes) and not await forge.confirm("6", "Steve")
    assert sent[0][:2] == ("private", "5") and "Gemstone Mixture，2026-12-29 20:39:34" in sent[0][2] and "开始监控" in sent[1][2]


def test_forgenotify_shows_each_finish_and_unreachable_private_chat():
    ctx = out.sample_context("forgenotify.result")
    text = out.render_default("forgenotify.result", **ctx)
    assert all(i["time"] in text for p in ctx["pushes"] for i in p["items"]) and "未送达" not in text
    assert "无需添加好友" in out.render_default("forgenotify.result", **{**ctx, "reached": False})


# ---------- /etc ----------


def _summary(xp: float, runs: int = 100) -> dict:
    return {"catacombs_detail": {"xp": xp}, "dungeon_floors": [{"floor": 0, "name": "F0", "completions": 3}, {"floor": 7, "name": "F7", "completions": runs}], "master_floors": [{"floor": 7, "name": "M7", "completions": runs}]}


def _floor(data: dict, name: str) -> dict:
    return next(f for f in data["to_floors"] if f["name"] == name)


def test_runs_to_a_level():
    full = sum(lv.DUNGEON_XP_INC)
    plain = dungeons.to_cata(_summary(full - 3_000_000), {}, 50)
    m7 = _floor(plain, "M7")
    assert m7["xp_per_run"] == 450_000 and m7["total"] == 7 and plain["left"] == 3_000_000  # 300000 × (0.95 + 25 × 0.022)
    assert _floor(plain, "入口")["completions"] == 3 and len(plain["to_floors"]) == 15
    assert m7["days"] == 2  # 前 5 场每场 570000
    more = dungeons.to_cata(_summary(full - 3_000_000), {}, 50, extra=30)
    assert _floor(more, "M7")["xp_per_run"] == 585_000 and more["boosts"][-1]["bonus"] == 0.3
    assert dungeons.to_cata(_summary(full), {}, 51)["left"] == 200_000_000
    assert dungeons.to_cata(_summary(full), {}, 50)["to_floors"] == []


def test_low_floors_keep_gaining_up_to_75_runs():
    boosts = {"cata": {"ring": False, "hecatomb": 0, "explorer": 0}}
    for floor, (base, cap) in load("dungeons")["rtca"]["cata"]["floors"].items():
        assert dungeons.cata_xp(base, 999, boosts, cap) == dungeons.cata_xp(base, cap, boosts, cap) > dungeons.cata_xp(base, cap - 1, boosts, cap), floor


def test_mayor_boost():
    perk = lambda text: {"name": "X", "perks": [{"name": "p", "description": text}], "minister": None}  # noqa: E731
    assert dungeons.mayor_boost(perk("Gain +50% more skill experience!")) == ("X", 0.5)
    assert dungeons.mayor_boost(perk("Gain +50% Skill EXP, Dungeon EXP and Slayer EXP"))[1] == 0.5
    assert dungeons.mayor_boost(perk("Gain 60% more Mining XP."))[1] == 0 and dungeons.mayor_boost(None) == ("", 0.0)


def test_etc_arguments():
    from app.bot.commands.skyblock import cata_args

    assert cata_args("50") == ("", 50, 0) and cata_args("50 30%") == ("", 50, 30)
    assert cata_args("Steve 50") == ("Steve", 50, 0) and cata_args("Steve Mango 50 12.5 文字") == ("Steve Mango 文字", 50, 12.5)
    assert cata_args("1234 50") == ("1234", 50, 0) and cata_args("77 50 30") == ("77", 50, 30)
    assert cata_args("") is None and cata_args("Steve") is None and cata_args("Steve 0") is None and cata_args("Steve 501") is None


def test_etc_sample_matches_the_real_shape():
    real = dungeons.to_cata(_summary(1), {}, 50)
    assert set(real) <= set(samples.ETC) and set(real["to_floors"][0]) == set(samples.ETC["to_floors"][0])


# ---------- 引用回复、昵称 ----------


async def test_qq_name_is_not_the_group_card(monkeypatch):
    from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message

    from app.bot.adapters.qq import incoming
    from app.bot.handlers import access

    seen = []

    async def touch(qq, group, name):
        seen.append(name)

    async def allowed(event):
        return True

    event = GroupMessageEvent(
        time=1, self_id=1, post_type="message", sub_type="normal", message_type="group", message_id=77, user_id=5, group_id=9, message=Message("/sb"), original_message=Message("/sb"),
        raw_message="/sb", font=0, sender={"user_id": 5, "nickname": "昵称", "card": "群名片"},
    )  # fmt: skip
    monkeypatch.setattr(access.permissions, "touch_activity", touch)
    monkeypatch.setattr(access.permissions, "access_allowed", allowed)
    await access.guard(incoming(None, event))
    assert seen == ["昵称"]

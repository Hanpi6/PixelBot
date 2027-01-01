"""phase32：/guild 公会、玩家上下线推送。"""

from __future__ import annotations

import pytest

from app.core.config.settings import settings
from app.core.exceptions import APINotFoundError
from app.services import subscriptions as subs
from app.services.hypixel import guild, watch
from app.services.hypixel import player as api
from app.services.notifications import notifier
from app.services.notifications.templates import render_update

U, V = "a" * 32, "b" * 32
RAW = {
    "name": "Peach Garden", "tag": "PEACH", "exp": 600_000, "created": 1562188449000, "guildExpByGameType": {"SKYBLOCK": 5, "BEDWARS": 9},
    "ranks": [{"name": "Officer", "priority": 2, "tag": "OFF"}, {"name": "Member", "priority": 1, "default": True}],
    "members": [
        {"uuid": "c" * 32, "rank": "旧职位", "joined": 1, "expHistory": {"2026-12-28": 900}},
        {"uuid": U, "rank": "Officer", "joined": 1, "expHistory": {"2026-12-28": 10, "2026-12-27": 5}},
        {"uuid": V, "rank": "Guild Master", "joined": 1, "expHistory": {}},
    ],
}  # fmt: skip


# ---------- 公会 ----------


def test_guild_level():
    assert guild.level_of(0)[0] == 0
    assert guild.level_of(99_999)[0] == 0
    assert guild.level_of(100_000) == (1, 0.0, 150_000)
    total = sum([100000, 150000, 250000, 500000, 750000, 1000000, 1250000, 1500000, 2000000, *[2500000] * 5, 3000000])
    assert guild.level_of(total)[0] == 15
    assert guild.level_of(total + 3_000_000)[0] == 16


async def test_guild_ctx_sorts_members_and_marks_the_asker(temp_db, monkeypatch):
    async def raw(uuid):
        if uuid == V:
            raise RuntimeError("limited")
        return {"displayname": "Third", "newPackageRank": "MVP_PLUS"} if uuid == U else {"displayname": "Third"}

    monkeypatch.setattr(api, "fetch_player", raw)

    async def name(uuid):
        return {U: "Steve", V: "XiaoMai"}.get(uuid)

    monkeypatch.setattr(guild.mc_player, "uuid_to_name", name)
    c = await guild.guild_ctx(RAW, U, True)
    assert [(m["name"], m["rank"], m["week"], m["me"]) for m in c["members"]] == [("XiaoMai", "Guild Master", 0, False), ("Steve", "Officer", 15, True), ("Third", "Member", 900, False)]
    assert [m["title_text"] for m in c["members"]] == ["", "[MVP+]", ""] and c["unread"] == 1  # XiaoMai 的称号读不到
    assert c["top"] == []
    c = await guild.guild_ctx(RAW, U)
    assert c["master"] == "XiaoMai" and c["week"] == 915 and c["members"] == []
    assert [m["week"] for m in c["top"]] == [900, 15]
    assert c["days"][0] == {"date": "2026-12-28", "exp": 910}
    assert c["games"][0]["exp"] == 9


async def test_guild_online_only_reads_ranks_of_people_online(temp_db, monkeypatch):
    asked, ranks = [], []

    async def session(uuid):
        asked.append(uuid)
        if uuid == V:
            raise RuntimeError("limited")
        return {"online": uuid == U, "gameType": "SKYBLOCK"}

    async def raw(uuid):
        ranks.append(uuid)
        return {"displayname": "Steve", "newPackageRank": "MVP_PLUS", "lastLogin": 2, "lastLogout": 1}

    async def name(uuid):
        return "Steve"

    monkeypatch.setattr(api, "fetch_session", session)
    monkeypatch.setattr(api, "fetch_player", raw)
    monkeypatch.setattr(guild.mc_player, "uuid_to_name", name)
    guild._states.clear_nowait()
    c = await guild.online_ctx(RAW, U)
    assert [(m["name"], m["title_text"], m["game"], m["me"]) for m in c["members"]] == [("Steve", "[MVP+]", "SkyBlock", True)]
    assert c["count"] == 3 and c["unchecked"] == 1 and ranks == [U]  # V 读不到，下次再试
    asked.clear()
    await guild.online_ctx(RAW, U)
    assert asked == [V]  # 几分钟内不重复读
    guild._states.clear_nowait()


async def test_guild_lookup_prefers_the_player(monkeypatch):
    guild._guilds.clear_nowait()

    async def identify(text):
        if text == "Steve":
            return U, "Steve"
        raise APINotFoundError("x")

    async def fetch(player="", name=""):
        return RAW if player == U or name.lower() == "peach garden" else {}

    monkeypatch.setattr(guild.mc_player, "identify", identify)
    monkeypatch.setattr(api, "fetch_guild", fetch)
    assert (await guild.find("Steve"))[1] == U
    assert (await guild.find("Peach Garden"))[1] == ""
    with pytest.raises(APINotFoundError):
        await guild.find("Nobody")
    with pytest.raises(APINotFoundError):
        await guild.find("Steve", by_name=True)


# ---------- 上下线 ----------


@pytest.fixture
async def hypixel(temp_db, monkeypatch):
    now = {"online": False, "login": 1_000_000, "logout": 2_000_000, "players": 0}

    async def session(uuid):
        return {"online": now["online"], "gameType": "SKYBLOCK", "mode": "hub"} if now["online"] else {"online": False}

    async def player(uuid):
        now["players"] += 1
        return {"displayname": "Steve", "lastLogin": now["login"], "lastLogout": now["logout"]}

    async def identify(name, fallback=""):
        return U, "Steve"

    monkeypatch.setattr(api, "fetch_session", session)
    monkeypatch.setattr(api, "fetch_player", player)
    monkeypatch.setattr(subs.mc_player, "identify", identify)
    monkeypatch.setattr(settings, "player_watch_enabled", True)
    monkeypatch.setattr(settings, "player_watch_interval", 60)
    return now


async def test_watch_reports_only_changes(hypixel):
    first = await watch.fetch(U, "Steve")
    assert [i.category for i in first] == ["offline"]
    asked = hypixel["players"]
    assert await watch.fetch(U, "Steve") == []
    assert hypixel["players"] == asked  # 没有变化时不读大的那份资料

    hypixel.update(online=True, login=3_000_000)
    [up] = await watch.fetch(U, "Steve")
    assert (up.category, up.event_key) == ("online", "online:3000000") and up.details["game"].startswith("SkyBlock")

    hypixel.update(online=False)  # 退出时间还是旧的：先不当作下线
    assert await watch.fetch(U, "Steve") == []
    hypixel["logout"] = 3_000_000 + 133 * 60_000
    [down] = await watch.fetch(U, "Steve")
    assert down.category == "offline" and down.details["minutes"] == 133


async def test_watch_ignores_a_short_gap(hypixel):
    hypixel.update(online=True, login=3_000_000)
    await watch.fetch(U, "Steve")
    hypixel["online"] = False
    assert await watch.fetch(U, "Steve") == []
    hypixel["online"] = True
    assert await watch.fetch(U, "Steve") == []
    assert "hold" not in await watch.state(U)


async def test_watch_pushes_once_to_everyone(hypixel, monkeypatch):
    sent = []

    async def send(event_id, ttype, tid, content, **_):
        sent.append((ttype, tid, content))
        return True

    monkeypatch.setattr(notifier, "send", send)
    a = await subs.add_subscription("player", "steve", owner_qq="1", targets=[("private", "10001")])
    await subs.add_subscription("player", "steve", owner_qq="2", targets=[("group", "20002")], events="offline")
    assert a["ref_name"] == "Steve" and a["interval"] == 60 and not sent
    hypixel.update(online=True, login=3_000_000)
    res = await subs.check_subscription(a["id"])
    assert res["new_events"] == 1
    assert [s[:2] for s in sent] == [("private", "10001")]
    assert "Steve 已上线，正在玩 SkyBlock" in sent[0][2] and "1970-01-01" in sent[0][2]
    await subs.check_subscription(a["id"])
    assert len(sent) == 1


async def test_watch_jobs_are_separate(hypixel, monkeypatch):
    sub = await subs.add_subscription("player", "steve", owner_qq="1", targets=[("private", "10001")], baseline=False)
    seen = []

    async def check(sub_id, **_):
        seen.append(sub_id)
        return {"ok": True}

    monkeypatch.setattr(subs, "check_subscription", check)
    await subs.run_due_subscriptions()
    assert sub["id"] not in seen
    await subs.run_due_subscriptions(players=True)
    assert seen[-1:] == [sub["id"]]


async def test_watch_needs_the_setting_and_a_visible_player(hypixel, monkeypatch):
    hypixel.update(login=0, logout=0)
    with pytest.raises(ValueError, match="未公开"):
        await subs.add_subscription("player", "steve", owner_qq="1")
    monkeypatch.setattr(settings, "player_watch_enabled", False)
    with pytest.raises(ValueError, match="未启用"):
        await subs.add_subscription("player", "steve", owner_qq="1")
    assert not next(s for s in subs.sources_meta() if s["source"] == "player")["enabled"]


async def test_offline_push_text():
    text = await render_update({"source": "player", "category": "offline", "title": "Steve", "details": {"minutes": 133}})
    assert text == "⚪ Steve 已下线，本次在线 2 小时 13 分钟"

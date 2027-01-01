"""phase41：/guildnw 公会总资产。不联网，Hypixel 用假的。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.core.config.settings import settings
from app.renderer import cards
from app.services import output_system as out
from app.services.hypixel import guild_networth as gnw

A, B, C, D = ("a" * 32, "b" * 32, "c" * 32, "d" * 32)
GUILD = {"_id": "g1", "name": "Peach Garden", "tag": "PEACH", "tagColor": "GOLD", "members": [{"uuid": u} for u in (A, B, C, D)]}


def _profile(pid: str, bank: float, members: dict[str, float]) -> dict:
    return {
        "profile_id": pid, "cute_name": "Mango", "selected": True, "banking": {"balance": bank},
        "members": {u: {"currencies": {"coin_purse": purse}, "inventory": {"inv_contents": {}} if u != B else None, "leveling": {"experience": 5000}} for u, purse in members.items()},
    }  # fmt: skip


@pytest.fixture
def api(temp_db, monkeypatch):
    """假的 Hypixel：a.good 是能用的密钥，a.asked 是 (路径, 玩家, 密钥)，a.refused 是读不到的玩家。"""
    shared = _profile("p1", 1000, {A: 10, B: 20})
    a = SimpleNamespace(good="right", asked=[], refused=set(), profiles={A: [shared], B: [shared], C: [_profile("p2", 500, {C: 5})], D: None})

    async def request(client, method, url, *, params, headers, **_):
        path = url.partition("hypixel.net")[2]
        a.asked.append((path, params["uuid"], headers["API-Key"]))
        ok = headers["API-Key"] == a.good and (path == "/v2/status" or params["uuid"] not in a.refused)
        body = {"success": ok, "profiles": a.profiles[params["uuid"]]}
        return SimpleNamespace(status_code=200 if ok else 403, content=json.dumps(body).encode())

    async def pricer():
        from app.services.networth import PriceProvider

        return PriceProvider()

    async def people(uuids, wait):
        return {u: {"name": u[0]} for u in uuids}

    async def stats():
        return {}

    monkeypatch.setattr(gnw._api, "request", request)
    monkeypatch.setattr(gnw, "http_manager", SimpleNamespace(client=None))
    monkeypatch.setattr(gnw.networth, "build_pricer", pricer)
    monkeypatch.setattr(gnw.networth.auction_svc, "get_index_stats", stats)
    monkeypatch.setattr(gnw.guild_svc, "people_of", people)
    monkeypatch.setattr(settings, "hypixel_guild_keys", "wrong, right")
    return a


async def test_totals_count_a_shared_bank_once(api):
    key = await gnw.match(GUILD, A)
    assert key == "right" and [k for _, _, k in api.asked] == ["wrong", "right"]
    await gnw.start(GUILD, key, await gnw.waiting(GUILD))
    c = await gnw.ctx(GUILD, A)
    assert c["total"] == 10 + 20 + 1000 + 5 + 500 and c["read"] == 3 and c["empty"] == 1 and c["failed"] == 0
    assert [(m["name"], m["networth"]) for m in c["members"]] == [("b", 1020), ("a", 1010), ("c", 505)]
    assert c["members"][0]["closed"] and c["members"][1]["me"] and not gnw.running
    asked = len(api.asked)
    assert await gnw.waiting(GUILD) == [] and len(api.asked) == asked  # 24 小时内不重新下载
    assert "合计" in out.render_default("guildnw.result", **c) and cards.render("guildnw.result", c)


async def test_no_matching_key(api, monkeypatch):
    for value in ("", "wrong", "wrong other"):
        monkeypatch.setattr(settings, "hypixel_guild_keys", value)
        with pytest.raises(gnw.KeyMismatch):
            await gnw.match(GUILD, A)
    assert out.render_default("guildnw.mismatch") == "公会 API key 未匹配"
    assert all(path == "/v2/status" for path, *_ in api.asked)  # 没有匹配时不下载存档


async def test_key_that_cannot_read_profiles_is_a_mismatch(api):
    api.refused = {A, B, C, D}
    with pytest.raises(gnw.KeyMismatch):
        await gnw.start(GUILD, "right", [A, B, C, D])
    assert not gnw.running


async def test_unreadable_member_is_skipped_and_tried_again(api):
    api.refused = {B}
    await gnw.start(GUILD, "right", await gnw.waiting(GUILD))
    assert (await gnw.ctx(GUILD))["failed"] == 1 and await gnw.waiting(GUILD) == [B]
    api.refused, api.asked = set(), []
    await gnw.start(GUILD, "right", await gnw.waiting(GUILD))
    assert [u for _, u, _ in api.asked] == [B] and (await gnw.ctx(GUILD))["failed"] == 0


async def test_running_is_registered_at_once(api):
    task = gnw.start(GUILD, "right", [A])
    assert gnw.running["g1"] == [0, 1]
    await task


async def test_guild_keys_are_added_and_removed_one_by_one(temp_db, monkeypatch):
    from app.services import app_settings as st

    monkeypatch.setattr(settings, "hypixel_guild_keys", "")
    monkeypatch.setitem(st._BASELINE, "hypixel_guild_keys", "")
    first, second = "11111111-aaaa-4000-8000-00000000aaaa", "22222222-bbbb-4000-8000-00000000bbbb"

    async def shown():
        items = await st.list_settings_masked()
        assert first not in str(items) and second not in str(items)  # 不显示完整的密钥
        return next(i for i in items if i["key"] == "hypixel_guild_keys")["keys"]

    for value in (first, second, first):  # 重复的只留一个
        await st.set_setting("hypixel_guild_keys", value)
    assert st.split_keys(settings.hypixel_guild_keys) == [first, second]
    assert [k["tail"] for k in await shown()] == ["aaaa", "bbbb"]
    await st.remove_key("hypixel_guild_keys", (await shown())[0]["id"])
    assert settings.hypixel_guild_keys == second
    with pytest.raises(ValueError, match="不存在"):
        await st.remove_key("hypixel_guild_keys", "x")
    await st.remove_key("hypixel_guild_keys", (await shown())[0]["id"])
    assert settings.hypixel_guild_keys == "" and await shown() == []
    with pytest.raises(ValueError):
        await st.remove_key("hypixel_api_key", "x")


# ---------- 指令写法统一 ----------


async def test_old_names_still_reach_the_same_command(temp_db):
    from app.services import command_registry as cr

    for old, new in (("/在线人数", "/online"), ("/网页绑定 ABCD2345", "/weblink ABCD2345")):
        assert (await cr.route_text(old))["text"] == new
    for text in ("/guildnw Steve", "/公会资产 Steve"):  # 原样交给旧指令，不会变成 /guild Steve
        got = await cr.route_text(text)
        assert got["kind"] == "pass" and "command" in got
    assert "guildnw" not in {c["key"] for c in await cr.get_commands()}


async def test_off_cancels_forge_pushes(temp_db, monkeypatch):
    from datetime import timedelta

    from app.core.timeutil import utcnow
    from app.services.notifications import notifier
    from app.services.skyblock import forge

    later = utcnow() + timedelta(hours=1)
    for qq in ("5", "55"):
        await notifier.enqueue(f"forge:{qq}:1:0", "private", qq, "x", at=later)
    await forge.cancel("5")
    assert [r["target_id"] for r in await notifier.history()] == ["55"]

"""第四十三阶段：/latest mod，已订阅模组的最新版本。"""

import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from app.core.cache import AsyncTTLCache
from app.core.exceptions import APIError
from app.core.http_client import http_manager
from app.services import output_system as out
from app.services import subscriptions
from app.services.subscriptions import latest
from app.services.updates import github, modrinth
from app.services.updates.common import UpdateItem
from test_phase18 import _group_event


def _item(version, day, *, pre=False, games=(), loaders=(), source="modrinth"):
    details = {"tag_name": version} if source == "github" else {"version_number": version, "game_versions": list(games), "loaders": list(loaders)}
    return UpdateItem(source, "x", version, "prerelease" if pre else "release", f"Mod {version}", "", url=f"https://example.com/{version}", published_at=datetime(2026, 12, day, 1, 2, 3), details=details)


def _sub(id_, source, ref, targets=(), owner=""):
    return {"id": id_, "source": source, "ref_id": ref, "ref_name": ref, "owner_qq": owner, "targets": [{"target_type": t, "target_id": i} for t, i in targets]}


def test_pick_release_and_newer_beta():
    rows = [vars(i) for i in (_item("1.0", 3, games=["1.21.10"], loaders=["fabric"]), _item("1.0", 2, games=["1.21.9"], loaders=["neoforge"]), _item("0.9", 1, games=["1.8.9"]), _item("1.1", 5, pre=True))]
    found = latest.pick(rows)
    assert found["release"]["version"] == "1.0" and found["beta"]["version"] == "1.1"
    assert found["release"]["games"] == ["1.21.9", "1.21.10"] and found["release"]["loaders"] == ["Fabric", "NeoForge"]  # 按数字排，不是按文字
    assert latest.pick([vars(_item("2.0", 5)), vars(_item("2.0-b1", 4, pre=True))])["beta"] is None  # 比正式版旧的测试版不列
    assert latest.pick([]) == {"release": None, "beta": None}


async def test_only_this_chat(monkeypatch):
    async def subs(**kw):
        assert kw == {"active_only": True}
        return [
            _sub(1, "github", "a/one", [("group", "1")]), _sub(2, "github", "A/One", [("group", "1")]), _sub(3, "modrinth", "two", [("group", "2")], "5"),
            _sub(4, "player", "p", [("group", "1")]), _sub(5, "modrinth", "three", [("private", "5")]),
        ]  # fmt: skip

    monkeypatch.setattr(subscriptions, "list_subscriptions", subs)
    names = lambda rows: [r["name"] for r in rows]  # noqa: E731
    assert names(await latest.projects(("group", "1"))) == ["a/one"]
    assert names(await latest.projects(("private", "5"))) == ["three", "two"]
    assert await latest.projects(("private", "6")) == []
    assert names(await latest.projects(("private", "9"), every=True)) == ["a/one", "three", "two"]


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(latest, "_cache", AsyncTTLCache(maxsize=9, default_ttl=60.0))


async def test_release_is_found_behind_many_betas(fresh, monkeypatch):
    calls = []

    async def recent(ref, **_k):
        calls.append("recent")
        return [_item(f"9.{n}.0", n, pre=True, source="github") for n in (11, 10)]

    async def newest(ref):
        calls.append("newest")
        return [_item("9.0.0", 1, source="github")]

    monkeypatch.setattr(github, "fetch_releases", recent)
    monkeypatch.setattr(github, "latest_release", newest)
    p = {"source": "github", "ref_id": "a/one", "name": "a/one"}
    for _ in range(2):  # 第二次用缓存
        (row,) = await latest.read([p])
        assert (row["release"]["version"], row["beta"]["version"], row["failed"]) == ("9.0.0", "9.11.0", False)
    assert calls == ["recent", "newest"]


async def test_failure_uses_the_last_check(fresh, monkeypatch):
    async def down(ref, **_k):
        raise APIError("403")

    async def saved(**kw):
        return [vars(_item("3.1", 4))] if kw["ref_id"] == "two" else []

    monkeypatch.setattr(modrinth, "fetch_versions", down)
    monkeypatch.setattr(subscriptions, "history_events", saved)
    rows = await latest.read([{"source": "modrinth", "ref_id": r, "name": r} for r in ("none", "two")])
    assert [(r["name"], r["failed"], (r["release"] or {}).get("version")) for r in rows] == [("two", True, "3.1"), ("none", True, None)]
    ctx = {"rows": rows, "page": 1, "pages": 1, "count": 2, "next": ""}
    text = await out.render("latest.mod", **ctx)
    assert "以上为最近一次检查的结果" in text and text.count("查询失败") == 2 and "https://example.com/3.1" in text


async def test_requests_for_the_newest_release(monkeypatch):
    asked = []
    monkeypatch.setattr(type(http_manager), "client", None)

    def answer(body, status=200):
        async def request(_client, _method, url, **kw):
            asked.append((url.split("/", 3)[3], kw.get("params")))
            return SimpleNamespace(status_code=status, text=json.dumps(body), headers={})

        return request

    release = {"id": 1, "tag_name": "v2", "published_at": "2026-12-01T00:00:01Z"}
    monkeypatch.setattr(github._github_api, "request", answer(release))
    assert [i.details["tag_name"] for i in await github.latest_release("a/b")] == ["v2"]
    monkeypatch.setattr(github._github_api, "request", answer({}, 404))
    assert await github.latest_release("a/b") == []  # 只有预发布版

    async def project(_ref):
        return {"id": "PID", "slug": "m", "title": "M", "project_type": "mod"}

    monkeypatch.setattr(modrinth, "resolve_project", project)
    monkeypatch.setattr(modrinth, "_versions_cache", AsyncTTLCache(maxsize=9, default_ttl=60.0))
    monkeypatch.setattr(modrinth._modrinth_api, "request", answer([]))
    assert await modrinth.latest_release("m") == [] and await modrinth.fetch_versions("m") == []
    assert asked[0][0] == "repos/a/b/releases/latest" and asked[2][1] == {"limit": 10, "version_type": "release"} and asked[3][1] == {"limit": 10}


async def test_command(fresh, monkeypatch):
    from app.bot.core import Message
    from app.bot.core import Finished

    from app.bot.commands import subscriptions as cmd

    said, shown, subs = [], [], []

    async def allowed(*_a):
        return True

    async def finish(text):
        said.append(text)
        raise Finished

    async def reply(_m, key, ctx, **kw):
        shown.append((key, ctx, kw))

    async def listed(**_k):
        return subs

    async def versions(ref, **_k):
        return [_item(f"{ref}-1", 3)]

    monkeypatch.setattr(cmd.permissions, "feature_allowed", allowed)
    monkeypatch.setattr(cmd.latest_cmd, "finish", finish)
    monkeypatch.setattr(cmd, "reply", reply)
    monkeypatch.setattr(subscriptions, "list_subscriptions", listed)
    monkeypatch.setattr(modrinth, "fetch_versions", versions)

    async def send(text):
        try:
            await cmd.handle_latest(_group_event("x"), Message(text))
        except Finished:
            pass

    await send("mod")
    await send("sodium")
    assert "本群没有订阅" in said[0] and "/latest mod" in said[1]
    subs += [_sub(n, "modrinth", f"m{n:02}", [("group", "777")]) for n in range(25)]
    await send("mod p2 文字")
    key, ctx, kw = shown[0]
    assert key == "latest.mod" and (ctx["page"], ctx["pages"], len(ctx["rows"])) == (2, 4, 8) and not kw
    await send("")
    assert shown[1][1]["next"] == "/latest mod p2"


async def test_a_full_page_fits_in_one_message():
    from app.renderer import cards

    games = [f"1.21.{n}" for n in range(12)]
    v = {"version": "mc1.21.11-0.8.15-neoforge", "date": "2026-12-08 08:30:00", "url": "https://github.com/" + "x" * 70, "games": games, "loaders": ["Fabric", "NeoForge"]}
    rows = [{"source": "modrinth", "name": "Some Long Mod Name For SkyBlock", "release": v, "beta": v, "failed": True}] * 8
    text = await out.render("latest.mod", rows=rows, page=1, pages=2, count=20, next="/latest mod p2")
    assert "适用 1.21.0 至 1.21.11，Fabric、NeoForge" in text and len(text) < 3900 and text.endswith("/latest mod p2")
    assert "latest.mod" not in cards.CARDS  # 直接回复文字


async def test_watch_says_why_it_cannot_be_used(temp_db, monkeypatch):
    from app.bot.core import Message
    from app.bot.core import Finished

    from app.bot.commands import subscriptions as cmd
    from app.core.config.settings import settings

    said = []

    async def yes(*_a):
        return True

    async def finish(text):
        said.append(text)
        raise Finished

    monkeypatch.setattr(cmd.permissions, "feature_allowed", yes)
    monkeypatch.setattr(cmd.permissions, "can_manage_chat", yes)
    monkeypatch.setattr(cmd.watch_cmd, "finish", finish)
    monkeypatch.setattr(settings, "player_watch_enabled", False)
    for text in ("", "Steve", "Steve on"):
        with pytest.raises(Finished):
            await cmd.handle_watch(_group_event("x"), Message(text))
    assert all("未启用" in t and "查询出错" not in t for t in said) and len(said) == 3
    monkeypatch.setattr(settings, "player_watch_enabled", True)
    with pytest.raises(Finished):
        await cmd.handle_watch(_group_event("x"), Message(""))
    assert "未启用" not in said[-1] and "暂无监控的玩家" in said[-1]

"""phase39：NEU 资料的自动更新。不联网，GitHub 用假的。"""

from __future__ import annotations

import copy
import json
import os
from types import SimpleNamespace

import pytest

from app import gamedata
from app.core import persistent_cache as pc
from app.core.exceptions import APIError
from app.services import neu
from app.services.skyblock import neu_build

SEED = neu.read_store(neu.SEED)
OLD = {n: gamedata.shipped(n) for n in neu_build.NAMES}


@pytest.fixture
def hub(temp_db, monkeypatch, tmp_path):
    """假的 GitHub：h.files 是现在的内容，h.asked 是请求过的路径，h.broken 是连不上的文件。"""
    raws = {p: json.dumps(data).encode() for p, (_, data) in SEED["files"].items()}
    h = SimpleNamespace(files=dict(raws), asked=[], broken=set(), offline=False)
    store = {**SEED, "files": {p: [neu.checksum(raw), json.loads(raw)] for p, raw in raws.items()}, "time": 1}
    sums = lambda folder: {p: neu.checksum(raw) for p, raw in h.files.items() if p.startswith(folder)}  # noqa: E731
    top = lambda: {f: neu.checksum(json.dumps(sums(f)).encode()) for f in ("constants", "items")}  # noqa: E731
    store["tree"], store["ids"] = list(top().values()), sorted(store["official"])

    async def tree(sha):
        if h.offline:
            raise APIError("连不上")
        h.asked.append(sha)
        now = top()
        if sha == "master":
            return [{"path": k, "sha": v} for k, v in now.items()]
        folder = next(k for k, v in now.items() if v == sha)
        return [{"path": p.partition("/")[2], "sha": s} for p, s in sums(folder).items()]

    async def raw_file(path, sha):
        h.asked.append(path)
        if path in h.broken:
            raise APIError("中断")
        assert neu.checksum(h.files[path]) == sha
        return h.files[path]

    seed = tmp_path / "seed.json.gz"
    neu.write_store(seed, store)
    for name, value in (("tree", tree), ("raw_file", raw_file), ("SEED", seed)):
        monkeypatch.setattr(neu, name, value)
    monkeypatch.setattr(gamedata, "LIVE", tmp_path / "live")
    gamedata._live.cache_clear()
    yield h
    gamedata._live.cache_clear()


def _edit(hub, path, change):
    data = json.loads(hub.files[path])
    change(data)
    hub.files[path] = json.dumps(data).encode()


def test_shipped_files_come_from_the_shipped_store():
    """脚本执行过、但只提交了其中一部分时会失败。"""
    assert neu.build(SEED, OLD) == OLD


async def test_nothing_is_downloaded_without_a_new_version(hub):
    first = await neu.refresh()
    assert first["下载文件"] == 0 and hub.asked == ["master"]
    assert not await neu.due() and (await neu.refresh())["结果"] == "未到检查时间" and hub.asked == ["master"]
    assert (await neu.refresh(force=True))["结果"] == "已是最新，没有下载" and hub.asked == ["master"] * 2


async def test_only_changed_files_are_downloaded_and_replace_the_old(hub):
    _edit(hub, "items/WHEAT_GENERATOR_1.json", lambda d: d.update(recipe={"A1": "WHEAT:3", "B2": "WOOD_HOE:1"}))
    hub.files["items/NOT_USED_AT_ALL.json"] = b"{}"
    before = gamedata.load("xp_costs")["minions"]["WHEAT"]["tiers"][0]
    result = await neu.refresh()
    assert result["下载文件"] == 1 and result["更新的资料"] == ["xp_costs"]
    assert [a for a in hub.asked if "/" in a] == ["items/WHEAT_GENERATOR_1.json"]
    assert before != {"WHEAT": 3} == gamedata.load("xp_costs")["minions"]["WHEAT"]["tiers"][0]
    assert gamedata.load("xp_costs")["manual"] == OLD["xp_costs"]["manual"]  # 手写的部分不变


async def test_bad_data_keeps_the_old(hub):
    _edit(hub, "constants/museum.json", lambda d: d.update(sets_to_items={}))
    with pytest.raises(ValueError, match="没有通过检查"):
        await neu.refresh()
    assert not any(map(gamedata.is_live, neu_build.NAMES)) and gamedata.load("xp_costs") == OLD["xp_costs"]
    assert not await neu.due()  # 一天后才再试


async def test_interrupted_download_continues_where_it_stopped(hub):
    for n in (1, 2, 3):
        _edit(hub, f"items/WHEAT_GENERATOR_{n}.json", lambda d: d.update(recipe={"A1": "WHEAT:5"}))
    hub.broken = {"items/WHEAT_GENERATOR_2.json"}
    with pytest.raises(APIError, match="已保存其余 2 个"):
        await neu.refresh()
    assert gamedata.load("xp_costs") == OLD["xp_costs"]
    hub.broken, hub.asked = set(), []
    assert (await neu.refresh(force=True))["下载文件"] == 1
    assert [a for a in hub.asked if "/" in a] == ["items/WHEAT_GENERATOR_2.json"]


async def test_offline_waits_a_day(hub):
    hub.offline = True
    with pytest.raises(APIError):
        await neu.refresh()
    left = (await pc.get_json(neu.STATE_KEY))["next"] - neu.time.time()
    assert neu.RETRY - 60 < left <= neu.RETRY and not await neu.due()


async def test_new_deploy_rebuilds_without_asking_github(hub, monkeypatch):
    _edit(hub, "items/WHEAT_GENERATOR_1.json", lambda d: d.update(recipe={"A1": "WHEAT:3"}))
    await neu.refresh()
    monkeypatch.setattr(gamedata, "shipped_mark", lambda name: "new")  # 部署了新的游戏资料
    gamedata._live.cache_clear()
    assert gamedata.load("xp_costs") == OLD["xp_costs"]  # 先用部署的那一份
    hub.asked = []
    assert await neu.due() and (await neu.refresh())["更新的资料"] == ["xp_costs"] and hub.asked == []
    assert gamedata.load("xp_costs")["minions"]["WHEAT"]["tiers"][0] == {"WHEAT": 3} and not await neu.due()


def test_broken_live_file_is_ignored(hub):
    gamedata.LIVE.mkdir()
    (gamedata.LIVE / "trees.json").write_text("{", encoding="utf-8")
    assert gamedata.load("trees") == OLD["trees"]


def test_problems_catches_missing_parts():
    assert neu_build.problems(OLD, OLD) == []
    new = copy.deepcopy(OLD)
    new["xp_costs"]["minions"]["WHEAT"]["tiers"] = [None] * 12
    new["trees"]["hotm"] = {}
    assert len(neu_build.problems(new, OLD)) == 2


def test_minion_cap_follows_the_items():
    """NEU 的 misc.json 把 Copper 写成 11 级，实际有 12 级。"""
    assert SEED["files"]["constants/misc.json"][1]["minions"]["COPPER_GENERATOR"] == 11
    assert len(neu.build(SEED, OLD)["xp_costs"]["minions"]["COPPER"]["tiers"]) == 12
    new = copy.deepcopy(OLD)
    new["xp_costs"]["minions"]["COPPER"]["tiers"].pop()
    assert neu_build.problems(new, OLD) == ["Copper Minion 少了几级"]


async def test_both_download_places_are_tried(monkeypatch):
    asked = []

    async def request(client, method, url, **_):
        asked.append(url)
        if len(asked) == 1:
            raise APIError("中断")
        return SimpleNamespace(content=b"{}")

    monkeypatch.setattr(neu._api, "request", request)
    monkeypatch.setattr(neu, "http_manager", SimpleNamespace(client=None))
    assert await neu.raw_file("constants/misc.json", neu.checksum(b"{}")) == b"{}" and len(asked) == 2
    with pytest.raises(APIError, match="不完整"):  # 内容和校验码不同时不采用
        await neu.raw_file("constants/misc.json", "0")
    assert os.path.basename(neu.SEED) == "neu.json.gz"

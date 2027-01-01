"""NEU 资料库（NotEnoughUpdates-REPO）的下载和自动更新。整理成游戏资料的方法见 skyblock/neu_build.py。

服务器按流量计费，GitHub 又常常中断，所以：
    - 每 7 天问一次有没有新版本（不到 1 KB），没有就不下载
    - 有新版本时先看文件清单（约 400 KB），只下载会用到、而且内容变了的文件（每个 1 到几 KB）
    - 已经下载的都保存，中断后下次接着做；内容和 GitHub 的校验码不同时不采用
    - Hypixel 官方物品表用机器人本来就会同步的那一份，不另外下载

app/gamedata/neu.json.gz 是随程序部署的原始文件，服务器不用从头下载。更新的结果放在 data/gamedata/，
由 gamedata.load 优先使用；检查不通过时保留旧的。部署了新的游戏资料后，会用已有的原始文件重新整理，不下载。
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import structlog

from app import gamedata
from app.core import persistent_cache as pc
from app.core.config.settings import settings
from app.core.cpu import run_cpu
from app.core.exceptions import APIError
from app.core.http_client import APIClient, http_manager
from app.services.skyblock import neu_build

logger = structlog.get_logger("neu")

_REPO = "NotEnoughUpdates/NotEnoughUpdates-REPO"
_PLACES = (f"https://raw.githubusercontent.com/{_REPO}/master/", f"https://cdn.jsdelivr.net/gh/{_REPO}@master/")
SEED = Path(gamedata.__file__).parent / "neu.json.gz"
STATE_KEY, OFFICIAL_KEY = "neu:state", "neu:official"
EVERY, RETRY = 7 * 86400, 86400  # 正常隔多久问一次、失败后隔多久再试（秒）
_WORKERS = 4

_api = APIClient(name="neu", base_url="https://api.github.com", rate=8, burst=4, timeout=30, max_retries=2, headers={"User-Agent": "Mozilla/5.0 (compatible; generic-client/1.0)"})
_lock = asyncio.Lock()


# ---------- 原始文件 ----------
def read_store(path: Path) -> dict[str, Any]:
    """{tree: [constants 的校验码, items 的校验码], official: 官方护符资料, files: {路径: [校验码, 内容]}, time: 什么时候下载的}"""
    try:
        return json.loads(gzip.decompress(path.read_bytes()))
    except (OSError, ValueError, EOFError):
        return {"tree": [], "official": {}, "files": {}}


def _newest(live: Path) -> dict[str, Any]:
    """自己下载的和随程序部署的，用比较新的那一份。"""
    return max(read_store(live), read_store(SEED), key=lambda s: s.get("time", 0))


def _replace(path: Path, raw: bytes) -> None:
    """写完整个文件才替换，中途断电也不会留下一半的内容。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_bytes(raw)
    os.replace(temp, path)


def write_store(path: Path, store: dict[str, Any]) -> None:
    _replace(path, gzip.compress(json.dumps(store, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 9, mtime=0))


def checksum(raw: bytes) -> str:
    """git 给这份内容的校验码。"""
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()


async def tree(sha: str) -> list[dict[str, Any]]:
    headers = {"Authorization": f"Bearer {settings.github_token}"} if settings.github_token else None
    resp = await _api.request(http_manager.client, "GET", f"https://api.github.com/repos/{_REPO}/git/trees/{sha}", headers=headers)
    if resp.status_code != 200:
        raise APIError("GitHub 每小时的查询次数已用完，稍后会再试" if resp.status_code in (403, 429) else f"GitHub 返回 HTTP {resp.status_code}")
    return (await run_cpu(json.loads, resp.content))["tree"]


async def raw_file(path: str, sha: str) -> bytes:
    error: Exception = APIError(f"NEU 文件 {path} 的内容不完整")
    for place in _PLACES:
        try:
            raw = (await _api.request(http_manager.client, "GET", place + path)).content
        except APIError as e:
            error = e
            continue
        if checksum(raw) == sha:
            return raw
    raise error


async def latest() -> dict[str, str]:
    """现在的 {constants: 校验码, items: 校验码}，回应不到 1 KB。"""
    return {t["path"]: t["sha"] for t in await tree("master") if t["path"] in ("constants", "items")}


async def download(store: dict[str, Any], path: Path, top: dict[str, str]) -> int:
    """把 store 更新到最新，写进 path，返回下载了几个文件。有文件失败时保存已经拿到的再报错。"""
    listed: dict[str, str] = {}
    for n, folder in enumerate(("constants", "items")):
        if store["tree"][n : n + 1] == [top[folder]] and store.get("ids") == sorted(store["official"]):
            listed |= {p: sha for p, (sha, _) in store["files"].items() if p.startswith(folder)}
        else:
            listed |= {f"{folder}/{t['path']}": t["sha"] for t in await tree(top[folder])}
    need = {p: sha for p, sha in listed.items() if neu_build.wanted(p, store["official"])}
    todo = [p for p, sha in need.items() if store["files"].get(p, [""])[0] != sha]
    count, got, errors = len(todo), [], []

    async def work() -> None:
        while todo and len(errors) < 8:  # 连续失败说明网络不通，不再一个个试
            name = todo.pop()
            try:
                store["files"][name] = [need[name], neu_build.slim(name, json.loads(await raw_file(name, need[name])))]
                got.append(name)
                if len(got) % 100 == 0:  # 边下载边保存，进程中断也不会白下载
                    write_store(path, store)
                    logger.info("neu_progress", done=len(got), total=count)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{name}：{e}")

    await asyncio.gather(*(work() for _ in range(_WORKERS)))
    moved = store["tree"] != [top["constants"], top["items"]]
    if errors:
        store["tree"] = []  # 只拿到一部分，下次重新比对清单
    else:
        store["files"] = {p: store["files"][p] for p in sorted(need)}
        store["tree"], store["ids"] = [top["constants"], top["items"]], sorted(store["official"])
        store["time"] = int(time.time()) if count or moved or not store.get("time") else store["time"]
    if count or moved:
        await run_cpu(write_store, path, store)
    if errors:
        raise APIError(f"NEU 有 {count - len(got)} 个文件没有下载完，已保存其余 {len(got)} 个。{errors[0]}")
    return count


# ---------- 整理和替换 ----------
def build(store: dict[str, Any], old: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """整理并检查；有问题时抛 ValueError。"""
    new = neu_build.build(lambda path: (store["files"].get(path) or [None, None])[1], store["official"], old)
    new = json.loads(json.dumps(new))  # 和从文件读出来的写法一致，才能比较有没有变化
    if bad := neu_build.problems(new, old):
        raise ValueError(f"新资料没有通过检查，保留旧的：{'；'.join(bad[:5])}")
    return new


def _apply(store: dict[str, Any]) -> list[str]:
    """写进 data/gamedata/，返回有变化的文件名。"""
    old = {n: gamedata.shipped(n) for n in neu_build.NAMES}
    new, now = build(store, old), {n: gamedata.load(n) for n in neu_build.NAMES}
    for name, data in new.items():
        body = {"base": gamedata.shipped_mark(name), "data": data}
        _replace(gamedata.LIVE / f"{name}.json", json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return [n for n in neu_build.NAMES if new[n] != now[n]]


def _marks() -> str:
    return " ".join(gamedata.shipped_mark(n) for n in neu_build.NAMES)


def _stale(state: dict[str, Any]) -> bool:
    """部署了新的游戏资料，需要重新整理。同一份资料整理失败过就不再试。"""
    return (gamedata.LIVE / "neu.json.gz").exists() and state.get("bad") != _marks() and any(not gamedata.is_live(n) for n in neu_build.NAMES)


async def due() -> bool:
    state = (await pc.get_json(STATE_KEY)) or {}
    return time.time() >= state.get("next", 0) or _stale(state)


async def refresh(force: bool = False) -> dict[str, Any]:
    """检查并更新。force：不管到没到时间都问一次 GitHub。"""
    async with _lock:
        live, state = gamedata.LIVE / "neu.json.gz", (await pc.get_json(STATE_KEY)) or {}
        ask = force or time.time() >= state.get("next", 0)
        stale = _stale(state)
        if not ask and not stale:
            return {"结果": "未到检查时间"}
        if ask:  # 先记下来：中途失败时，一天后再试
            state["next"] = time.time() + RETRY
            await pc.set_json(STATE_KEY, state)
        got = 0
        store: dict[str, Any] | None = None
        if ask:
            top = await latest()
            if not stale and state.get("tree") == [top["constants"], top["items"]]:
                await pc.set_json(STATE_KEY, {**state, "next": time.time() + EVERY, "checked": time.time()})
                return {"结果": "已是最新，没有下载"}
            store = await run_cpu(_newest, live)
            store["official"] = (await pc.get_json(OFFICIAL_KEY)) or store["official"]
            got = await download(store, live, top)
        try:
            changed = await run_cpu(_apply, store or await run_cpu(_newest, live))
        except ValueError:
            await pc.set_json(STATE_KEY, {**state, "bad": _marks()})
            raise
        if store:
            await pc.set_json(STATE_KEY, {"next": time.time() + EVERY, "checked": time.time(), "tree": store["tree"], "updated": time.time() if changed else state.get("updated")})
        logger.info("neu_updated", files=got, changed=changed)
        return {"结果": "已更新" if changed else "内容没有变化", "下载文件": got, "更新的资料": changed}

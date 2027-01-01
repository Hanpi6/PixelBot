"""/latest mod：订阅的 GitHub、Modrinth 项目现在的最新版本。"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog

from app.core.cache import AsyncTTLCache
from app.core.timeutil import fmt_published
from app.services import subscriptions
from app.services.updates import github, modrinth

logger = structlog.get_logger("subscriptions.latest")

SOURCES = {"github": "GitHub", "modrinth": "Modrinth"}
LOADERS = {"neoforge": "NeoForge"}  # 其余的首字母大写即可
_cache: AsyncTTLCache[dict[str, Any]] = AsyncTTLCache(maxsize=256, default_ttl=600.0)


async def projects(target: tuple[str, str], *, every: bool = False) -> list[dict[str, Any]]:
    """推送到这个群或这个人的项目，私聊时也包含自己添加的；every 为全部。同一个项目只列一次。"""
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for s in await subscriptions.list_subscriptions(active_only=True):
        mine = target[0] == "private" and s["owner_qq"] == target[1]
        here = {"target_type": target[0], "target_id": target[1]} in s["targets"]
        if s["source"] in SOURCES and (every or mine or here):
            found.setdefault((s["source"], s["ref_id"].lower()), {"source": s["source"], "ref_id": s["ref_id"], "name": s["ref_name"] or s["ref_id"]})
    return sorted(found.values(), key=lambda p: (p["source"], p["name"].lower()))


def _version(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """items 新的在前。同一个版本常常按游戏版本分开发布，适用的游戏版本要合在一起。"""
    if not items:
        return None

    def number(i: dict[str, Any]) -> str:
        d = i["details"]
        return str(d.get("tag_name") or d.get("version_number") or d.get("name") or d.get("version_name") or "")

    first = items[0]
    same = [i["details"] for i in items if number(i) == number(first)]
    return {
        "version": number(first) or first["title"], "at": first["published_at"], "date": fmt_published(first["published_at"]) if first["published_at"] else "", "url": first["url"],
        "games": sorted({g for d in same for g in d.get("game_versions") or []}, key=_order), "loaders": sorted({LOADERS.get(x, x.title()) for d in same for x in d.get("loaders") or []}, key=str.lower),
    }  # fmt: skip


def _order(version: str) -> tuple[Any, ...]:
    return tuple((0, int(x), "") if x.isdigit() else (1, 0, x) for x in version.split("."))


def pick(items: list[dict[str, Any]]) -> dict[str, Any]:
    """最新的正式版，以及比它更新的测试版。"""
    items = sorted((i for i in items if i["published_at"]), key=lambda i: i["published_at"], reverse=True)
    release = _version([i for i in items if i["category"] != "prerelease"])
    beta = _version([i for i in items if i["category"] == "prerelease"])
    return {"release": release, "beta": beta if beta and (not release or beta["at"] > release["at"]) else None}


async def _fetch(source: str, ref: str) -> list[dict[str, Any]]:
    fetch, newest = (github.fetch_releases, github.latest_release) if source == "github" else (modrinth.fetch_versions, modrinth.latest_release)
    items = await fetch(ref)
    if items and all(i.category == "prerelease" for i in items):  # 测试版很多时，最近 10 个里没有正式版
        items = [*items, *await newest(ref)]
    return [vars(i) for i in items]


async def _read(p: dict[str, Any]) -> dict[str, Any]:
    key = f"{p['source']}:{p['ref_id'].lower()}"
    if (known := await _cache.get(key)) is not None:
        return {**p, **known}
    try:
        found = {**pick(await _fetch(p["source"], p["ref_id"])), "failed": False}
        await _cache.set(key, found)
    except Exception as e:  # noqa: BLE001
        logger.warning("latest_failed", project=key, error=repr(e))
        found = {**pick(await subscriptions.history_events(source=p["source"], ref_id=p["ref_id"], limit=50)), "failed": True}
    return {**p, **found}


async def read(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """每个项目的 release、beta（没有时为 None）和 failed（没有连上，用的是平时检查留下的记录）。最近更新的在前。"""
    found = await asyncio.gather(*(_read(p) for p in rows))
    at = [(max((v["at"].timestamp() for v in (p["release"], p["beta"]) if v), default=0), p) for p in found]
    return [p for _, p in sorted(at, key=lambda x: -x[0])]

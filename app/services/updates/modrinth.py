"""Modrinth 项目更新适配层（官方 API v2，遵守 User-Agent 与请求限速）。"""

from __future__ import annotations

import json
import re
from typing import Any

from app.core.cache import AsyncTTLCache
from app.core.config.settings import settings
from app.core.exceptions import APINotFoundError, APIError
from app.core.http_client import APIClient, http_manager
from app.services.updates.common import (
    UpdateItem,
    parse_iso,
    short_hash,
    strip_html,
    summarize_modrinth,
)


_modrinth_api = APIClient(
    name="modrinth_updates",
    base_url=settings.modrinth_api_base,
    rate=1.0,
    burst=2,
    timeout=20.0,
    max_retries=1,
    headers={"User-Agent": settings.modrinth_user_agent},
)

_project_cache: AsyncTTLCache[dict[str, Any]] = AsyncTTLCache(maxsize=128, default_ttl=86400)
_versions_cache: AsyncTTLCache[list[UpdateItem]] = AsyncTTLCache(maxsize=128, default_ttl=settings.updates_cache_ttl)
_MAX_RAW = 20000


def invalidate_cache() -> None:
    _project_cache.clear_nowait()
    _versions_cache.clear_nowait()


def parse_ref(raw: str) -> str:
    """支持项目 URL / 项目 ID / slug。"""
    s = (raw or "").strip()
    if not s:
        raise ValueError("Modrinth 项目标识不能为空")
    m = re.search(
        r"modrinth\.com/(?:mod|plugin|datapack|resourcepack|shader|modpack|project)/([^/?#]+)",
        s,
        re.I,
    )
    if m:
        return m.group(1).strip()
    if "://" in s:
        raise ValueError("无法识别的 Modrinth 链接（应形如 https://modrinth.com/mod/<slug>）")
    return s.strip("/")


async def resolve_project(ref: str, force: bool = False) -> dict[str, Any]:
    ident = parse_ref(ref)
    cache_key = ident.lower()
    if not force:
        cached = await _project_cache.get(cache_key)
        if cached is not None:
            return cached
    resp = await _modrinth_api.request(
        http_manager.client,
        "GET",
        f"{settings.modrinth_api_base}/v2/project/{ident}",
        expect_status={200, 404},
    )
    if resp.status_code == 404:
        raise APINotFoundError(f"Modrinth 项目不存在：{ident}")
    data = json.loads(resp.text)
    if not isinstance(data, dict) or not data.get("id"):
        raise APIError(f"Modrinth 项目响应异常：{ident}")
    project = {
        "id": data["id"],
        "slug": data.get("slug") or ident,
        "title": data.get("title") or ident,
        "description": data.get("description") or "",
        "project_type": data.get("project_type") or "mod",
        "loaders": data.get("loaders") or [],
        "game_versions": data.get("game_versions") or [],
    }
    await _project_cache.set(cache_key, project)
    await _project_cache.set(str(project["id"]).lower(), project)
    return project


async def latest_release(ref: str) -> list[UpdateItem]:
    """最新的几个正式版，同一个版本可能按游戏版本分成几个。"""
    return await fetch_versions(ref, release_only=True)


async def fetch_versions(ref: str, limit: int = 10, force: bool = False, *, release_only: bool = False) -> list[UpdateItem]:
    project = await resolve_project(ref)
    pid = project["id"]
    cache_key = f"versions:{pid}:{int(limit)}:{release_only}"
    if not force:
        cached = await _versions_cache.get(cache_key)
        if cached is not None:
            return cached
    resp = await _modrinth_api.request(
        http_manager.client,
        "GET",
        f"{settings.modrinth_api_base}/v2/project/{pid}/version",
        params={"limit": max(1, min(50, int(limit))), **({"version_type": "release"} if release_only else {})},
        expect_status={200},
    )
    versions = json.loads(resp.text)
    if not isinstance(versions, list):
        raise APIError("Modrinth 版本响应格式异常")
    items: list[UpdateItem] = []
    for v in versions:
        if not isinstance(v, dict) or not v.get("id"):
            continue
        vid = str(v["id"])
        vtype = str(v.get("version_type") or "release")
        game_versions = sorted(str(x) for x in (v.get("game_versions") or []))
        loaders = sorted(str(x) for x in (v.get("loaders") or []))
        changelog = str(v.get("changelog") or "")
        files = [
            {
                "filename": f.get("filename"),
                "url": f.get("url"),
                "size": f.get("size"),
                "primary": f.get("primary"),
            }
            for f in (v.get("files") or [])
            if isinstance(f, dict)
        ]
        fp = short_hash(
            strip_html(changelog), ",".join(game_versions), ",".join(loaders), vtype,
            ",".join(str(f.get("filename") or "") for f in files), length=10,
        )
        published = parse_iso(v.get("date_published"))
        category = "new_version" if vtype == "release" else "prerelease"
        title = f"{project['title']} {v.get('name') or v.get('version_number') or vid}"
        items.append(
            UpdateItem(
                source="modrinth",
                ref_id=pid,
                event_key=f"v:{vid}:{fp}",
                category=category,
                title=title,
                summary=summarize_modrinth(project["title"], v, published),
                raw_content=changelog[:_MAX_RAW],
                url=f"https://modrinth.com/{project['project_type']}/{project['slug']}/version/{vid}",
                published_at=published,
                details={
                    "project_id": pid,
                    "project_title": project["title"],
                    "project_slug": project["slug"],
                    "project_type": project["project_type"],
                    "version_id": vid,
                    "version_number": v.get("version_number"),
                    "version_name": v.get("name"),
                    "version_type": vtype,
                    "game_versions": game_versions,
                    "loaders": loaders,
                    "files": files,
                    "fingerprint": fp,
                    "changelog": strip_html(changelog)[:600],
                    "raw_version": {
                        k: v.get(k)
                        for k in ("id", "name", "version_number", "version_type", "date_published", "game_versions", "loaders")
                    },
                },
            )
        )
    await _versions_cache.set(cache_key, items)
    return items

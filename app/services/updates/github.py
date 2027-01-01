"""GitHub 仓库 Release / Pre-release 适配层（官方 REST API，支持 Token 与 ETag 条件请求）。"""

from __future__ import annotations

import json
import re
from typing import Any

from app.core.config.settings import settings
from app.core.exceptions import APINotFoundError, APIError
from app.core.http_client import APIClient, http_manager
from app.services.updates.common import (
    UpdateItem,
    parse_iso,
    summarize_github,
)


_github_api = APIClient(
    name="github_updates",
    base_url=settings.github_api_base,
    rate=1.0,
    burst=2,
    timeout=20.0,
    max_retries=1,
    headers={"User-Agent": settings.modrinth_user_agent},
)

# 进程内 ETag/结果缓存：304 时复用上次结果，节省 GitHub API 配额与流量
_etag_cache: dict[str, str] = {}
_items_cache: dict[str, list[UpdateItem]] = {}
_MAX_RAW = 20000


def invalidate_cache() -> None:
    _etag_cache.clear()
    _items_cache.clear()


def parse_ref(raw: str) -> tuple[str, str]:
    """解析仓库 URL 或 owner/repo。"""
    s = (raw or "").strip()
    if not s:
        raise ValueError("GitHub 仓库不能为空")
    m = re.search(r"github\.com[/:]([^/]+)/([^/#?]+)", s, re.I)
    if m:
        owner, repo = m.group(1), m.group(2)
    elif "/" in s and "://" not in s:
        owner, repo = s.split("/", 1)
    else:
        raise ValueError("无法识别的 GitHub 仓库（支持 URL 或 owner/repo）")
    repo = repo[:-4] if repo.lower().endswith(".git") else repo
    owner, repo = owner.strip(), repo.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", owner) or not re.fullmatch(r"[A-Za-z0-9_.-]+", repo):
        raise ValueError("GitHub owner/repo 含非法字符")
    return owner, repo


def _headers() -> dict[str, str]:
    h = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": settings.github_api_version,
    }
    if settings.github_token:
        h["Authorization"] = f"Bearer {settings.github_token}"
    return h


def _release(rel: Any, owner: str, repo: str) -> UpdateItem | None:
    """GitHub 的一个 Release；草稿和格式不对的返回 None。"""
    if not isinstance(rel, dict) or rel.get("draft"):
        return None
    key, rid = f"{owner}/{repo}".lower(), str(rel.get("id") or rel.get("tag_name") or "")
    if not rid:
        return None
    category = "prerelease" if rel.get("prerelease") else "release"
    published = parse_iso(rel.get("published_at") or rel.get("created_at"))
    tag = str(rel.get("tag_name") or "")
    name = str(rel.get("name") or tag)
    assets = [
        {
            "name": a.get("name"),
            "size": a.get("size"),
            "download_url": a.get("browser_download_url"),
            "content_type": a.get("content_type"),
        }
        for a in (rel.get("assets") or [])
        if isinstance(a, dict)
    ]
    return UpdateItem(
        source="github",
        ref_id=key,
        event_key=f"rel:{rid}",
        category=category,
        title=f"{owner}/{repo} {tag or name}".strip(),
        summary=summarize_github(key, rel, published, category),
        raw_content=str(rel.get("body") or "")[:_MAX_RAW],
        url=str(rel.get("html_url") or f"https://github.com/{owner}/{repo}/releases"),
        published_at=published,
        details={
            "release_id": rid,
            "tag_name": tag,
            "name": name,
            "prerelease": bool(rel.get("prerelease")),
            "assets": assets,
            "author": (rel.get("author") or {}).get("login") if isinstance(rel.get("author"), dict) else None,
        },
    )


async def fetch_releases(owner_repo: str, limit: int = 10, force: bool = False) -> list[UpdateItem]:
    owner, repo = parse_ref(owner_repo)
    key = f"{owner}/{repo}".lower()
    headers = _headers()
    etag = _etag_cache.get(key)
    if etag and not force:
        headers["If-None-Match"] = etag
    resp = await _github_api.request(
        http_manager.client,
        "GET",
        f"{settings.github_api_base}/repos/{owner}/{repo}/releases",
        params={"per_page": max(1, min(30, int(limit)))},
        headers=headers,
        expect_status={200, 304, 403, 404},
    )
    if resp.status_code == 404:
        raise APINotFoundError(f"GitHub 仓库不存在或无权限：{owner}/{repo}")
    if resp.status_code == 304:
        return list(_items_cache.get(key, []))
    if resp.status_code == 403:
        msg = ""
        try:
            msg = str((resp.json() or {}).get("message") or "")
        except Exception:  # noqa: BLE001
            msg = resp.text[:200]
        raise APIError(f"GitHub API 拒绝/限流：{msg or '403'}（可配置 GITHUB_TOKEN 提高限额）")
    data = json.loads(resp.text)
    if not isinstance(data, list):
        raise APIError("GitHub Releases 响应格式异常")
    new_etag = resp.headers.get("ETag")
    if new_etag:
        _etag_cache[key] = new_etag
    items = [it for rel in data if (it := _release(rel, owner, repo))]
    items = items[: max(1, int(limit))]
    _items_cache[key] = items
    return items


async def latest_release(owner_repo: str) -> list[UpdateItem]:
    """最新的正式版（不含预发布）。没有正式版时返回空的。"""
    owner, repo = parse_ref(owner_repo)
    resp = await _github_api.request(
        http_manager.client, "GET", f"{settings.github_api_base}/repos/{owner}/{repo}/releases/latest", headers=_headers(), expect_status={200, 404}
    )
    found = _release(json.loads(resp.text), owner, repo) if resp.status_code == 200 else None
    return [found] if found else []


async def resolve_repo(ref: str, force: bool = False) -> dict[str, Any]:
    owner, repo = parse_ref(ref)
    key = f"{owner}/{repo}".lower()
    resp = await _github_api.request(
        http_manager.client,
        "GET",
        f"{settings.github_api_base}/repos/{owner}/{repo}",
        headers=_headers(),
        expect_status={200, 403, 404},
    )
    if resp.status_code == 404:
        raise APINotFoundError(f"GitHub 仓库不存在：{owner}/{repo}")
    if resp.status_code == 403:
        raise APIError("GitHub API 限流或拒绝访问（可配置 GITHUB_TOKEN）")
    data = json.loads(resp.text)
    return {
        "ref_id": key,
        "name": str(data.get("full_name") or f"{owner}/{repo}"),
        "description": data.get("description") or "",
        "stars": data.get("stargazers_count"),
        "html_url": data.get("html_url") or f"https://github.com/{owner}/{repo}",
    }

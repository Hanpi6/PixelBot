"""Minecraft Java Edition 版本更新适配层（Mojang 官方 launcher content）。"""

from __future__ import annotations

import json

from app.core.cache import AsyncTTLCache
from app.core.config.settings import settings
from app.core.http_client import APIClient, http_manager
from app.services.updates.common import (
    UpdateItem,
    parse_iso,
    strip_html,
    summarize_minecraft,
)

_notes_api = APIClient(
    name="minecraft_updates",
    base_url="https://launchercontent.mojang.com",
    rate=0.5,
    burst=1,
    timeout=25.0,
    max_retries=1,
    headers={"User-Agent": settings.modrinth_user_agent},
)
_content_api = APIClient(
    name="minecraft_patch_content",
    base_url="https://launchercontent.mojang.com",
    rate=3.0,
    burst=4,
    timeout=20.0,
    max_retries=1,
    headers={"User-Agent": settings.modrinth_user_agent},
)

_cache: AsyncTTLCache[list[UpdateItem]] = AsyncTTLCache(maxsize=4, default_ttl=settings.updates_cache_ttl)
_MAX_BODY_FETCH = 5
_MAX_RAW = 20000


def invalidate_cache() -> None:
    _cache.clear_nowait()


def classify_version(version: str, raw_type: str) -> str:
    v = (version or "").lower()
    if "-pre" in v or v.endswith("pre"):
        return "pre-release"
    if "-rc" in v or "release-candidate" in v:
        return "rc"
    t = (raw_type or "").lower()
    if t == "snapshot":
        return "snapshot"
    if t == "release":
        return "release"
    if "pre" in t:
        return "pre-release"
    return t or "release"


def _article_url(version: str, content_path: str | None) -> str:
    if content_path:
        return f"{settings.mc_patch_content_base}/{content_path}"
    return "https://www.minecraft.net/en-us/download"


async def _fetch_detail(content_path: str | None) -> tuple[str, str]:
    """获取单版本官方正文（约 1~5KB），返回 (html, text)。失败返回空，不阻塞。"""
    if not content_path:
        return "", ""
    try:
        resp = await _content_api.request(
            http_manager.client,
            "GET",
            f"{settings.mc_patch_content_base}/{content_path}",
            expect_status={200},
        )
        data = json.loads(resp.text)
        body = str(data.get("body") or "")
        return body[:_MAX_RAW], strip_html(body)
    except Exception:  # noqa: BLE001
        return "", ""


async def fetch_versions(force: bool = False, limit: int = 10) -> list[UpdateItem]:
    """抓取最新版本（release / snapshot / pre-release / rc），正文仅拉前 5 个版本。"""
    key = f"java:{int(limit)}"
    if not force:
        cached = await _cache.get(key)
        if cached is not None:
            return cached
    resp = await _notes_api.request(
        http_manager.client,
        "GET",
        settings.mc_patch_notes_url,
        expect_status={200},
    )
    data = json.loads(resp.text)
    entries = [e for e in (data.get("entries") or []) if isinstance(e, dict)]
    # 按日期倒序（缺失日期排后）
    entries.sort(key=lambda e: parse_iso(e.get("date")) or 0, reverse=True)
    items: list[UpdateItem] = []
    for idx, entry in enumerate(entries[: max(1, min(30, int(limit)))]):
        version = str(entry.get("version") or entry.get("id") or "").strip()
        if not version:
            continue
        category = classify_version(version, str(entry.get("type") or ""))
        published = parse_iso(entry.get("date"))
        title = str(entry.get("title") or f"Minecraft: Java Edition {version}")
        short_text = str(entry.get("shortText") or "")
        content_path = entry.get("contentPath")
        raw_html, body_text = ("", "")
        if idx < _MAX_BODY_FETCH and content_path:
            raw_html, body_text = await _fetch_detail(str(content_path))
        raw_content = raw_html or short_text
        summary = summarize_minecraft(
            version, category, published, short_text, body_text or short_text
        )
        items.append(
            UpdateItem(
                source="minecraft",
                ref_id="java",
                event_key=f"mc:{version}",
                category=category,
                title=title,
                summary=summary,
                raw_content=raw_content[:_MAX_RAW],
                url=_article_url(version, str(content_path) if content_path else None),
                published_at=published,
                details={
                    "version": version,
                    "type": entry.get("type"),
                    "content_path": content_path,
                    "short_text": short_text[:500],
                    "image": entry.get("image"),
                },
            )
        )
        if len(items) >= limit:
            break
    await _cache.set(key, items)
    return items

"""Hypixel 官方更新与服务器状态适配层。

数据源（均不是本仓库托管）：
- SkyBlock 官方新闻/更新：Hypixel API `GET /v2/skyblock/news`（约 400B，官方仅给标题/日期/链接，无正文）
- 服务器状态/事故/维护公告：Hypixel Statuspage `summary.json`（约 2.4KB，公开无鉴权）

如实说明的数据限制：
- Hypixel 官方 API 没有公开的 Alpha 更新日志接口；只有新闻条目标题/链接含 "Alpha" 时归类为 alpha
- SkyBlock 版本号：公开资源接口 `/v2/resources/skyblock/collections` 里的 version（压缩后约 11KB，不需要密钥）
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from app.core import persistent_cache as pc
from app.core.cache import AsyncTTLCache
from app.core.config.settings import settings
from app.core.exceptions import APIError
from app.core.http_client import APIClient, http_manager
from app.core.timeutil import from_ms
from app.services.hypixel.public import fetch_public
from app.services.updates.common import (
    UpdateItem,
    parse_human_date,
    parse_iso,
    short_hash,
    summarize_hypixel_news,
    summarize_status,
)


_hypixel_api = APIClient(
    name="hypixel_updates",
    base_url=settings.hypixel_api_base,
    rate=0.5,
    burst=1,
    timeout=20.0,
    max_retries=1,
    headers={"User-Agent": settings.modrinth_user_agent},
)
_status_api = APIClient(
    name="hypixel_statuspage",
    base_url="https://status.hypixel.net",
    rate=0.5,
    burst=1,
    timeout=20.0,
    max_retries=1,
    headers={"User-Agent": settings.modrinth_user_agent},
)

_news_cache: AsyncTTLCache[list[UpdateItem]] = AsyncTTLCache(maxsize=2, default_ttl=settings.updates_cache_ttl)
_status_cache: AsyncTTLCache[list[UpdateItem]] = AsyncTTLCache(maxsize=2, default_ttl=settings.updates_cache_ttl)
_VERSION_KEY = "skyblock:version"
_INDICATOR_KEY = "hypixel:status_indicator"  # 上一次定时检查看到的状态，重启后还在


def invalidate_cache() -> None:
    _news_cache.clear_nowait()
    _status_cache.clear_nowait()


async def fetch_news(force: bool = False) -> list[UpdateItem]:
    """抓取 Hypixel SkyBlock 官方新闻/更新（官方 API，约 400B/次）。"""
    if not force:
        cached = await _news_cache.get("skyblock_news")
        if cached is not None:
            return cached
    if not settings.hypixel_api_key:
        raise APIError("Hypixel API Key 未配置")
    resp = await _hypixel_api.request(
        http_manager.client,
        "GET",
        f"{settings.hypixel_api_base}/v2/skyblock/news",
        headers={"API-Key": settings.hypixel_api_key},
        expect_status={200, 400, 403},
    )
    if resp.status_code != 200:
        data = _safe_json(resp)
        raise APIError(f"Hypixel 新闻接口失败：{data.get('cause', resp.status_code)}")
    data = json.loads(resp.text)
    if not data.get("success"):
        raise APIError(f"Hypixel 新闻接口返回失败：{data.get('cause', '未知')}")
    items: list[UpdateItem] = []
    for raw in data.get("items") or []:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "").strip()
        link = str(raw.get("link") or "").strip()
        date_text = str(raw.get("text") or "").strip()
        if not title and not link:
            continue
        published = parse_human_date(date_text)
        category = "alpha" if ("alpha" in title.lower() or "alpha" in link.lower()) else "release"
        thread_id = link.rstrip("/").split("/")[-1] if link else ""
        event_key = f"news:{thread_id or short_hash(title, date_text, length=16)}"
        summary = summarize_hypixel_news(raw, published, category)
        items.append(
            UpdateItem(
                source="hypixel",
                ref_id="skyblock_news",
                event_key=event_key,
                category=category,
                title=title or "Hypixel SkyBlock 更新",
                summary=summary,
                raw_content=json.dumps(raw, ensure_ascii=False),
                url=link,
                published_at=published,
                details={"material": (raw.get("item") or {}).get("material"), "date_text": date_text},
            )
        )
    await _news_cache.set("skyblock_news", items)
    return items


async def fetch_version() -> list[UpdateItem]:
    """SkyBlock 现在的版本号，例如 0.28.0.15。换了版本号时标题写成「旧 → 新」。"""
    saved = await pc.get_json(_VERSION_KEY) or {}
    _, data = await fetch_public("/v2/resources/skyblock/collections")
    version = str(data.get("version") or "").strip()
    if not version:
        raise APIError("Hypixel 没有返回 SkyBlock 版本号")
    if version != saved.get("version"):
        saved = {"version": version, "previous": saved.get("version") or "", "at": data.get("lastUpdated")}
        await pc.set_json(_VERSION_KEY, saved, ttl=None)
    version, previous = saved["version"], saved["previous"]
    return [
        UpdateItem(
            source="skyblock_version",
            ref_id="skyblock_version",
            event_key=f"version:{version}",
            category="version",
            title=f"SkyBlock {previous} → {version}" if previous else f"SkyBlock {version}",
            summary=f"SkyBlock 版本号变成 {version}",
            published_at=from_ms(saved.get("at")),
            details={"version": version, "previous": previous},
        )
    ]


async def fetch_status(force: bool = False) -> list[UpdateItem]:
    """抓取 Hypixel Statuspage（事故、计划维护、组件异常与恢复）。

    force 是有人手动查看，不更新「上一次的状态」，否则定时检查会漏掉恢复的消息。
    """
    if not force:
        cached = await _status_cache.get("status")
        if cached is not None:
            return cached
    resp = await _status_api.request(
        http_manager.client,
        "GET",
        settings.hypixel_status_url,
        expect_status={200},
    )
    data = json.loads(resp.text)
    page = data.get("page") or {}
    status_obj = data.get("status") or {}
    indicator = str(status_obj.get("indicator") or "none")
    description = str(status_obj.get("description") or "")
    page_updated = page.get("updated_at")
    before = None if force else (await pc.get_json(_INDICATOR_KEY) or {}).get("indicator")
    items: list[UpdateItem] = []

    for inc in data.get("incidents") or []:
        if not isinstance(inc, dict):
            continue
        updates = inc.get("incident_updates") or []
        latest: dict[str, Any] = {}
        if updates:
            latest = max(
                (u for u in updates if isinstance(u, dict)),
                key=lambda u: parse_iso(u.get("display_at") or u.get("updated_at") or u.get("created_at")) or datetime.min,
                default={},
            )
        inc_id = str(inc.get("id") or "")
        upd_id = str(latest.get("id") or "initial")
        inc_status = str(latest.get("status") or inc.get("status") or "investigating")
        name = str(inc.get("name") or "Hypixel 服务事故")
        body = str(latest.get("body") or inc.get("name") or "")
        published = parse_iso(latest.get("display_at") or latest.get("updated_at") or inc.get("created_at"))
        items.append(
            UpdateItem(
                source="hypixel_status",
                ref_id="status",
                event_key=f"incident:{inc_id}:{upd_id}:{inc_status}",
                category="incident",
                title=f"{name} [{inc_status}]",
                summary=summarize_status(name, body, inc_status),
                raw_content=json.dumps(inc, ensure_ascii=False)[:20000],
                url=str(inc.get("shortlink") or "https://status.hypixel.net"),
                published_at=published,
                details={"incident_id": inc_id, "update_id": upd_id, "status": inc_status, "impact": inc.get("impact")},
            )
        )

    for mnt in data.get("scheduled_maintenances") or []:
        if not isinstance(mnt, dict):
            continue
        mid = str(mnt.get("id") or "")
        name = str(mnt.get("name") or "Hypixel 计划维护")
        mstatus = str(mnt.get("status") or "scheduled")
        body = ""
        updates = mnt.get("incident_updates") or []
        if updates:
            latest_m = max(
                (u for u in updates if isinstance(u, dict)),
                key=lambda u: parse_iso(u.get("display_at") or u.get("updated_at") or u.get("created_at")) or datetime.min,
                default={},
            )
            body = str(latest_m.get("body") or "")
        published = parse_iso(mnt.get("scheduled_for") or mnt.get("updated_at") or mnt.get("created_at"))
        items.append(
            UpdateItem(
                source="hypixel_status",
                ref_id="status",
                event_key=f"maintenance:{mid}:{mstatus}:{mnt.get('scheduled_for')}",
                category="maintenance",
                title=f"{name} [{mstatus}]",
                summary=summarize_status(name, body, mstatus),
                raw_content=json.dumps(mnt, ensure_ascii=False)[:20000],
                url=str(mnt.get("shortlink") or "https://status.hypixel.net"),
                published_at=published,
                details={"maintenance_id": mid, "status": mstatus, "scheduled_for": mnt.get("scheduled_for")},
            )
        )

    if indicator != "none":
        items.append(
            UpdateItem(
                source="hypixel_status",
                ref_id="status",
                event_key=f"overall:{indicator}:{page_updated}",
                category="status",
                title=f"Hypixel 全服状态：{description or indicator}",
                summary=f"Hypixel 全服状态指示变为 {indicator}：{description}。",
                raw_content=json.dumps(status_obj, ensure_ascii=False),
                url=str(page.get("url") or "https://status.hypixel.net"),
                published_at=parse_iso(page_updated) or parse_iso(page.get("updated_at")),
                details={"indicator": indicator, "description": description},
            )
        )
    elif before and before != "none":
        # 从异常恢复到正常：发一次恢复通知
        items.append(
            UpdateItem(
                source="hypixel_status",
                ref_id="status",
                event_key=f"overall:recovered:{page_updated}",
                category="status",
                title="Hypixel 全服状态恢复：All Systems Operational",
                summary=f"Hypixel 全服状态已恢复（此前指示 {before}，当前 {description or 'All Systems Operational'}）。",
                raw_content=json.dumps(status_obj, ensure_ascii=False),
                url=str(page.get("url") or "https://status.hypixel.net"),
                published_at=parse_iso(page_updated),
                details={"indicator": indicator, "previous": before},
            )
        )
    if not force and indicator != before:
        await pc.set_json(_INDICATOR_KEY, {"indicator": indicator}, ttl=None)

    for comp in data.get("components") or []:
        if not isinstance(comp, dict):
            continue
        cstatus = str(comp.get("status") or "operational")
        if cstatus == "operational":
            continue
        cname = str(comp.get("name") or comp.get("id") or "Hypixel 组件")
        cid = str(comp.get("id") or "")
        items.append(
            UpdateItem(
                source="hypixel_status",
                ref_id="status",
                event_key=f"component:{cid}:{cstatus}:{comp.get('updated_at')}",
                category="status",
                title=f"Hypixel 组件异常：{cname} [{cstatus}]",
                summary=f"Hypixel 组件 {cname} 状态为 {cstatus}（更新于 {comp.get('updated_at') or '未知'}）。",
                raw_content=json.dumps(comp, ensure_ascii=False),
                url=str(page.get("url") or "https://status.hypixel.net"),
                published_at=parse_iso(comp.get("updated_at")),
                details={"component": cname, "status": cstatus},
            )
        )

    if not force:
        await _status_cache.set("status", items)
    return items


def _safe_json(resp: Any) -> dict[str, Any]:
    try:
        data = json.loads(resp.text)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}

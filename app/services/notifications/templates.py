"""更新推送的内容。

一条推送只回答三件事：什么东西更新了、是哪种更新、去哪里看。
正文不放进来，点开链接就能看原文。版式在后台「回复文案」的 update.push 修改。
"""

from __future__ import annotations

import re
from typing import Any

from app.core.timeutil import fmt_published, fmt_time, from_ms
from app.services import output_system as out
from app.services.skyblock import boards
from app.services.updates.common import clip, strip_html

ICONS = {"hypixel": "📰", "skyblock_version": "🏷", "hypixel_status": "🚧", "minecraft": "⛏", "modrinth": "🧩", "github": "🐙", "player": "👤", "firesale": "🔥", "forge": "⚒"}

# 推送内容的中文名称；QQ 指令和推送都用这一份，网页上的在 frontend/static/admin/labels.js
EVENT_LABELS: dict[str, dict[str, str]] = {
    "hypixel": {"release": "SkyBlock 更新", "alpha": "SkyBlock Alpha 更新"},
    "skyblock_version": {"version": "SkyBlock 版本号变了"},
    "hypixel_status": {"incident": "故障", "maintenance": "维护", "status": "状态变化"},
    "minecraft": {"release": "Minecraft 正式版", "snapshot": "Minecraft 快照", "pre-release": "Minecraft 预发布版", "rc": "Minecraft 候选版"},
    "modrinth": {"new_version": "新版本", "prerelease": "测试版", "beta": "Beta 版", "alpha": "Alpha 版", "changelog": "更新日志修改", "tags": "适用版本修改"},
    "github": {"release": "新版本", "prerelease": "预发布版"},
    "firesale": {"sale": "Fire Sale"},
    "player": {"online": "上线", "offline": "下线"},
    "forge": {"done": "锻造完成"},
}
_STATUS = {
    "investigating": "正在调查", "identified": "已找到原因", "monitoring": "已修复，观察中", "resolved": "已解决", "postmortem": "已解决",
    "scheduled": "已安排", "in_progress": "进行中", "verifying": "确认中", "completed": "已完成",
    "degraded_performance": "速度变慢", "partial_outage": "部分无法使用", "major_outage": "无法使用", "under_maintenance": "维护中",
}  # fmt: skip


def event_label(source: str, event: str) -> str:
    return EVENT_LABELS.get(source, {}).get(event, event)


def versions_text(versions: list[str], limit: int = 3) -> str:
    """1.21.4、1.21.5、1.21.6 … 只列前几个。"""
    return "、".join(versions[:limit]) + (f" 等 {len(versions)} 个版本" if len(versions) > limit else "")


def _note(item: dict[str, Any]) -> str:
    d = item.get("details") or {}
    if item.get("source") == "modrinth":
        versions = sorted((str(v) for v in d.get("game_versions") or []), key=lambda v: [int(n) for n in re.findall(r"\d+", v)], reverse=True)
        loaders = "、".join(str(x).title() for x in d.get("loaders") or [])
        return "，".join(x for x in (f"支持 {versions_text(versions)}" if versions else "", loaders) if x)
    if item.get("source") == "firesale":
        return boards.push_note(d)
    if item.get("source") == "hypixel_status" and item.get("category") in ("incident", "maintenance"):
        # summary 末尾是公告原文，见 updates.common.summarize_status
        body = str(item.get("summary") or "").partition("公告内容（原文）：")[2]
        return clip(strip_html(body).replace("\n", " "), 100)
    return ""


def push_ctx(item: dict[str, Any], name: str = "") -> dict[str, Any]:
    source, category = str(item.get("source") or ""), str(item.get("category") or "")
    title = str(item.get("title") or "有新内容")
    kind = event_label(source, category)
    status = re.search(r"\s*\[([\w-]+)\]$", title)  # 状态页标题末尾的 [investigating]
    if status and source == "hypixel_status":
        title = title[: status.start()]
        kind += f"，{_STATUS.get(status[1], status[1])}"
    if source in ("modrinth", "github"):
        kind = f"{'Modrinth' if source == 'modrinth' else 'GitHub'} {kind}"
    elif source == "hypixel_status":
        kind = f"Hypixel {kind}"
    published = item.get("published_at")
    return {
        "icon": ICONS.get(source, "🔔"),
        "title": title,
        "kind": kind,
        "date": fmt_published(published) if published else "",
        "note": _note(item),
        "url": item.get("url") or "",
        "source": source,
        "name": name,
    }


async def _render_player(item: dict[str, Any], name: str) -> str:
    d, at = item.get("details") or {}, item.get("published_at")
    hours, minutes = divmod(int(d.get("minutes") or 0), 60)
    length = " ".join(x for x in (f"{hours} 小时" if hours else "", f"{minutes} 分钟" if minutes else "") if x)
    return await out.render("player.push", name=item.get("title") or name, online=item.get("category") != "offline", game=d.get("game") or "", duration=length, time=fmt_time(at) if at else "")


async def render_forge(player: str, jobs: list[dict[str, Any]]) -> str:
    """/forgenotify 和后台锻造监控共用的推送内容。jobs 见 extras.forge_jobs。"""
    items = [{"slot": j["slot"], "name": j["name"], "time": fmt_time(from_ms(j["end"]))} for j in jobs]
    return (await out.render("forge.push", player=player, items=items, count=len(items))).strip()[:1800]


async def render_update(item: dict[str, Any], name: str = "") -> str:
    if item.get("source") == "forge":  # 还没有完成过的，推送测试用示例的物品
        jobs = (item.get("details") or {}).get("items")
        return await render_forge(name, jobs) if jobs else (await out.render("forge.push", **{**out.sample_context("forge.push"), "player": name})).strip()
    if item.get("source") == "player":
        return (await _render_player(item, name)).strip()
    return (await out.render("update.push", **push_ctx(item, name))).strip()[:1800]

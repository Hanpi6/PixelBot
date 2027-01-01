"""更新订阅公共工具：事件结构、HTML 清洗、时间解析、中文摘要模板。"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.core.timeutil import fmt_published, fmt_time, utcnow, zone_name
from typing import Any

_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.I | re.S)


@dataclass
class UpdateItem:
    source: str
    ref_id: str
    event_key: str
    category: str
    title: str
    summary: str
    raw_content: str = ""
    url: str = ""
    published_at: datetime | None = None
    details: dict[str, Any] = field(default_factory=dict)

def parse_iso(value: Any) -> datetime | None:
    """解析 ISO8601（含 Z / 毫秒 / 时区）→ naive UTC。"""
    if not value:
        return None
    s = str(value).strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


_ORDINAL_RE = re.compile(r"(\d+)(st|nd|rd|th)", re.I)
_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}


def parse_human_date(value: Any) -> datetime | None:
    """解析 Hypixel news 的日期文本，如 '8th December 2026' → naive UTC 00:00。"""
    if not value:
        return None
    s = _ORDINAL_RE.sub(r"\1", str(value)).strip()
    parts = s.replace(",", "").split()
    if len(parts) != 3:
        return None
    try:
        day = int(parts[0])
        month = _MONTHS.get(parts[1].lower())
        year = int(parts[2])
        if not month:
            return None
        return datetime(year, month, day)
    except (TypeError, ValueError):
        return None


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = _SCRIPT_RE.sub(" ", raw)
    text = re.sub(r"<br\s*/?>|</p>|</li>|</h\d>|</tr>", "\n", text, flags=re.I)
    text = re.sub(r"<li[^>]*>", "\n- ", text, flags=re.I)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def clip(text: str, limit: int = 280) -> str:
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def short_hash(*parts: Any, length: int = 12) -> str:
    h = hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return h[:length]


def summarize_hypixel_news(item: dict[str, Any], published: datetime | None, category: str) -> str:
    title = str(item.get("title") or "").strip()
    date_text = str(item.get("text") or "").strip()
    kind = "Alpha 测试服更新" if category == "alpha" else "官方更新"
    extra = "（官方 API 未提供正文，仅给出标题/日期/原文链接）"
    date_s = fmt_published(published) if published else (date_text or "未知")
    return f"Hypixel SkyBlock {kind}：《{title}》，发布日期 {date_s}{extra}。"


def summarize_minecraft(
    version: str, category: str, published: datetime | None, short_text: str, body_text: str
) -> str:
    label = {
        "release": "正式版",
        "snapshot": "快照",
        "pre-release": "预发布版",
        "rc": "候选版",
    }.get(category, category)
    date_s = fmt_published(published) if published else "未知日期"
    head = f"Minecraft Java 版{label} {version} 已发布（{date_s}）。"
    excerpt = clip(body_text or short_text, 320)
    if excerpt:
        head += f" 官方更新内容节选（英文原文，未翻译）：{excerpt}"
    else:
        head += " 官方未提供摘要正文，详见原文链接。"
    return head


def summarize_modrinth(
    project_title: str, version: dict[str, Any], published: datetime | None
) -> str:
    vtype = str(version.get("version_type") or "release")
    label = {"release": "正式版", "beta": "Beta", "alpha": "Alpha"}.get(vtype, vtype)
    gv = ", ".join(version.get("game_versions") or []) or "未标注"
    loaders = ", ".join(version.get("loaders") or []) or "未标注"
    date_s = fmt_published(published) if published else "未知时间"
    name = version.get("name") or version.get("version_number") or version.get("id")
    s = f"Modrinth 项目《{project_title}》发布{label} {name}（{date_s}）；兼容 MC {gv}；加载器 {loaders}。"
    changelog = strip_html(str(version.get("changelog") or ""))
    if changelog:
        s += f" 更新日志节选（原文）：{clip(changelog, 240)}"
    return s


def summarize_github(owner_repo: str, release: dict[str, Any], published: datetime | None, category: str) -> str:
    kind = "Pre-release" if category == "prerelease" else "Release"
    tag = release.get("tag_name") or release.get("name") or ""
    name = release.get("name") or tag
    date_s = fmt_published(published) if published else "未知时间"
    s = f"GitHub 仓库 {owner_repo} 发布 {kind}：{name}（tag {tag}，{date_s}）。"
    body = strip_html(str(release.get("body") or ""))
    if body:
        s += f" Release Notes 节选（原文）：{clip(body, 240)}"
    assets = release.get("assets") or []
    if assets:
        s += f" 资产 {len(assets)} 个。"
    return s


def summarize_status(title: str, body: str, status: str) -> str:
    date_s = f"{fmt_time(utcnow())}（{zone_name()}）"
    s = f"Hypixel 状态公告：{title}（状态 {status}，抓取 {date_s}）。"
    if body:
        s += f" 公告内容（原文）：{clip(body, 260)}"
    return s

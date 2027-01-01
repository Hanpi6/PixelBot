"""对外网站的栏目：管理员在后台决定访客和普通用户能看到哪些内容。

新增一个栏目只需要：
1. 在 SECTIONS 里加一项
2. 在 frontend/static/portal/pages/ 放一个同名的 <key>.js
3. 接口用 app.api.routes.portal 里的 section("<key>") 做依赖，关闭栏目后接口会一起关闭
"""

from __future__ import annotations

import json
import time
from typing import Any

import app.database as db
from app.core import wording
from app.core.timeutil import utcnow
from app.database.models_auth import SystemSetting
from app.services import command_registry

# guest：访客默认能否看到；None 表示必须登录，后台也不能对访客开放
SECTIONS: list[dict[str, Any]] = [
    {"key": "docs", "label": "使用说明", "desc": "面向玩家的说明，和管理员后台的使用说明是分开的", "guest": True, "user": True},
    {"key": "commands", "label": "指令列表", "desc": "机器人的公开指令", "guest": True, "user": True},
    {"key": "link", "label": "账号绑定", "desc": "绑定自己的 QQ 和 Minecraft 账号", "guest": None, "user": True},
    {"key": "subs", "label": "我的订阅", "desc": "把更新推送到自己的 QQ", "guest": None, "user": True},
    {"key": "monitors", "label": "价格监控", "desc": "物品到价后推送到自己的 QQ", "guest": None, "user": True},
    {"key": "push", "label": "推送测试", "desc": "发送测试消息，查看最近的推送结果", "guest": None, "user": True},
]
_BY_KEY = {s["key"]: s for s in SECTIONS}
_SETTING_KEY = "portal_config"
_TTL = 5.0
_cache: tuple[float, dict[str, Any]] | None = None


def _merge(raw: dict[str, Any]) -> dict[str, Any]:
    saved = raw.get("sections") if isinstance(raw.get("sections"), dict) else {}
    sections = {}
    for s in SECTIONS:
        own = saved.get(s["key"]) if isinstance(saved.get(s["key"]), dict) else {}
        sections[s["key"]] = {
            "guest": bool(own.get("guest", s["guest"])) and s["guest"] is not None,
            "user": bool(own.get("user", s["user"])),
        }
    cats = {c["key"] for c in command_registry.CATEGORY_META}
    hidden = [c for c in raw.get("hidden_categories") or [] if c in cats]
    return {"sections": sections, "hidden_categories": hidden}


def invalidate() -> None:
    global _cache
    _cache = None


async def get_config() -> dict[str, Any]:
    global _cache
    now = time.monotonic()
    if _cache is not None and now - _cache[0] < _TTL:
        return _cache[1]
    async with db.async_session_factory() as session:
        row = await session.get(SystemSetting, _SETTING_KEY)
    try:
        raw = json.loads(row.value) if row is not None else {}
    except ValueError:
        raw = {}
    config = _merge(raw if isinstance(raw, dict) else {})
    _cache = (now, config)
    return config


async def save_config(raw: dict[str, Any]) -> dict[str, Any]:
    config = _merge(raw)
    async with db.async_session_factory() as session:
        row = await session.get(SystemSetting, _SETTING_KEY)
        if row is None:
            row = SystemSetting(key=_SETTING_KEY)
            session.add(row)
        row.value, row.updated_at = json.dumps(config, ensure_ascii=False), utcnow()
        await session.commit()
    invalidate()
    return config


async def visible(audience: str) -> list[str]:
    """audience：guest / user。返回可见栏目，按 SECTIONS 的顺序。"""
    sections = (await get_config())["sections"]
    return [s["key"] for s in SECTIONS if sections[s["key"]][audience]]


def describe(before: dict[str, Any], after: dict[str, Any]) -> str:
    """供操作记录使用的修改说明。"""
    parts = []
    for key, now in after["sections"].items():
        for audience, name in (("guest", "访客"), ("user", "普通用户")):
            if before["sections"][key][audience] != now[audience]:
                parts.append(f"{_BY_KEY[key]['label']}：{'显示' if now[audience] else '隐藏'}给{name}")
    labels = command_registry.CATEGORY_LABELS
    if before["hidden_categories"] != after["hidden_categories"]:
        names = "、".join(labels.get(c, c) for c in after["hidden_categories"])
        parts.append(f"不公开的指令分类：{names or '无'}")
    return "；".join(parts)


async def public_commands() -> dict[str, Any]:
    """公开的指令列表：只含已启用、普通人能用的指令，不暴露管理指令和内部标识。"""
    from app.services import custom_commands

    hidden = {"admin", *(await get_config())["hidden_categories"]}
    items = [
        {
            "name": c["name"],
            "aliases": c["aliases"],
            "category": c["category"],
            "summary": wording.swap(c["summary"]),
            "details": wording.swap_all(c["details"]),
            "params": c["params"],
            "usages": c["usages"],
            "examples": c["rendered_examples"],
            "subs": [{"usage": s["usage"], "desc": s["desc"]} for s in c["sub_flat"] if s["desc"]],
        }
        for c in await command_registry.list_commands_decorated()
        if c["enabled"] and c["permission"] in ("public", "owner") and c["category"] not in hidden and c["key"] not in command_registry.QUIET
    ]
    used = {i["category"] for i in items}
    custom = [] if "custom" in hidden else [
        {"trigger": c["trigger"], "description": c["description"]}
        for c in await custom_commands.list_commands()
        if c["is_enabled"] and not c["require_admin"]
    ]
    return {
        "items": items,
        "custom": custom,
        "categories": [{"key": c["key"], "label": c["label"]} for c in command_registry.CATEGORY_META if c["key"] in used],
        "notation": {"items": command_registry.NOTATION, "tip": command_registry.NOTATION_TIP},
    }

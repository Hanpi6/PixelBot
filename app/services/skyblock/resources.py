"""每天读取一次 Hypixel 官方技能资料：上限提高或新增技能时，不用改代码就会生效。"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import structlog

from app.core import persistent_cache as pc
from app.services.hypixel.public import fetch_public
from app.services.skyblock import leveling as lv

logger = structlog.get_logger("skyblock.resources")

_KEY = "skyblock:skill_resource"
_TTL = 24 * 3600
_RETRY = 1800
_next_check = 0.0
_task: asyncio.Task | None = None


async def _refresh() -> None:
    global _next_check
    try:
        saved = await pc.get_json(_KEY)
        if saved:
            lv.apply_official_skills(saved["skills"])
        if not saved or time.time() - float(saved.get("at") or 0) > _TTL:
            _, data = await fetch_public("/v2/resources/skyblock/skills")
            skills = {
                k: {"name": v.get("name"), "maxLevel": v.get("maxLevel"), "levels": [{"level": x["level"], "totalExpRequired": x["totalExpRequired"]} for x in v.get("levels") or []]}
                for k, v in (data.get("skills") or {}).items()
            }
            lv.apply_official_skills(skills)
            await pc.set_json(_KEY, {"at": time.time(), "skills": skills}, ttl=None)
        _next_check = time.monotonic() + _TTL
    except Exception as e:  # noqa: BLE001
        logger.info("skill_resource_unavailable", error=repr(e))
        _next_check = time.monotonic() + _RETRY


def ensure() -> None:
    """在后台更新，不让查询等待。"""
    global _task, _next_check
    if time.monotonic() >= _next_check and (_task is None or _task.done()):
        _next_check = time.monotonic() + 60
        _task = asyncio.create_task(_refresh())


async def collections() -> dict[str, list[Any]] | None:
    """每种收集物的名称和每一级需要的数量：{编号: [名称, [数量]]}。一周读一次，读不到时返回 None。"""
    key = "skyblock:collections"
    try:
        if saved := await pc.get_json(key):
            return saved
        _, data = await fetch_public("/v2/resources/skyblock/collections")
        groups = (data.get("collections") or {}).values()
        table = {k: [v["name"], [t["amountRequired"] for t in v["tiers"]]] for g in groups for k, v in g["items"].items()}
        await pc.set_json(key, table, 7 * _TTL)
        return table
    except Exception as e:  # noqa: BLE001
        logger.info("collections_unavailable", error=repr(e))
        return None

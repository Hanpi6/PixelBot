"""/guild … nw：公会全部成员的总资产。

Hypixel 规定查询公会成员要用公会密钥（Guild API Key）：由会长在 Developer Dashboard 自己建立，每个公会一把，只能读取该公会和它的成员。
密钥填在后台「设置」，没有对应的密钥时不查询，也不会改用平时的密钥。

每名成员要下载一份完整的存档（压缩后约 1 MB），所以：
- 一个一个读取，算完就丢掉，只保存结果，24 小时内不重新下载；中断后再查一次会接着读
- 不读博物馆，流量可以少一半，结果会比 /nw 低一些
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import structlog

from app.core import persistent_cache as pc
from app.core.config.settings import settings
from app.core.cpu import run_cpu
from app.core.exceptions import APIError
from app.core.http_client import APIClient, http_manager
from app.core.timeutil import fmt_time, from_ms, now_ms
from app.services import networth
from app.services.app_settings import split_keys
from app.services.hypixel import guild as guild_svc
from app.services.hypixel.identity import rank_text
from app.services.skyblock.format import networth_numbers

logger = structlog.get_logger("guild_networth")

TTL = 86400
SECONDS_EACH = 3  # 估计读取一名成员要多久，只用来告诉玩家大约等多久
_GIVE_UP = 5  # 连续这么多次失败就停止，说明密钥失效或网络不通
_api = APIClient(name="hypixel_guild", base_url=settings.hypixel_api_base, rate=2.0, burst=2, timeout=30.0)
_one = asyncio.Lock()  # 同一时间只计算一个公会，避免内存不够
running: dict[str, list[int]] = {}  # 正在计算的公会：[已完成, 要读取的人数]


class KeyMismatch(APIError):
    """没有能读取这个公会的密钥。"""


async def _get(path: str, uuid: str, key: str) -> dict[str, Any]:
    resp = await _api.request(http_manager.client, "GET", f"{settings.hypixel_api_base}{path}", params={"uuid": uuid}, headers={"API-Key": key})
    data = await run_cpu(json.loads, resp.content) if resp.status_code == 200 else {}
    if not data.get("success"):
        raise KeyMismatch(f"HTTP {resp.status_code}")
    return data


async def match(guild: dict[str, Any], uuid: str = "") -> str:
    """能读取这个公会成员的密钥。用回应最小的 /v2/status 逐个试。"""
    who = uuid or next((m["uuid"] for m in guild.get("members") or []), "")
    for no, key in enumerate(split_keys(settings.hypixel_guild_keys), 1):
        try:
            await _get("/v2/status", who, key)
            return key
        except Exception as e:  # noqa: BLE001
            logger.info("guild_key_rejected", number=no, error=str(e))  # 只记第几把，不记内容
    raise KeyMismatch("公会 API key 未匹配")


def _cache_key(uuid: str) -> str:
    return f"guildnw:{uuid}"


async def _value(uuid: str, key: str, pricer: Any) -> dict[str, Any]:
    raw = await pc.get_json(f"skyblock:profiles:{uuid}") or await _get("/v2/skyblock/profiles", uuid, key)  # 刚查过这名玩家时不用再下载
    profiles = raw.get("profiles")
    if not profiles:
        return {"at": now_ms()}
    result = await networth.calculate_personal_networth(uuid, profiles=profiles, pricer=pricer, save_history=False, include_museum=False)
    bank = float(result.get("bank_balance") or 0)
    return {
        "at": now_ms(), "networth": networth_numbers(result)["networth"] - bank, "bank": bank, "profile_id": result["profile_id"], "profile": result["profile_name"] or "",
        "sb_level": result["sb_level"], "closed": result["closed"],
    }  # fmt: skip


async def waiting(guild: dict[str, Any]) -> list[str]:
    """还没有算过，或已经过期的成员。"""
    return [m["uuid"] for m in guild.get("members") or [] if await pc.get_json(_cache_key(m["uuid"])) is None]


def start(guild: dict[str, Any], key: str, todo: list[str]) -> asyncio.Task[None]:
    """开始计算。先登记再执行，几个人同时查询时不会重复下载。"""
    running[guild["_id"]] = [0, len(todo)]
    return asyncio.create_task(_refresh(guild, key, todo))


async def _refresh(guild: dict[str, Any], key: str, todo: list[str]) -> None:
    """逐个读取成员。个别成员读不到就跳过；一个都读不到时说明密钥不对。"""
    progress = running[guild["_id"]]
    try:
        async with _one:
            await guild_svc.people_of(todo, 0)  # 名字和称号在后台同时读
            pricer, failed, got = await networth.build_pricer(), 0, 0
            for uuid in todo:
                try:
                    await pc.set_json(_cache_key(uuid), await _value(uuid, key, pricer), TTL)
                    failed, got = 0, got + 1
                except Exception as e:  # noqa: BLE001
                    logger.info("guild_member_failed", error=repr(e))
                    failed += 1
                    if failed >= min(_GIVE_UP, len(todo)):
                        if not got and isinstance(e, KeyMismatch):
                            raise KeyMismatch("公会 API key 未匹配") from e
                        return
                progress[0] += 1
    finally:
        running.pop(guild["_id"], None)


async def ctx(guild: dict[str, Any], uuid: str = "") -> dict[str, Any]:
    members = guild.get("members") or []
    people = await guild_svc.people_of([m["uuid"] for m in members], guild_svc.WAIT)
    rows, banks, times, failed, empty = [], {}, [], 0, 0
    for m in members:
        got = await pc.get_json(_cache_key(m["uuid"]))
        if got is None:
            failed += 1
        elif "networth" not in got:
            empty += 1
        else:
            banks[got["profile_id"]] = got["bank"]
            times.append(got["at"])
            who = people.get(m["uuid"]) or {}
            rows.append({
                "name": who.get("name") or "", "title": who.get("rank"), "title_text": rank_text(who.get("rank")), "networth": got["networth"] + got["bank"], "own": got["networth"],
                "profile": got["profile"], "sb_level": got["sb_level"], "closed": got["closed"], "me": m["uuid"] == uuid,
            })  # fmt: skip
    rows.sort(key=lambda r: -r["networth"])
    total = sum(r.pop("own") for r in rows) + sum(banks.values())  # 几名成员在同一个合作存档时，合作银行只算一次
    return {
        "name": guild.get("name") or "", "tag": guild.get("tag") or "", "tag_color": str(guild.get("tagColor") or "GRAY").lower(), "count": len(members),
        "total": total, "average": total / len(rows) if rows else 0, "read": len(rows), "failed": failed, "empty": empty, "closed": sum(r["closed"] for r in rows),
        "members": [{"no": i, **r} for i, r in enumerate(rows, 1)], "data_time": fmt_time(from_ms(min(times))) if times else "",
    }  # fmt: skip

"""Hypixel API 客户端与玩家状态查询。

使用 Hypixel API v2（需 API Key，通过请求头传递）。
"""

from __future__ import annotations

import json
from typing import Any

from app.core.config.settings import settings
from app.core.exceptions import APINotFoundError, APIError
from app.core.http_client import APIClient, http_manager

# 注册 Hypixel API 客户端（独立限流，默认每分钟 120 次）
_hypixel_api = APIClient(
    name="hypixel",
    base_url=settings.hypixel_api_base,
    rate=settings.hypixel_rate_limit_per_min / 60.0,
    burst=5,
    timeout=15.0,
)


async def _get(path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
    if not settings.hypixel_api_key:
        raise APIError("Hypixel API Key 未配置")
    resp = await _hypixel_api.request(
        http_manager.client,
        "GET",
        f"{settings.hypixel_api_base}{path}",
        params=params,
        headers={"API-Key": settings.hypixel_api_key},
        expect_status={200, 404},
    )
    data = json.loads(resp.text)
    if not data.get("success"):
        raise APIError(f"Hypixel API 返回失败：{data.get('cause', '未知错误')}")
    return data


async def fetch_player(uuid: str) -> dict[str, Any]:
    """/v2/player 的原始资料（称号、登录时间等）。"""
    player = (await _get("/v2/player", {"uuid": uuid})).get("player")
    if player is None:
        raise APINotFoundError("该玩家从未登录 Hypixel")
    return player


async def fetch_guild(player: str = "", name: str = "") -> dict[str, Any]:
    """/v2/guild：玩家（UUID）所在的公会，或这个名字的公会；没有时是空的。"""
    return (await _get("/v2/guild", {"player": player} if player else {"name": name})).get("guild") or {}


async def fetch_session(uuid: str) -> dict[str, Any]:
    """/v2/status：现在是否在线、在玩什么。"""
    return (await _get("/v2/status", {"uuid": uuid})).get("session") or {}


async def fetch_counts() -> dict[str, Any]:
    """/v2/counts：全服和每个游戏的在线人数。"""
    return await _get("/v2/counts")

"""Hypixel 公开接口（Bazaar / 拍卖行 / 物品资源 / 选举）。

这些接口官方不要求 API Key：不带 Key 请求既不占用 Key 的限额，也不会因 Key 失效而中断行情功能。
"""

from __future__ import annotations

import json
from typing import Any

from app.core.config.settings import settings
from app.core.cpu import run_cpu
from app.core.exceptions import APIError, APINotFoundError
from app.core.http_client import APIClient, http_manager

_api = APIClient(name="hypixel_public", base_url=settings.hypixel_api_base, rate=2.0, burst=4, timeout=45.0)


async def fetch_public(path: str, params: dict[str, Any] | None = None) -> tuple[bytes, dict[str, Any]]:
    """请求公开接口，返回 (原始字节, 解析后的对象)。"""
    resp = await _api.request(
        http_manager.client,
        "GET",
        f"{settings.hypixel_api_base}{path}",
        params=params,
        expect_status={200, 404},
    )
    if resp.status_code == 404:
        raise APINotFoundError(f"Hypixel 接口不存在：{path}")
    try:
        data = await run_cpu(json.loads, resp.text)
    except ValueError as e:
        raise APIError(f"Hypixel 接口返回了无法解析的内容（HTTP {resp.status_code}）") from e
    if not data.get("success"):
        raise APIError(f"Hypixel 接口返回失败：{data.get('cause', '未知')}")
    return resp.content, data

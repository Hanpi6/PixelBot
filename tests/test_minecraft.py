"""Minecraft 服务单元测试（真实 API）。

真实 API 测试需要连到 Mojang，平时跳过，设置 RUN_REAL_API_TESTS=1 才会运行。
"""

from __future__ import annotations

import os

import pytest

# 真实 API 测试默认运行，但可用环境变量关闭（网络不稳时）
_run_real = os.environ.get("RUN_REAL_API_TESTS", "0") == "1"
real_api = pytest.mark.skipif(not _run_real, reason="真实 API 测试已禁用")


@pytest.mark.asyncio
@real_api
async def test_name_to_uuid_real_api():
    """真实 API：Notch 的 UUID 是固定的。"""
    from app.core.http_client import http_manager
    from app.services.minecraft.player import name_to_uuid

    await http_manager.start()
    try:
        uuid = await name_to_uuid("Notch")
        assert uuid == "069a79f444e94726a5befca90e38aaf5"
    finally:
        await http_manager.close()


@pytest.mark.asyncio
@real_api
async def test_get_current_name_real_api():
    """真实 API：通过新端点查当前名称。"""
    from app.core.http_client import http_manager
    from app.services.minecraft.player import get_current_name

    await http_manager.start()
    try:
        name = await get_current_name("069a79f444e94726a5befca90e38aaf5")
        assert name == "Notch"
    finally:
        await http_manager.close()


@pytest.mark.asyncio
@real_api
async def test_name_to_uuid_not_found():
    """不存在的玩家应抛 APINotFoundError（Mojang 返回 400/204）。"""
    from app.core.http_client import http_manager
    from app.core.exceptions import APINotFoundError
    from app.services.minecraft.player import name_to_uuid

    await http_manager.start()
    try:
        with pytest.raises(APINotFoundError):
            await name_to_uuid("this_player_definitely_does_not_exist_xyz123")
    finally:
        await http_manager.close()


@pytest.mark.asyncio
@real_api
async def test_resolve_player_real():
    """真实 API：完整解析 Notch（历史用户名可能降级）。"""
    from app.core.http_client import http_manager
    from app.services.minecraft.player import resolve_player

    await http_manager.start()
    try:
        info = await resolve_player("Notch")
        assert info["current_name"] == "Notch"
        assert info["uuid_clean"] == "069a79f444e94726a5befca90e38aaf5"
        # 历史用户名至少包含当前名称（降级保证）
        assert len(info["name_history"]) >= 1
    finally:
        await http_manager.close()


def test_is_uuid():
    from app.services.minecraft.player import _is_uuid

    assert _is_uuid("069a79f444e94726a5befca90e38aaf5")
    assert _is_uuid("069a79f4-44e9-4726-a5be-fca90e38aaf5")
    assert not _is_uuid("Notch")

"""兼容层：SkyBlock 解析逻辑已迁移至 app.services.skyblock.player。

保留此模块的旧导入路径，避免外部脚本/旧代码引用断裂。
"""

from __future__ import annotations

from app.services.skyblock.player import (  # noqa: F401
    find_profile,
    get_museum,
    get_profiles,
    parse_member_summary,
    query_player_summary,
)

__all__ = [
    "find_profile",
    "get_museum",
    "get_profiles",
    "parse_member_summary",
    "query_player_summary",
]

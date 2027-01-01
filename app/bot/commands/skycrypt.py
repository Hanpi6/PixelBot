"""SkyCrypt 备用数据：/skycrypt [玩家名] [存档名]

需要后台配置 SkyCrypt 密钥。只在用户主动查询时读取单个玩家，并按 SkyCrypt 的要求注明数据来源。
"""

from __future__ import annotations

from typing import Any

from app.bot.query import Query, player_command
from app.core.exceptions import APIError
from app.services import output_system as out
from app.services import skycrypt


async def _load(q: Query) -> tuple[str, dict[str, Any]]:
    if not skycrypt.enabled():
        raise APIError((await out.render("skycrypt.disabled")).lstrip("⚠️ "))
    summary = await skycrypt.query_summary(q.player, q.profile, include_networth=True)
    return "skycrypt.result", {**skycrypt.summary_context(summary), "name": q.player}


skycrypt_cmd = player_command("skycrypt", {"sc", "skyc", "skycryptprofile"}, "skycrypt.usage", _load)

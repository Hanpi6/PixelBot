"""总资产：/nw 个人，/coop 合作存档，/coophistory 合作存档以前的成员。/nw 后面加 p2 看更多物品。"""

from __future__ import annotations

from typing import Any

from app.bot.query import Query, player_command
from app.services import command_registry, networth, skycrypt
from app.services.hypixel import identity
from app.services.skyblock import extras
from app.services.skyblock import format as fmt
from app.services.skyblock import player as sb_player


async def _personal(q: Query) -> tuple[str, dict[str, Any]]:
    result = await networth.calculate_personal_networth(q.uuid, q.profile)
    ctx = {**fmt.networth_ctx(result, q.player), "cmd": await command_registry.command_names("networth")}
    return "networth.more" if q.page >= 2 else "networth.result", ctx


async def _coop(q: Query) -> tuple[str, dict[str, Any]]:
    result = await networth.calculate_coop_networth(q.uuid, q.profile)
    people = await identity.people_of([m["uuid"] for m in result["members"]])
    profile = next((p for p in await sb_player.get_profiles(q.uuid) if p.get("profile_id") == result.get("profile_id")), {})  # 刚才读过，有缓存
    return "coop.result", {**fmt.coop_ctx(result, q.player, people), "community": extras.community(profile)}


async def _coop_history(q: Query) -> tuple[str, dict[str, Any]]:
    result = await networth.calculate_coop_networth(q.uuid, q.profile, former=True)
    people = await identity.people_of([m["uuid"] for m in result["members"]])
    return "coophistory.result", {**fmt.coop_history_ctx(result, q.player, people), "cmd": await command_registry.command_names("coop")}


async def _backup(player: str, profile: str | None, reason: str) -> str | None:
    return await skycrypt.fallback_text(player, profile, reason, include_networth=True)


nw_cmd = player_command("nw", {"networth", "资产", "身价"}, "networth.usage", _personal, fallback=_backup)
coop_cmd = player_command("coop", {"coopnw", "合作资产"}, "coop.usage", _coop)
coophistory_cmd = player_command("coophistory", {"合作历史", "历史成员"}, "coophistory.usage", _coop_history)

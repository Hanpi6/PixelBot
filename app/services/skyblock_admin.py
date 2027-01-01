"""SkyBlock 后台管理服务：Web 查询玩家（Hypixel 主源 + SkyCrypt 补足/兜底）。"""

from __future__ import annotations

from typing import Any

import structlog

from app.core.exceptions import APIError
from app.services import command_registry, output_system, skycrypt
from app.services.minecraft import player as mc_player
from app.services.skyblock import format as sb_fmt
from app.services.skyblock import player as sb_player

logger = structlog.get_logger("skyblock_admin")

async def query_player(
    player: str,
    profile: str | None = None,
    *,
    source: str = "auto",
    refresh: bool = False,
    include_skycrypt: bool = False,
    include_networth: bool = True,
) -> dict[str, Any]:
    src = str(source or "auto").lower()
    if src not in ("auto", "hypixel", "skycrypt"):
        raise ValueError("source 只能是 auto / hypixel / skycrypt")
    player = str(player or "").strip()
    if not player:
        raise ValueError("请输入玩家名或 UUID")
    out: dict[str, Any] = {
        "player": player,
        "profile": profile,
        "source": None,
        "hypixel": None,
        "skycrypt": None,
        "skycrypt_enabled": skycrypt.enabled(),
        "errors": {},
        "formatted": "",
        "summary": None,
    }
    if src in ("auto", "hypixel"):
        try:
            res = await sb_player.query_player_summary(player, profile, refresh=bool(refresh))
            out["hypixel"] = {
                "uuid": res["uuid"],
                "profile_count": res["profile_count"],
                "fetched_at": res["fetched_at"],
                "selected": res["selected"],
                "profiles": [
                    {
                        "profile_id": s.get("profile_id"),
                        "cute_name": s.get("cute_name"),
                        "is_selected": s.get("is_selected"),
                        "game_mode": s.get("game_mode"),
                        "sb_level": s.get("sb_level"),
                        "coin_purse": s.get("coin_purse"),
                    }
                    for s in res.get("profiles") or []
                ],
            }
            out["source"] = "hypixel"
            out["summary"] = res["selected"]
            _, player = await mc_player.identify(res["uuid"], fallback=player)
            out["player"] = player
            names = await command_registry.command_names("skill", "dungeon", "slayer", "pet", "networth")
            out["formatted"] = (await output_system.render("sb.result", **sb_fmt.overview_ctx(res, player), cmd=names)).strip()
        except Exception as e:  # noqa: BLE001
            out["errors"]["hypixel"] = str(e)
            logger.info("admin_skyblock_hypixel_failed", player=player, error=repr(e))

    want_sc = src == "skycrypt" or include_skycrypt or (src == "auto" and out["hypixel"] is None)
    if want_sc:
        if not skycrypt.enabled():
            out["errors"]["skycrypt"] = (
                "SkyCrypt 未启用或未配置 API Key（后台 API Key / 设置 → SkyCrypt API Key）"
            )
        else:
            try:
                sc = await skycrypt.query_summary(
                    player,
                    profile,
                    force=False,
                    include_networth=bool(include_networth),
                )
                out["skycrypt"] = sc
                if out["hypixel"] is None:
                    out["source"] = "skycrypt"
                    out["formatted"] = skycrypt.format_summary(sc, include_networth=bool(include_networth))
                elif src == "auto":
                    out["source"] = "hypixel+skycrypt"
            except Exception as e:  # noqa: BLE001
                out["errors"]["skycrypt"] = str(e)
                logger.info("admin_skyblock_skycrypt_failed", player=player, error=repr(e))
    if out["hypixel"] is None and out["skycrypt"] is None:
        msg = out["errors"].get("skycrypt") or out["errors"].get("hypixel") or "查询失败"
        raise APIError(f"查询失败：{msg}")
    return out

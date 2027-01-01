"""SkyCrypt API v3（https://api.shiiyu.moe）接入：补足与兜底数据源。

官方文档：https://api.shiiyu.moe/openapi.json ；认证：请求头 `x-api-key`（skycrypt_ 开头，
在 sky.shiiyu.moe Dashboard 用 Discord 登录后申请）。API 政策要点（已按此实现）：
- 仅返回 SkyCrypt 已缓存的玩家数据（未缓存返回 404 NOT_CACHED），不会代为请求 Hypixel
- 仅用于按用户要求查询单个玩家；禁止批量爬取/建立玩家库/持续追踪
- 响应本地缓存 ≥5 分钟并复用；留存不超过 30 天（本模块缓存 TTL 默认 1800 秒并限制上限）
- 展示数据时注明 “Data from SkyCrypt”，并声明与 Hypixel / SkyCrypt 无官方关联

本模块不将 SkyCrypt 原始响应写入长期历史表（快照/历史仅记录 Hypixel 数据）。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import structlog

import app.core.persistent_cache as pc
from app.core.config.settings import settings
from app.core.exceptions import APINotFoundError, APIRateLimitError, APIError
from app.core.http_client import APIClient, http_manager
from app.core.timeutil import utcnow
from app.services.minecraft.player import _is_uuid, name_to_uuid

logger = structlog.get_logger("skycrypt")

ATTRIBUTION = "Data from SkyCrypt（sky.shiiyu.moe）· 与 Hypixel / SkyCrypt 无官方关联"
SITE_URL = "https://sky.shiiyu.moe"

_skycrypt_api = APIClient(
    name="skycrypt",
    base_url="https://api.shiiyu.moe",
    rate=1.0,
    burst=2,
    timeout=20.0,
    max_retries=2,
)


def enabled() -> bool:
    """是否启用并具备调用条件（总开关 + API Key）。"""
    return bool(settings.skycrypt_api_enabled and settings.skycrypt_api_key)


def is_configured() -> bool:
    return bool(settings.skycrypt_api_key)


def status() -> dict[str, Any]:
    return {
        "configured": is_configured(),
        "enabled": bool(settings.skycrypt_api_enabled),
        "available": enabled(),
        "base": settings.skycrypt_api_base,
        "cache_ttl": _cache_ttl(),
        "policy": {
            "cached_only": True,
            "min_cache_seconds": 300,
            "max_retention_days": 30,
            "bulk_forbidden": True,
            "attribution": ATTRIBUTION,
        },
    }


def _cache_ttl() -> int:
    try:
        ttl = int(settings.skycrypt_cache_ttl or 1800)
    except (TypeError, ValueError):
        ttl = 1800
    # 政策：至少 5 分钟；不超过 30 天
    return max(300, min(ttl, 30 * 86400))


def _clean_uuid(uuid: str) -> str:
    return str(uuid or "").replace("-", "").lower()


def _status_error(status_code: int, data: dict[str, Any] | None, path: str) -> Exception:
    data = data or {}
    code = str(data.get("code") or "")
    detail = str(data.get("detail") or data.get("title") or "")
    if status_code in (401, 403):
        return APIError(
            "SkyCrypt API Key 无效或无权限（请在后台设置中更新 skycrypt_ 开头的 Key；"
            "需在 sky.shiiyu.moe Dashboard 申请并获批）"
        )
    if status_code == 404:
        if code == "NOT_CACHED":
            return APINotFoundError(
                "SkyCrypt 暂未缓存该玩家（SkyCrypt API 仅返回已缓存数据；"
                "可先在 sky.shiiyu.moe 查询该玩家，或直接使用 /sb）"
            )
        if code == "PLAYER_NOT_FOUND":
            return APINotFoundError("SkyCrypt 找不到该玩家")
        return APINotFoundError(f"SkyCrypt 资源不存在：{detail or code or path}")
    if status_code == 429:
        return APIRateLimitError("SkyCrypt API 触发限流（请稍后重试或遵守 Key 的速率限制）")
    return APIError(f"SkyCrypt API 请求失败（HTTP {status_code}）：{detail or code or '未知错误'}")


async def _request_json(path: str, *, use_key: bool = True) -> dict[str, Any]:
    """原始请求（无缓存）；测试可 monkeypatch 本函数。"""
    if use_key and not settings.skycrypt_api_key:
        raise APIError("SkyCrypt API Key 未配置（后台「API Key / 设置」中填写）")
    base = str(settings.skycrypt_api_base or "https://api.shiiyu.moe").rstrip("/")
    url = f"{base}{path}"
    headers = {
        "Accept": "application/json",
        "User-Agent": settings.modrinth_user_agent or "qqbot/1.0 (personal use)",
    }
    if use_key:
        headers["x-api-key"] = settings.skycrypt_api_key
    resp = await _skycrypt_api.request(
        http_manager.client,
        "GET",
        url,
        headers=headers,
        expect_status={200, 401, 403, 404, 429},
    )
    data: dict[str, Any] = {}
    try:
        parsed = resp.json()
        if isinstance(parsed, dict):
            data = parsed
    except Exception:  # noqa: BLE001
        data = {}
    if resp.status_code != 200:
        raise _status_error(resp.status_code, data, path)
    if not data:
        raise APIError("SkyCrypt API 返回空响应或非 JSON 内容")
    return data


async def _cached_get(
    cache_key: str, path: str, *, ttl: int | None = None, use_key: bool = True, force: bool = False
) -> dict[str, Any]:
    async def fetch() -> tuple[bytes, dict[str, Any]]:
        data = await _request_json(path, use_key=use_key)
        return pc.dump_json(data), data

    return await pc.get_or_fetch(cache_key, ttl or _cache_ttl(), fetch, force=force)


async def resolve_player(name_or_uuid: str, *, force: bool = False) -> tuple[str, str]:
    """返回 (uuid_clean, username)。优先本地 Mojang，失败时用 SkyCrypt /api/uuid。"""
    raw = str(name_or_uuid or "").strip()
    if not raw:
        raise ValueError("玩家名或 UUID 不能为空")
    if _is_uuid(raw):
        return _clean_uuid(raw), ""
    try:
        uuid = await name_to_uuid(raw)
        if uuid:
            return _clean_uuid(uuid), raw
    except Exception as e:  # noqa: BLE001
        logger.debug("skycrypt_local_resolve_failed", name=raw, error=repr(e))
        if not enabled():
            raise APIError(f"玩家名解析失败：{e}") from e
    if not enabled():
        raise APIError("无法解析玩家名（未配置 SkyCrypt API Key）")
    data = await _cached_get(
        f"skycrypt:uuid:{raw.lower()}", f"/api/uuid/{quote(raw, safe='')}", force=force
    )
    uuid = _clean_uuid(str(data.get("uuid") or ""))
    if not uuid:
        raise APINotFoundError(f"SkyCrypt 找不到玩家：{raw}")
    return uuid, str(data.get("username") or raw)


async def _select_profile_id(uuid: str, profile_name: str, *, force: bool = False) -> tuple[str, str]:
    """通过 /api/stats/{uuid} 的 profiles 列表定位 Profile（仅在指定 Profile 名时调用）。"""
    stats = await _cached_get(
        f"skycrypt:stats:{uuid}", f"/api/stats/{uuid}", force=force
    )
    profiles = stats.get("profiles") or []
    target = profile_name.strip().lower()
    chosen = None
    for p in profiles:
        if not isinstance(p, dict):
            continue
        if str(p.get("cute_name") or "").lower() == target or str(p.get("profile_id") or "").lower().startswith(target):
            chosen = p
            break
    if chosen is None and str(stats.get("profile_cute_name") or "").lower() == target:
        chosen = {"profile_id": stats.get("profile_id"), "cute_name": stats.get("profile_cute_name")}
    if chosen is None:
        names = "、".join(str(p.get("cute_name") or "未命名") for p in profiles if isinstance(p, dict)) or "未知"
        raise APINotFoundError(f"SkyCrypt 找不到 Profile「{profile_name}」，可用：{names}")
    pid = str(chosen.get("profile_id") or "")
    if not pid:
        raise APINotFoundError(f"SkyCrypt Profile「{profile_name}」缺少 profile_id")
    return pid, str(chosen.get("cute_name") or profile_name)


async def get_embed(
    uuid: str, profile_id: str | None = None, *, force: bool = False
) -> dict[str, Any]:
    clean = _clean_uuid(uuid)
    if profile_id:
        path = f"/api/embed/{clean}/{quote(str(profile_id), safe='')}"
        key = f"skycrypt:embed:{clean}:{profile_id}"
    else:
        path = f"/api/embed/{clean}"
        key = f"skycrypt:embed:{clean}"
    return await _cached_get(key, path, force=force)


async def get_networth(
    uuid: str, profile_id: str, *, force: bool = False
) -> dict[str, Any]:
    clean = _clean_uuid(uuid)
    path = f"/api/networth/{clean}/{quote(str(profile_id), safe='')}"
    key = f"skycrypt:networth:{clean}:{profile_id}"
    return await _cached_get(key, path, force=force)


def _normalize_networth(data: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(data, dict) or not data:
        return None
    normal = data.get("normal") if isinstance(data.get("normal"), dict) else {}
    non_cosmetic = data.get("nonCosmetic") if isinstance(data.get("nonCosmetic"), dict) else {}
    types_raw = normal.get("types") if isinstance(normal.get("types"), dict) else {}
    types: list[dict[str, Any]] = []
    for name, info in types_raw.items():
        if not isinstance(info, dict):
            continue
        total = info.get("total")
        if total is None:
            continue
        try:
            types.append({"name": str(name), "total": float(total)})
        except (TypeError, ValueError):
            continue
    types.sort(key=lambda x: -x["total"])
    return {
        "normal": normal.get("networth"),
        "non_cosmetic": non_cosmetic.get("networth"),
        "unsoulbound": normal.get("unsoulboundNetworth"),
        "purse": normal.get("purse"),
        "bank": normal.get("bank"),
        "personal_bank": normal.get("personalBank"),
        "no_inventory": bool(normal.get("noInventory")),
        "types": types,
    }


def _normalize_rank(rank: dict[str, Any] | None) -> str:
    if not isinstance(rank, dict):
        return ""
    text = str(rank.get("rankText") or "").strip()
    plus = str(rank.get("plusText") or "").strip()
    if text and plus:
        return f"{text}{plus}"
    return text or plus


def _normalize_summary(
    embed: dict[str, Any], uuid: str, username: str, profile_id: str | None = None
) -> dict[str, Any]:
    skills = embed.get("skills") if isinstance(embed.get("skills"), dict) else {}
    slayers = embed.get("slayers") if isinstance(embed.get("slayers"), dict) else {}
    dungeons = embed.get("dungeons") if isinstance(embed.get("dungeons"), dict) else {}
    nw = embed.get("networth") if isinstance(embed.get("networth"), dict) else {}
    return {
        "source": "skycrypt",
        "uuid": _clean_uuid(embed.get("uuid") or uuid),
        "username": str(embed.get("username") or username or ""),
        "profile_id": str(embed.get("profile_id") or profile_id or ""),
        "cute_name": str(embed.get("profile_cute_name") or ""),
        "game_mode": str(embed.get("game_mode") or "normal"),
        "rank": _normalize_rank(embed.get("rank")),
        "skyblock_level": embed.get("skyblock_level"),
        "purse": embed.get("purse"),
        "bank": embed.get("bank"),
        "networth_normal": nw.get("normal"),
        "networth_non_cosmetic": nw.get("nonCosmetic"),
        "skill_average": skills.get("skillAverage"),
        "skills": skills.get("skills") if isinstance(skills.get("skills"), dict) else {},
        "slayers_xp": slayers.get("xp"),
        "slayers": slayers.get("slayers") if isinstance(slayers.get("slayers"), dict) else {},
        "dungeoneering": dungeons.get("dungeoneering"),
        "class_average": dungeons.get("classAverage"),
        "dungeon_classes": dungeons.get("classes") if isinstance(dungeons.get("classes"), dict) else {},
        "joined_at": embed.get("joined"),
        "raw_embed": embed,
        "updated_at": utcnow().isoformat(),
        "attribution": ATTRIBUTION,
        "site_url": f"{SITE_URL}/stats/{quote(str(embed.get('username') or username or''), safe='')}",
    }


async def query_summary(
    name_or_uuid: str,
    profile_name: str | None = None,
    *,
    force: bool = False,
    include_networth: bool = False,
) -> dict[str, Any]:
    """查询 SkyCrypt 玩家概览（EmbedData）；指定 Profile 时会先解析 profile_id。

    include_networth=True 时额外拉取 /api/networth 明细（第二次请求，结果缓存）。
    """
    uuid, username = await resolve_player(name_or_uuid, force=force)
    profile_id: str | None = None
    if profile_name:
        profile_id, _cute = await _select_profile_id(uuid, profile_name, force=force)
    embed = await get_embed(uuid, profile_id, force=force)
    summary = _normalize_summary(embed, uuid, username, profile_id)
    if not summary["cute_name"] and profile_name:
        summary["cute_name"] = profile_name
    if include_networth and summary.get("profile_id"):
        try:
            nw_raw = await get_networth(uuid, summary["profile_id"], force=force)
            summary["networth_detail"] = _normalize_networth(nw_raw)
        except Exception as e:  # noqa: BLE001
            logger.warning("skycrypt_networth_failed", error=repr(e))
            summary["networth_error"] = str(e)
    return summary


def summary_context(
    summary: dict[str, Any], *, include_networth: bool = True, fallback_reason: str = ""
) -> dict[str, Any]:
    sl = summary.get("slayers") or {}
    sl_txt = "、".join(f"{k}:{v}" for k, v in list(sl.items())[:5]) if sl else ""
    detail = summary.get("networth_detail") or {}
    types: list[dict[str, Any]] = []
    detail_err = ""
    if include_networth and isinstance(detail, dict):
        for t in detail.get("types") or []:
            if isinstance(t, dict) and t.get("total") is not None:
                types.append({"name": t.get("name"), "total": t.get("total")})
        types = types[:6]
        detail_err = str(detail.get("error") or "")
    return {
        "fallback_reason": str(fallback_reason or ""),
        "name": summary.get("username") or summary.get("uuid") or "未知",
        "rank": summary.get("rank") or "",
        "profile_name": summary.get("cute_name") or "未命名",
        "game_mode": summary.get("game_mode") or "normal",
        "skyblock_level": summary.get("skyblock_level")
        if summary.get("skyblock_level") is not None
        else "未知",
        "skill_average": summary.get("skill_average"),
        "slayers_xp": summary.get("slayers_xp"),
        "slayers": sl_txt,
        "dungeoneering": summary.get("dungeoneering"),
        "class_average": summary.get("class_average"),
        "purse": summary.get("purse"),
        "bank": summary.get("bank"),
        "networth_normal": summary.get("networth_normal"),
        "networth_non_cosmetic": summary.get("networth_non_cosmetic"),
        "nw_types": types,
        "networth_detail_error": detail_err,
        "networth_error": summary.get("networth_error") or "",
        "site_url": summary.get("site_url") or "",
        "attribution": summary.get("attribution") or "",
    }


def format_summary(summary: dict[str, Any], *, include_networth: bool = True) -> str:
    """同步渲染默认模板（兼容旧调用/测试；命令请用 render_summary 以应用后台自定义）。"""
    from app.services import output_system as out

    return out.render_default(
        "skycrypt.result",
        **summary_context(summary, include_networth=include_networth),
    )


async def render_summary(
    summary: dict[str, Any],
    *,
    include_networth: bool = True,
    fallback_reason: str = "",
) -> str:
    """按后台输出模板渲染 SkyCrypt 概览（含可选兜底前缀）。"""
    from app.services import output_system as out

    return await out.render(
        "skycrypt.result",
        **summary_context(
            summary, include_networth=include_networth, fallback_reason=fallback_reason
        ),
    )


async def fallback_text(
    player: str, profile: str | None, reason: str, *, include_networth: bool = False
) -> str | None:
    """Hypixel 查询失败时的兜底文本；未启用或 SkyCrypt 也失败返回 None（不掩盖原错误）。"""
    if not enabled():
        return None
    try:
        summary = await query_summary(player, profile, force=False, include_networth=include_networth)
    except Exception as e:  # noqa: BLE001
        logger.info("skycrypt_fallback_failed", player=player, error=repr(e))
        return None
    return await render_summary(
        summary, include_networth=include_networth, fallback_reason=str(reason or "")
    )


async def test_key(test_name: str = "Notch") -> dict[str, Any]:
    """测试当前配置的 SkyCrypt API Key（/api/uuid/{name} 需要 Key）。"""
    if not settings.skycrypt_api_key:
        return {"ok": False, "message": "未配置 SkyCrypt API Key"}
    base = str(settings.skycrypt_api_base or "https://api.shiiyu.moe").rstrip("/")
    url = f"{base}/api/uuid/{quote(test_name, safe='')}"
    headers = {
        "Accept": "application/json",
        "User-Agent": settings.modrinth_user_agent or "qqbot/1.0 (personal use)",
        "x-api-key": settings.skycrypt_api_key,
    }
    import httpx

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            r = await client.get(url, headers=headers)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "status": 0, "message": f"请求失败：{e}"}
    data: dict[str, Any] = {}
    try:
        data = r.json()
    except Exception:  # noqa: BLE001
        pass
    if r.status_code in (401, 403):
        return {"ok": False, "status": r.status_code, "message": "SkyCrypt API Key 无效或无权限"}
    if r.status_code == 429:
        return {"ok": False, "status": 429, "message": "SkyCrypt API 限流（Key 可用但已超速率）"}
    if r.status_code == 200:
        return {
            "ok": True,
            "status": 200,
            "message": "SkyCrypt API Key 可用（鉴权通过）",
            "sample": {"username": data.get("username"), "uuid": data.get("uuid")},
        }
    if r.status_code == 404:
        # 鉴权已通过，仅测试玩家未找到/未缓存
        return {
            "ok": True,
            "status": 404,
            "message": f"SkyCrypt 鉴权通过（测试玩家 {test_name} 未找到/未缓存：{data.get('code') or 'NOT_FOUND'}）",
        }
    return {"ok": False, "status": r.status_code, "message": f"SkyCrypt 返回异常 HTTP {r.status_code}"}

"""Minecraft 玩家身份查询服务。

数据源（各有独立适配层）：
- 官方 Mojang API：名称→UUID、当前名称、皮肤/披风
  - https://api.mojang.com/users/profiles/minecraft/<name>
  - https://api.minecraftservices.com/minecraft/profile/lookup/<uuid>
  - https://sessionserver.mojang.com/session/minecraft/profile/<uuid>
- 历史用户名：Mojang 已停用旧 /names 端点，使用第三方数据源
  - laby.net，失败时降级为仅当前名称
- 拥有的官方披风：capes.me、laby.net 和 crafty.gg，都失败时只显示正在用的那一件

注意：Mojang 对不存在玩家返回 400（非 404），需特殊处理。
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import Awaitable
from uuid import UUID

import structlog

from app.core import persistent_cache as pc
from app.core.cache import AsyncTTLCache
from app.core.config.settings import settings
from app.core.exceptions import APINotFoundError
from app.core.http_client import APIClient, http_manager
from app.core.timeutil import fmt_time
from app.gamedata import load as gamedata

logger = structlog.get_logger("minecraft")

# Mojang 官方 API 客户端
_mojang_api = APIClient(
    name="mojang",
    base_url=settings.mojang_api_base,
    rate=10.0,
    burst=3,
    timeout=10.0,
)

# Minecraft Services（当前名称查询）
_mcservices_api = APIClient(
    name="minecraftservices",
    base_url="https://api.minecraftservices.com",
    rate=10.0,
    burst=3,
    timeout=10.0,
)

# Session Server（皮肤）
_session_api = APIClient(
    name="mojang_session",
    base_url=settings.mojang_session_base,
    rate=10.0,
    burst=3,
    timeout=10.0,
)

# laby.net 第三方数据源（历史用户名；官方已不再提供该数据）
_laby_api = APIClient(
    name="laby",
    base_url="https://laby.net/api/v3",
    rate=1.0,
    burst=2,
    timeout=5.0,
    max_retries=0,  # 失败立即降级，不阻塞主流程
    headers={"User-Agent": settings.modrinth_user_agent},
)


# capes.me 第三方数据源（官方披风的名称和拥有者）
_capes_api = APIClient(
    name="capes",
    base_url="https://capes.me/api",
    rate=1.0,
    burst=3,
    timeout=6.0,
    max_retries=0,
    headers={"User-Agent": settings.modrinth_user_agent},
)


# crafty.gg 第三方数据源（官方披风的拥有者）
_crafty_api = APIClient(
    name="crafty",
    base_url="https://api.crafty.gg/api/v2",
    rate=1.0,
    burst=3,
    timeout=6.0,
    max_retries=0,
    headers={"User-Agent": settings.modrinth_user_agent},
)


def _is_uuid(s: str) -> bool:
    """判断字符串是否为 UUID（32 位 hex 或带横杠 36 位）。"""
    cleaned = s.strip().replace("-", "")
    return len(cleaned) == 32 and all(c in "0123456789abcdefABCDEF" for c in cleaned)


_name_uuid_cache: AsyncTTLCache[str] = AsyncTTLCache(maxsize=2048, default_ttl=3600.0)
_uuid_name_cache: AsyncTTLCache[str] = AsyncTTLCache(maxsize=4096, default_ttl=6 * 3600)


_lookups: set[asyncio.Task[str | None]] = set()  # 保留引用，否则可能在完成前被回收
_NAME_WAIT = 4.0


_NAME = re.compile(r"[A-Za-z0-9_]{1,25}")  # 现在最多 16 个字，早期有更长的


def clean_name(name: str) -> str:
    """玩家名里可以用 - 代替 _（zi--min 就是 zi__min）；手机输入法会把 -- 变成破折号，也一起换回来。UUID 不变。"""
    name = name.strip()
    return name if _is_uuid(name) else name.replace("——", "__").replace("—", "__").replace("–", "_").replace("-", "_")


async def name_to_uuid(name: str) -> str:
    """根据玩家名称查询 UUID（无横杠，缓存 1 小时）。"""
    name = clean_name(name)
    if not _NAME.fullmatch(name):  # 不可能有这样的玩家，不用问 Mojang
        raise APINotFoundError("玩家名只能包含英文、数字和下划线")
    cache_key = name.lower()
    cached = await _name_uuid_cache.get(cache_key)
    if cached:
        return cached
    resp = await _mojang_api.request(
        http_manager.client,
        "GET",
        f"{settings.mojang_api_base}/users/profiles/minecraft/{name}",
        expect_status={200, 204, 400, 404},
    )
    if resp.status_code in (204, 400, 404):
        # 204 = 无此玩家；400 = 无效参数（通常也是无此玩家）
        raise APINotFoundError(f"玩家不存在：{name}")
    data = json.loads(resp.text)
    uuid = data.get("id")
    if not uuid:
        raise APINotFoundError(f"玩家不存在：{name}")
    await _name_uuid_cache.set(cache_key, uuid)
    if data.get("name"):
        await _uuid_name_cache.set(uuid.lower(), str(data["name"]))
    return uuid


async def get_current_name(uuid: str) -> str | None:
    """根据 UUID 查询当前用户名（官方新端点）。"""
    uuid_clean = uuid.replace("-", "")
    resp = await _mcservices_api.request(
        http_manager.client,
        "GET",
        f"https://api.minecraftservices.com/minecraft/profile/lookup/{uuid_clean}",
        expect_status={200, 404},
    )
    if resp.status_code == 404:
        raise APINotFoundError(f"UUID 不存在：{uuid}")
    data = json.loads(resp.text)
    return data.get("name")


def known_name(uuid: str) -> str:
    """已经查过的名字，没有时是空的。不发请求。"""
    return _uuid_name_cache.peek(uuid) or ""


async def uuid_to_name(uuid: str) -> str | None:
    """根据 UUID 查询当前玩家名（带 6 小时缓存；失败返回 None，不抛错）。

    用于 Coop 成员等只有 UUID 的场景展示真实游戏 ID。
    """
    uuid_clean = str(uuid or "").strip().replace("-", "").lower()
    if len(uuid_clean) != 32:
        return None
    cached = await _uuid_name_cache.get(uuid_clean)
    if cached:
        return cached
    try:
        name = await get_current_name(uuid_clean)
    except Exception as e:  # noqa: BLE001
        logger.debug("uuid_to_name_failed", uuid=uuid_clean, error=repr(e))
        return None
    if name:
        await _uuid_name_cache.set(uuid_clean, str(name))
        return str(name)
    return None


async def identify(name_or_uuid: str, fallback: str = "") -> tuple[str, str]:
    """把用户输入（任意大小写的名字或 UUID）换成 (UUID, 真实 ID)。

    用户输入 steve，得到 Steve。查不到当前名字时使用 fallback，再不行用输入的文字。
    超过 4 秒就先回复，查询在后台继续，查到后下一次就是正确的。
    """
    text = clean_name(name_or_uuid)
    uuid = text.replace("-", "").lower() if _is_uuid(text) else await name_to_uuid(text)
    lookup = asyncio.create_task(uuid_to_name(uuid))
    _lookups.add(lookup)
    lookup.add_done_callback(_lookups.discard)
    try:
        name = await asyncio.wait_for(asyncio.shield(lookup), _NAME_WAIT)
    except TimeoutError:
        name = None
    if not name and fallback:
        await _uuid_name_cache.set(uuid, fallback, ttl=600.0)  # 查不到时先用旧名字，10 分钟后再试
    return uuid, name or fallback or text


async def resolve_uuids_to_names(uuids: list[str] | set[str]) -> dict[str, str]:
    """批量解析 UUID → 当前玩家名（并发，缺失/失败直接忽略）。"""
    cleaned: list[str] = []
    seen: set[str] = set()
    for u in uuids or []:
        c = str(u or "").strip().replace("-", "").lower()
        if len(c) == 32 and c not in seen:
            seen.add(c)
            cleaned.append(c)
    if not cleaned:
        return {}
    results = await asyncio.gather(*(uuid_to_name(u) for u in cleaned), return_exceptions=True)
    out: dict[str, str] = {}
    for u, name in zip(cleaned, results):
        if isinstance(name, str) and name:
            out[u] = name
    return out


async def get_name_history(uuid: str) -> list[dict]:
    """查询历史用户名（第三方 laby.net，失败降级为空列表），从旧到新。

    返回格式：[{"name": 名字，隐藏的是 None, "date": "2020-01-01"，只知道年份时是 "2015 年"，不知道时是 ""}, ...]
    """
    try:
        resp = await _laby_api.request(
            http_manager.client,
            "GET",
            f"https://laby.net/api/v3/user/{UUID(uuid)}/names",
            expect_status={200, 404},
        )
        if resp.status_code != 200:
            return []
        history = []
        for h in json.loads(resp.text):  # 网站给的顺序就是从旧到新
            when = str(h.get("changed_at") or "")
            history.append({"name": None if h.get("hidden") else h.get("name"), "date": when[:10] if "T00:00:00" in when else fmt_time(when) if "T" in when else f"{when} 年" if when else ""})
        return history
    except Exception as e:  # noqa: BLE001
        logger.warning("name_history_unavailable", error=str(e))
        return []


async def _cape_catalog() -> list[dict]:
    """全部官方披风的名称和贴图（capes.me），一天读取一次；连不上时用 app/gamedata/capes.json。"""

    async def fetch() -> tuple[bytes, list[dict]]:
        resp = await _capes_api.request(http_manager.client, "GET", "https://capes.me/api/capes", expect_status={200})
        items = [
            {"type": c["type"], "name": re.sub(r"(?<=[a-z])(?=\d)", " ", str(c["title"])), "urls": [c["url"], *(c.get("alts") or [])], "laby": c.get("labyIds") or []}
            for c in json.loads(resp.text)
        ]
        return pc.dump_json(items), items

    try:
        return await pc.get_or_fetch("minecraft:capes", 24 * 3600, fetch)
    except Exception as e:  # noqa: BLE001
        logger.info("cape_catalog_unavailable", error=repr(e))
        return gamedata("capes")["capes"]


async def get_capes(uuid: str, wearing: Awaitable[str]) -> tuple[list[dict], bool]:
    """玩家拥有的官方披风，返回 ([{name, url, active}], 是否完整)。

    Mojang 只公开正在用的那一件，其他的由 capes.me、laby.net 和 crafty.gg 提供，合在一起显示。三个网站都读不到时算不完整。
    wearing 查出正在用的贴图地址，没有时是空的。
    """

    async def from_capes() -> set[str]:
        resp = await _capes_api.request(http_manager.client, "GET", f"https://capes.me/api/user/{uuid}", expect_status={200, 404})
        return {c["type"] for c in json.loads(resp.text).get("capes") or [] if not c.get("removed")} if resp.status_code == 200 else set()

    async def from_laby() -> set[str]:
        resp = await _laby_api.request(http_manager.client, "GET", f"https://laby.net/api/v3/user/{UUID(uuid)}/textures", expect_status={200, 404})
        return {c["image_hash"] for c in (json.loads(resp.text).get("CAPE") or [])} if resp.status_code == 200 else set()

    async def from_crafty() -> set[str]:
        resp = await _crafty_api.request(http_manager.client, "GET", f"https://api.crafty.gg/api/v2/players/{UUID(uuid).hex}", expect_status={200, 404})
        return {c["hash"] for c in (json.loads(resp.text).get("data") or {}).get("capes") or [] if c.get("hash") and not c.get("removed")} if resp.status_code == 200 else set()

    catalog, url, *owned = await asyncio.gather(_cape_catalog(), wearing, from_capes(), from_laby(), from_crafty(), return_exceptions=True)
    url = "" if isinstance(url, BaseException) else url
    for part in owned:
        if isinstance(part, BaseException):
            logger.info("capes_partly_unavailable", error=repr(part))
    complete = not all(isinstance(x, BaseException) for x in owned)
    types, hashes, textures = (set() if isinstance(x, BaseException) else x for x in owned)
    worn = url.rpartition("/")[2]
    out = []
    for c in catalog:
        active = bool(worn) and any(u.endswith(worn) for u in c["urls"])
        if active or c["type"] in types or hashes & set(c["laby"]) or any(u.rpartition("/")[2] in textures for u in c["urls"]):
            out.append({"name": c["name"], "url": c["urls"][0], "active": active})
    if worn and not any(c["active"] for c in out):
        out.append({"name": "未知披风", "url": url, "active": True})
    return sorted(out, key=lambda c: not c["active"]), complete


async def get_skin_info(uuid: str) -> dict:
    """获取皮肤信息（含贴图 URL、模型类型、Cape）。"""
    uuid_clean = uuid.replace("-", "")
    resp = await _session_api.request(
        http_manager.client,
        "GET",
        f"{settings.mojang_session_base}/session/minecraft/profile/{uuid_clean}",
        expect_status={200, 204, 404},
    )
    if resp.status_code in (204, 404):
        raise APINotFoundError(f"皮肤信息不存在：{uuid}")
    profile = json.loads(resp.text)
    result: dict = {"name": profile.get("name"), "uuid": profile.get("id")}
    for prop in profile.get("properties", []):
        if prop.get("name") == "textures":
            try:
                decoded = base64.b64decode(prop.get("value", ""))
                result["textures"] = json.loads(decoded).get("textures", {})
            except Exception:  # noqa: BLE001
                result["textures"] = {}
    return result


async def resolve_player(name_or_uuid: str) -> dict:
    """统一解析：输入名称或 UUID，返回完整玩家身份信息。

    返回：
    {
        "uuid": "带横杠 UUID",
        "uuid_clean": "无横杠 UUID",
        "current_name": "当前用户名",
        "name_history": [{name, date}, ...],
        "history_known": 历史用户名有没有查到,
        "skin": {textures 信息}
    }
    """
    input_stripped = name_or_uuid.strip()

    if _is_uuid(input_stripped):
        uuid_clean = input_stripped.replace("-", "")
    else:
        uuid_clean = await name_to_uuid(input_stripped)

    uuid_dashed = "-".join(
        [
            uuid_clean[0:8],
            uuid_clean[8:12],
            uuid_clean[12:16],
            uuid_clean[16:20],
            uuid_clean[20:32],
        ]
    )

    # 三个数据源互不依赖，并发查询：当前名称（必选）/ 历史用户名（第三方，可降级）/ 皮肤（可选）
    current_name, name_history, skin_res = await asyncio.gather(
        get_current_name(uuid_clean),
        get_name_history(uuid_clean),
        get_skin_info(uuid_clean),
        return_exceptions=True,
    )
    if isinstance(current_name, BaseException):
        raise current_name
    if isinstance(name_history, BaseException):
        raise name_history
    if isinstance(skin_res, BaseException) and not isinstance(skin_res, APINotFoundError):
        raise skin_res
    history_known = bool(name_history)
    if not name_history:
        # 降级：至少包含当前名称
        name_history = [{"name": current_name, "date": ""}]

    skin: dict = {} if isinstance(skin_res, BaseException) else skin_res

    return {
        "uuid": uuid_dashed,
        "uuid_clean": uuid_clean,
        "current_name": current_name,
        "name_history": name_history,
        "history_known": history_known,
        "skin": skin,
    }

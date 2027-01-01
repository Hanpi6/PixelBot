"""SkyBlock 玩家数据服务。

- Hypixel /v2/skyblock/profiles 响应体积大（压缩后 ~1.2MB/次），使用 SQLite 压缩缓存 + TTL + 单飞锁
- 对缺失/未解锁字段返回 None 或空，不伪装成 0
- 解析 Profile / 技能 / Slayer / 地牢 / Kuudra / Bestiary / Collections / Minions /
  Accessory / Pets / Garden / Rift / 博物馆（按需 + 独立缓存）
- 保存玩家查询快照（用于历史记录）
"""

from __future__ import annotations

import json
from typing import Any

import structlog
from sqlalchemy import select

import app.database as db
from app.core import persistent_cache as pc
from app.core.config.settings import settings
from app.core.cpu import run_cpu
from app.core.exceptions import APINotFoundError, APIError
from app.core.http_client import APIClient, http_manager
from app.core.numbers import to_float
from app.core.timeutil import utcnow
from app.database.models_business import PlayerSnapshot
from app.gamedata import load
from app.services.minecraft.player import _is_uuid, known_name, name_to_uuid
from app.services.skyblock import leveling as lv
from app.services.skyblock import resources
from app.services.skyblock.nbt import parse_container_items

logger = structlog.get_logger("skyblock.player")

_skyblock_api = APIClient(
    name="hypixel_skyblock",
    base_url=settings.hypixel_api_base,
    rate=settings.hypixel_rate_limit_per_min / 60.0,
    burst=5,
    timeout=25.0,
)


async def _fetch_json_cached(
    cache_key: str,
    url: str,
    params: dict[str, Any],
    ttl: int,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """带持久缓存与单飞锁的 Hypixel GET 请求。"""
    if not settings.hypixel_api_key:
        raise APIError("Hypixel API Key 未配置")

    async def fetch() -> tuple[bytes, dict[str, Any]]:
        resp = await _skyblock_api.request(
            http_manager.client,
            "GET",
            url,
            params=params,
            headers={"API-Key": settings.hypixel_api_key},
            expect_status={200, 404},
        )
        if resp.status_code == 404:
            raise APINotFoundError("Hypixel API 资源不存在（404）")
        data = await run_cpu(json.loads, resp.text)
        if not data.get("success"):
            raise APIError(f"Hypixel API 返回失败：{data.get('cause', '未知')}")
        return resp.content, data

    return await pc.get_or_fetch(cache_key, ttl, fetch, force=force)


# ============ Profiles ============


async def get_profiles(uuid: str, force: bool = False) -> list[dict[str, Any]]:
    """获取玩家全部 SkyBlock Profile（原始结构，带持久缓存）。"""
    uuid_clean = uuid.replace("-", "")
    data = await _fetch_json_cached(
        f"skyblock:profiles:{uuid_clean}",
        f"{settings.hypixel_api_base}/v2/skyblock/profiles",
        {"uuid": uuid_clean},
        settings.profile_cache_ttl,
        force=force,
    )
    profiles = data.get("profiles")
    if profiles is None:
        raise APINotFoundError(f"该玩家没有 SkyBlock 数据：{known_name(uuid_clean) or uuid}")
    return profiles


def _member_for(profile: dict[str, Any], uuid: str) -> dict[str, Any] | None:
    members = profile.get("members") or {}
    uuid_clean = uuid.replace("-", "")
    member = members.get(uuid_clean)
    if member is None:
        member = members.get(uuid)
    if member is None:
        for k, v in members.items():
            if str(k).replace("-", "").lower() == uuid_clean.lower():
                return v
    return member


def left_at(member: dict[str, Any] | None) -> int | None:
    """退出这个合作存档的时间（毫秒）；还在里面时返回 None。退出的人的资料会一直留在存档里。"""
    notice = ((member or {}).get("profile") or {}).get("deletion_notice")
    return int(to_float(notice.get("timestamp")) or 0) if isinstance(notice, dict) else None


def invited(member: dict[str, Any] | None) -> bool:
    """收到邀请，但还没有加入。"""
    invitation = ((member or {}).get("profile") or {}).get("coop_invitation")
    return isinstance(invitation, dict) and invitation.get("confirmed") is False


def in_coop(member: dict[str, Any] | None) -> bool:
    return isinstance(member, dict) and left_at(member) is None and not invited(member)


def find_profile(
    profiles: list[dict[str, Any]], uuid: str, profile_name: str | None = None
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """选择 Profile：指定名称 > 该账号选中的 > 第一个包含该成员/第一个。已经退出的合作存档排在最后。"""
    uuid_clean = uuid.replace("-", "")
    with_member = sorted((p for p in profiles if _member_for(p, uuid_clean) is not None), key=lambda p: not in_coop(_member_for(p, uuid_clean)))
    candidates = with_member or profiles
    if not candidates:
        raise APINotFoundError("该玩家没有可用的 SkyBlock Profile")

    if profile_name:
        target = profile_name.strip().lower()
        for p in candidates + profiles:
            if (p.get("cute_name") or "").lower() == target:
                return p, _member_for(p, uuid_clean)
        for p in candidates + profiles:
            if (p.get("profile_id") or "").lower().startswith(target):
                return p, _member_for(p, uuid_clean)
        names = "、".join((p.get("cute_name") or "未命名") for p in candidates)
        raise APINotFoundError(f"找不到 Profile「{profile_name}」，可用：{names}")

    selected = next((p for p in candidates if p.get("selected") and in_coop(_member_for(p, uuid_clean))), None)
    profile = selected or candidates[0]
    return profile, _member_for(profile, uuid_clean)


# ============ 解析 ============


def parse_member_summary(profile: dict[str, Any], uuid: str) -> dict[str, Any] | None:
    """解析单个 profile 中指定成员的完整摘要（缺失字段返回 None，不填 0）。"""
    member = _member_for(profile, uuid)
    if member is None:
        return None

    result: dict[str, Any] = {
        "profile_id": profile.get("profile_id"),
        "cute_name": profile.get("cute_name"),
        "is_selected": bool(profile.get("selected")),
        "game_mode": profile.get("game_mode") or "normal",
        "in_coop": in_coop(member),
        "members_count": sum(in_coop(m) for m in (profile.get("members") or {}).values()),
    }

    # ---- 货币 / 银行 ----
    currencies = member.get("currencies") or {}
    result["coin_purse"] = to_float(currencies.get("coin_purse"))
    essence = currencies.get("essence") or {}
    result["essence"] = {
        str(k): (v.get("current") if isinstance(v, dict) else None)
        for k, v in essence.items()
    }
    banking = profile.get("banking") or {}
    result["bank_balance"] = to_float(banking.get("balance"))
    result["personal_bank"] = to_float((member.get("profile") or {}).get("bank_account"))

    # ---- SkyBlock Level ----
    leveling = member.get("leveling") or {}
    sb = lv.skyblock_level(leveling.get("experience"))
    result["sb_level"] = sb["level"]
    result["sb_level_xp"] = sb["xp"]
    result["sb_progress"] = sb["progress"]
    result["pet_score"] = leveling.get("highest_pet_score")

    # ---- 技能 ----
    player_data = member.get("player_data") or {}
    exp_map = player_data.get("experience") or {}
    skills: dict[str, dict[str, Any]] = {}
    caps = lv.skill_caps(member)
    for key, xp in exp_map.items():
        if key not in lv.SKILL_NAMES:
            continue
        try:
            xp_val = float(xp)
        except (TypeError, ValueError):
            continue
        info = lv.skill_level(key, xp_val, caps)
        skills[key] = info
    result["skills"] = skills

    # ---- Slayer ----
    slayer_bosses = (member.get("slayer") or {}).get("slayer_bosses") or {}
    slayer_result: dict[str, dict[str, Any]] = {}
    for boss, data in slayer_bosses.items():
        if not isinstance(data, dict):
            continue
        xp = data.get("xp")
        lvl_info = lv.slayer_level(boss, xp)
        tiers = {int(k.rsplit("_", 1)[1]) + 1: int(to_float(v) or 0) for k, v in data.items() if k.startswith("boss_kills_tier_") and k.rsplit("_", 1)[1].isdigit()}
        info = lv.SLAYERS.get(boss) or {}
        count = max([info.get("tiers", 0), *tiers])  # 新增的难度出现在数据里就会显示
        slayer_result[boss] = {
            "name": f"{info['name']} {info['en']}" if info else boss.replace("_", " ").title(),
            "icon": info.get("icon"),
            "level": lvl_info["level"],
            "max_level": lvl_info["max_level"],
            "progress": lvl_info["progress"],
            "xp_to_next": lvl_info["xp_to_next"],
            "maxed": lvl_info["maxed"],
            "xp": xp,
            "tiers": [{"tier": t, "kills": tiers.get(t, 0)} for t in range(1, count + 1)],
            "kills_total": sum(tiers.values()) if tiers else None,
        }
    result["slayer"] = slayer_result

    # ---- 地牢 ----
    dungeons = member.get("dungeons") or {}
    dtypes = dungeons.get("dungeon_types") or {}
    catacombs = dtypes.get("catacombs") or {}
    master = dtypes.get("master_catacombs") or {}
    cat_info = lv.catacombs_level(catacombs.get("experience"))
    result["catacombs_level"] = cat_info["level"] if catacombs.get("experience") is not None else None
    result["catacombs_xp"] = catacombs.get("experience")
    result["catacombs_progress"] = cat_info["progress"]
    result["catacombs_maxed"] = cat_info["maxed"]
    result["catacombs_detail"] = cat_info

    classes: dict[str, dict[str, Any]] = {}
    played = dungeons.get("player_classes") or {}
    for cls in dict.fromkeys([*(load("dungeons")["classes"] if played or catacombs.get("experience") else ()), *played]):
        data = played.get(cls)
        xp = (data or {}).get("experience")
        info = load("dungeons")["classes"].get(cls) or {}
        classes[cls] = {**lv.dungeon_level(xp), "name": info.get("name", cls.title()), "icon": info.get("icon")}
    result["dungeon_classes"] = classes
    result["selected_dungeon_class"] = dungeons.get("selected_dungeon_class")

    def _parse_floors(dtype: dict[str, Any], master_mode: bool = False) -> list[dict[str, Any]]:
        completions = dtype.get("tier_completions") or {}
        scores = dtype.get("best_score") or {}
        fastest = dtype.get("fastest_time") or {}
        fastest_s = dtype.get("fastest_time_s") or {}
        fastest_sp = dtype.get("fastest_time_s_plus") or {}
        floors = []
        for k in sorted(
            (str(x) for x in completions.keys() if str(x).isdigit()), key=lambda x: int(x)
        ):
            fi = int(k)
            floors.append(
                {
                    "floor": fi,
                    "name": ("M" if master_mode else "F") + str(fi),
                    "completions": int(to_float(completions.get(k)) or 0),
                    "best_score": to_float(scores.get(k)),
                    "fastest_ms": to_float(fastest.get(k)),
                    "fastest_s": to_float(fastest_s.get(k)),
                    "fastest_s_plus": to_float(fastest_sp.get(k)),
                }
            )
        return floors

    result["dungeon_floors"] = _parse_floors(catacombs)
    result["master_floors"] = _parse_floors(master, master_mode=True)
    result["dungeon_secrets"] = dungeons.get("secrets")

    # ---- 山心 / 树心 ----
    tree = member.get("skill_tree") or {}
    tree_xp = tree.get("experience") or {}
    mining_xp = tree_xp.get("mining") if isinstance(tree_xp, dict) else None
    if mining_xp is None:
        mining_xp = (member.get("mining_core") or {}).get("experience")
    result["hotm"] = lv.tier_level(mining_xp, load("game")["hotm_xp"]) if mining_xp is not None else None
    forest_xp = tree_xp.get("foraging") if isinstance(tree_xp, dict) else None
    result["hotf"] = lv.tier_level(forest_xp, load("game")["hotf_xp"]) if forest_xp is not None else None

    # ---- Kuudra / 绯红岛 ----
    nether = member.get("nether_island_player_data") or {}
    kuudra_tiers = {}
    kc = nether.get("kuudra_completed_tiers") or {}
    if isinstance(kc, dict):
        known = [t for t in load("game")["kuudra"] if t in kc]
        kuudra_tiers = {t: kc[t] for t in [*known, *(k for k in kc if k not in known and "highest" not in k)]}
    result["kuudra"] = {
        "tiers": kuudra_tiers,
        "faction": nether.get("selected_faction"),
        "mages_reputation": to_float(nether.get("mages_reputation")),
        "barbarians_reputation": to_float(nether.get("barbarians_reputation")),
        "dojo": sum(to_float(v) or 0 for k, v in (nether.get("dojo") or {}).items() if k.startswith("dojo_points_")) or None,
    }

    # ---- Bestiary ----
    bestiary = member.get("bestiary") or {}
    milestones = bestiary.get("milestone") or {}
    kills_map = bestiary.get("kills") or {}
    result["bestiary"] = {
        "last_claimed_milestone": milestones.get("last_claimed_milestone"),
        "kills_total": sum(int(to_float(v) or 0) for v in kills_map.values() if isinstance(v, (int, float))) if kills_map else None,
    }

    # ---- Collections ----
    collection = member.get("collection") or {}
    coll_items: dict[str, int] = {}
    for k, v in collection.items():
        val = to_float(v)
        if val is not None:
            coll_items[str(k)] = int(val)
    result["collections"] = coll_items

    # ---- Minions ----
    crafted_generators = player_data.get("crafted_generators") or []
    minion_types: set[str] = set()
    for name in crafted_generators:
        s = str(name)
        if "_" in s:
            base, _, tier_s = s.rpartition("_")
            if tier_s.isdigit():
                minion_types.add(base)
    result["minions"] = {
        "crafted_total": len(crafted_generators) or None,  # 读不到时是 None
        "unique_types": len(minion_types) or None,
    }

    # ---- Fairy Souls ----
    fairy = member.get("fairy_soul") or {}
    result["fairy_souls_collected"] = fairy.get("total_collected")

    # ---- Accessory Bag / Magical Power ----
    accessory_storage = member.get("accessory_bag_storage") or {}
    result["accessory"] = {
        "magical_power": accessory_storage.get("highest_magical_power"),
        "selected_power": accessory_storage.get("selected_power"),
    }

    # ---- Pets ----
    pets_raw = (member.get("pets_data") or {}).get("pets") or []
    pets: list[dict[str, Any]] = []
    active_pet = None
    for pet in pets_raw:
        if not isinstance(pet, dict):
            continue
        ptype = str(pet.get("type") or "")
        base_tier = str(pet.get("tier") or "").lower()
        tier = lv.pet_tier(ptype, base_tier, pet.get("heldItem"))
        lvl_info = lv.pet_level(ptype, tier, pet.get("exp"))
        entry = {
            "type": ptype,
            "name": ptype.replace("_", " ").title(),
            "tier": tier,
            "base_tier": base_tier,  # 没有 Tier Boost 时的稀有度
            "tier_name": lv.PET_RARITY_NAMES.get(tier, tier.title() if tier else "未知"),
            "level": lvl_info["level"],
            "max_level": lvl_info["max_level"],
            "progress": lvl_info["progress"],
            "xp": pet.get("exp"),
            "xp_to_next": lvl_info["xp_to_next"],
            "xp_max": lvl_info["xp_max"],
            "candy": pet.get("candyUsed"),
            "active": bool(pet.get("active")),
            "held_item": pet.get("heldItem"),
            "soulbound": bool(pet.get("petSoulbound")),
            "skin": pet.get("skin"),
            "uuid": pet.get("uuid"),
        }
        pets.append(entry)
        if entry["active"] and active_pet is None:
            active_pet = entry
    pets.sort(key=lambda x: (x["level"], x["max_level"]), reverse=True)
    result["pets"] = pets
    result["active_pet"] = active_pet

    # ---- Garden（基础数据，花园详情需单独端点）----
    result["garden_player"] = {"copper": (member.get("garden_player_data") or {}).get("copper")}

    # ---- Rift ----
    result["rift"] = {"present": bool(member.get("rift"))}
    return result


def _parse_summaries(profiles: list[dict[str, Any]], uuid: str) -> list[dict[str, Any]]:
    parsed = (parse_member_summary(p, uuid) for p in profiles)
    return sorted((s for s in parsed if s is not None), key=lambda s: not s["in_coop"])  # 已经退出的存档排在最后


async def query_player_summary(
    name_or_uuid: str,
    profile_name: str | None = None,
    *,
    refresh: bool = False,
) -> dict[str, Any]:
    """查询玩家 SkyBlock 摘要（名称或 UUID 均可）。"""
    uuid = name_or_uuid if _is_uuid(name_or_uuid) else await name_to_uuid(name_or_uuid)
    resources.ensure()
    profiles = await get_profiles(uuid, force=refresh)

    summaries = await run_cpu(_parse_summaries, profiles, uuid)
    if not summaries:
        raise APINotFoundError("该玩家没有任何 SkyBlock Profile 数据")

    chosen = None
    if profile_name:
        target = profile_name.strip().lower()
        chosen = next(
            (s for s in summaries if (s.get("cute_name") or "").lower() == target),
            None,
        )
        if chosen is None:
            chosen = next(
                (s for s in summaries if (s.get("profile_id") or "").lower().startswith(target)),
                None,
            )
        if chosen is None:
            names = "、".join((s.get("cute_name") or "未命名") for s in summaries)
            raise APINotFoundError(f"找不到 Profile「{profile_name}」，可用：{names}")
    else:
        chosen = next((s for s in summaries if s.get("is_selected") and s["in_coop"]), summaries[0])

    await save_snapshot(uuid, chosen)
    raw = next((p for p in profiles if p.get("profile_id") == chosen["profile_id"]), {})

    return {
        "uuid": uuid,
        "selected": chosen,
        "profiles": summaries,
        "profile_count": len(summaries),
        "fetched_at": utcnow().isoformat(),
        # 原始数据，只给需要读物品、算进度的查询使用，不会保存
        "member": _member_for(raw, uuid) or {},
        "team": [m for m in (raw.get("members") or {}).values() if isinstance(m, dict)],
        "raw_profiles": profiles,
    }


# ============ 博物馆 / 花园（按需加载） ============


async def _fetch_museum_data(profile_id: str) -> dict[str, Any]:
    return await _fetch_json_cached(
        f"skyblock:museum:{profile_id}",
        f"{settings.hypixel_api_base}/v2/skyblock/museum",
        {"profile": profile_id},
        settings.museum_cache_ttl,
    )


async def get_museum(profile_id: str, member_uuid: str) -> dict[str, Any]:
    """博物馆摘要（响应约 600KB，独立缓存 24h，仅在 /sbmuseum 时调用）。"""
    data = await _fetch_museum_data(profile_id)
    members = data.get("members") or {}
    uuid_clean = member_uuid.replace("-", "")
    member = members.get(uuid_clean) or members.get(member_uuid)
    if member is None:
        return {"available": False, "reason": "该成员没有博物馆数据"}
    donated_groups = member.get("items") or {}
    donated_count = 0
    for group in donated_groups.values():
        if not isinstance(group, dict):
            continue
        items_map = group.get("items")
        if isinstance(items_map, dict) and items_map.get("data"):
            donated_count += len(parse_container_items(items_map.get("data"))) or 1
        else:
            donated_count += 1
    return {
        "available": True,
        "value": member.get("value"),
        "appraisal": member.get("appraisal"),
        "donated_groups": len(donated_groups),
        "donated_items": donated_count,
    }


def _parse_museum_items(data: dict[str, Any]) -> dict[str, list[tuple[str, dict[str, Any]]]]:
    """解析博物馆所有成员的已捐赠物品（排除 borrowing 借用展示），键为无横杠 UUID。

    返回 {uuid_clean: [("博物馆 Museum", item_dict), ...]}，供 Networth 计入博物馆资产。
    """
    out: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for member_key, member in (data.get("members") or {}).items():
        if not isinstance(member, dict):
            continue
        entries: list[tuple[str, dict[str, Any]]] = []
        for group in (member.get("items") or {}).values():
            if not isinstance(group, dict) or group.get("borrowing"):
                continue
            blob = group.get("items")
            if isinstance(blob, dict) and blob.get("data"):
                for it in parse_container_items(blob.get("data")):
                    entries.append(("博物馆 Museum", it))
        special = member.get("special") or []
        if isinstance(special, list):
            for sp in special:
                if not isinstance(sp, dict):
                    continue
                blob = sp.get("items")
                if isinstance(blob, dict) and blob.get("data"):
                    for it in parse_container_items(blob.get("data")):
                        entries.append(("博物馆 Museum", it))
        out[str(member_key).replace("-", "")] = entries
    return out


async def get_museum_items_for_profile(
    profile_id: str,
) -> dict[str, list[tuple[str, dict[str, Any]]]]:
    """拉取（24h 缓存）并解析博物馆物品。"""
    return await run_cpu(_parse_museum_items, await _fetch_museum_data(profile_id))


async def get_garden_raw(profile_id: str) -> dict[str, Any]:
    """花园的原始资料（响应约 3KB，缓存 1h）。"""
    data = await _fetch_json_cached(f"skyblock:garden:{profile_id}", f"{settings.hypixel_api_base}/v2/skyblock/garden", {"profile": profile_id}, settings.garden_cache_ttl)
    return data.get("garden") or {}


async def get_donated_ids(profile_id: str, member_uuid: str) -> list[str] | None:
    """这个成员捐给博物馆的物品 ID（套装是套装名）。资料里没有这个成员时是 None。"""
    members = (await _fetch_museum_data(profile_id)).get("members") or {}
    member = members.get(member_uuid.replace("-", "")) or members.get(member_uuid)
    return None if member is None else [str(k) for k in (member.get("items") or {})]


async def get_bingo(uuid: str) -> list[dict[str, Any]]:
    """玩家参加过的每一期 Bingo（缓存 1 小时）。"""
    clean = uuid.replace("-", "")
    data = await _fetch_json_cached(f"skyblock:bingo:{clean}", f"{settings.hypixel_api_base}/v2/skyblock/bingo", {"uuid": clean}, 3600)
    return [e for e in data.get("events") or [] if isinstance(e, dict)]


# ============ 快照 ============


async def save_snapshot(uuid: str, summary: dict[str, Any]) -> bool:
    """记下查询时的等级和钱包（同一 profile 在 SNAPSHOT_MIN_INTERVAL 内只保存一次）。

    只存这两个数字：完整资料每次有几十 KB，而且没有功能会读取，会让数据库很快变大。
    """
    try:
        async with db.async_session_factory() as session:
            stmt = (
                select(PlayerSnapshot)
                .where(
                    PlayerSnapshot.uuid == uuid.replace("-", ""),
                    PlayerSnapshot.profile_id == str(summary.get("profile_id") or ""),
                )
                .order_by(PlayerSnapshot.created_at.desc())
                .limit(1)
            )
            latest = (await session.execute(stmt)).scalar_one_or_none()
            now = utcnow()
            if latest is not None and settings.snapshot_min_interval > 0:
                age = (now - latest.created_at).total_seconds()
                if 0 <= age < settings.snapshot_min_interval:
                    return False
            session.add(
                PlayerSnapshot(
                    uuid=uuid.replace("-", ""),
                    profile_id=str(summary.get("profile_id") or ""),
                    profile_name=str(summary.get("cute_name") or ""),
                    sb_level=summary.get("sb_level"),
                    coin_purse=summary.get("coin_purse"),
                    data_json="{}",
                    created_at=now,
                )
            )
            await session.commit()
            return True
    except Exception as e:  # noqa: BLE001
        logger.warning("snapshot_save_failed", error=repr(e))
        return False

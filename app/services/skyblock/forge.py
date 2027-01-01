"""锻造完成推送。

- /forgenotify：玩家自己发一次，按当时查到的结果在本机算好时间，安排一轮推送，之后不再查询。
- 后台「更新订阅」里的锻造监控：按设置的间隔查询玩家，只有管理员可以添加；超级管理员也可以用 /forgemonitor。

完成时间相近的物品合成一条推送。时间的算法在 extras.forge_jobs，和 /forge 一样。
"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog

from app.core import persistent_cache as pc
from app.core.cache import TTLCache
from app.core.config.settings import settings
from app.core.timeutil import from_ms, now_ms
from app.services import mayor
from app.services import output_system as out
from app.services.notifications import notifier
from app.services.notifications.templates import render_forge, render_update
from app.services.skyblock import player as sb_player
from app.services.skyblock.extras import forge_jobs, forge_note, when
from app.services.updates.common import UpdateItem

logger = structlog.get_logger("forge")
MAX_PLAYERS = 20  # 后台最多监控这么多名玩家，每次查询都要读取完整的存档
_RETRY = 600_000  # 监控查询失败后，隔这么久再试（毫秒）
_fresh: TTLCache[bool] = TTLCache(maxsize=256, default_ttl=30.0)  # 刚读过最新存档的玩家，连续发送时不重复下载


async def _jobs(uuid: str, profile: str | None = None, *, refresh: bool = True) -> list[dict[str, Any]]:
    return forge_jobs((await sb_player.query_player_summary(uuid, profile, refresh=refresh))["member"], await cole_start())


async def cole_start() -> int | None:
    """市长或部长的 Molten Forge 从什么时候开始生效（毫秒）；没有时是 0，读不到时是 None。"""
    try:
        now = (await mayor.get_election())["mayor"]
    except Exception as e:  # noqa: BLE001
        logger.info("forge_mayor_unavailable", error=repr(e))
        return None
    perks = {*(p["name"] for p in now["perks"]), (now["minister"] or {}).get("perk_name")}
    return int(mayor.election_window(now["election_year"])[1].timestamp() * 1000) if "Molten Forge" in perks else 0


def batches(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """[{at, items}]：从最早完成的一件算起，几分钟内完成的合成一批，在最后一件完成时推送。"""
    plan: list[dict[str, Any]] = []
    for job in sorted(jobs, key=lambda j: (j["end"], j["slot"])):
        if plan and job["end"] - plan[-1]["items"][0]["end"] <= settings.forge_merge_minutes * 60_000:
            plan[-1]["items"].append(job)
            plan[-1]["at"] = job["end"]
        else:
            plan.append({"at": job["end"], "items": [job]})
    return plan


# ---------- /forgenotify ----------
def _mention(text: str, qq: str) -> str:
    """群里的推送在最后 @ 本人。"""
    return f"{text}\n[CQ:at,qq={qq}]"


_arm_lock = asyncio.Lock()  # 连续发两次时不会各排一份


async def arm(qq: str, group: str | None, uuid: str, player: str, profile: str | None = None) -> dict[str, Any]:
    """取消这个 QQ 上一轮还没到时间的推送，按最新结果重新安排。查询失败时保留原来的。"""
    async with _arm_lock:
        return await _arm(qq, group, uuid, player, profile)


async def _arm(qq: str, group: str | None, uuid: str, player: str, profile: str | None) -> dict[str, Any]:
    jobs = await _jobs(uuid, profile, refresh=not _fresh.get(uuid))
    _fresh.set(uuid, True)
    now = now_ms()
    plan = batches([j for j in jobs if j["end"] and j["end"] > now])
    await notifier.cancel(f"forge:{qq}:", due=False)
    places = [("private", qq), *([("group", group)] if group else [])]
    reached: set[str] = set()
    for i, batch in enumerate(plan):
        text = await render_forge(player, batch["items"])
        for kind, target in places:
            content = _mention(text, qq) if kind == "group" else text
            if await notifier.enqueue(f"forge:{qq}:{now}:{i}", kind, target, content, priority="high", at=from_ms(batch["at"])):
                reached.add(kind)
    return {
        "player": player,
        "pushes": [{"time": when(b["at"]), "items": [{**j, "time": when(j["end"])} for j in b["items"]]} for b in plan],
        "note": forge_note(jobs),
        "reached": True,
        "count": sum(len(b["items"]) for b in plan),
        "done": [j for j in jobs if j["end"] and j["end"] <= now],
        "unknown": [j for j in jobs if not j["end"]],
        "group": "group" in reached,
        "private": "private" in reached,
    }


async def confirm(qq: str, player: str, pushes: list[dict[str, Any]] | None = None) -> bool:
    """开启后私聊发一条确认，返回有没有送达。pushes 是 arm 的结果，不写时是持续监控。

    不用是好友，但 NeroNet 只能回复最近 7 天私聊过机器人的群成员，没有的话送不到。
    """
    text = await out.render("forge.confirm", player=player, monitor=pushes is None, items=[i for p in pushes or [] for i in p["items"]])
    return await notifier.direct(qq, text.strip()[:1800])


async def cancel(qq: str) -> None:
    """取消这个 QQ 还没送达的推送。"""
    await notifier.cancel(f"forge:{qq}:")


async def push_test(qq: str, group: str | None, player: str) -> bool:
    """把示例推送发到正式推送会到的位置。"""
    text = await render_update({"source": "forge"}, player)
    done = await notifier.enqueue_test(f"forge:{qq}", [{"target_type": "private", "target_id": qq}], text)
    if group:
        await notifier.enqueue_test(f"forge:{qq}", [{"target_type": "group", "target_id": group}], _mention(text, qq))
    return bool(done["queued"])


# ---------- 锻造监控 ----------
def _key(uuid: str) -> str:
    return f"forge_watch:{uuid}"


async def needs_check(uuid: str) -> bool:
    """该查询了，或者有一批到时间了。机器人每分钟看一次，其余时候不做任何事。"""
    state, now = await pc.get_json(_key(uuid)) or {}, now_ms()
    return now >= state.get("next", 0) or any(b["at"] <= now for b in state.get("plan") or [])


async def fetch(uuid: str, name: str, *, force: bool = False) -> list[UpdateItem]:
    """到时间的批次。第一次查询只记下正在锻造的物品，之前已经完成的不推送。"""
    state, now = await pc.get_json(_key(uuid)) or {}, now_ms()
    plan = state.get("plan") or []
    ready = [b for b in plan if b["at"] <= now]
    waiting = [b for b in plan if b["at"] > now]
    sent = {*(state.get("sent") or []), *_starts(ready)}  # 上次查询之后已经推送的，物品可能还留在格子里
    kept = {**state, "plan": waiting, "sent": sorted(sent)}
    if force or now >= state.get("next", 0):
        try:
            jobs = await _jobs(uuid)
        except Exception:
            await pc.set_json(_key(uuid), {**kept, "next": now + _RETRY})
            if not ready:
                raise
        else:
            # 上次查询之后完成的（包括查询间隔内开始又完成的），加上还在等同一批的
            since, held = state.get("checked", now), _starts(waiting)
            fresh = [j for j in jobs if j["end"] and _start(j) not in sent and (j["end"] > since or _start(j) in held)]
            planned = batches(fresh)
            ready += [b for b in planned if b["at"] <= now]
            await pc.set_json(_key(uuid), {"checked": now, "next": now + settings.forge_watch_interval * 1000, "plan": [b for b in planned if b["at"] > now]})
    else:
        await pc.set_json(_key(uuid), kept)
    return [
        UpdateItem(
            source="forge", ref_id=uuid, event_key=f"{b['at']}:{','.join(j['slot'] for j in b['items'])}", category="done",
            title=f"{name} 的锻造已完成：{'、'.join(j['name'] for j in b['items'])}", summary="", published_at=from_ms(b["at"]), details={"items": b["items"]},
        )
        for b in ready
    ]  # fmt: skip


def _start(job: dict[str, Any]) -> str:
    return f"{job['slot']}:{job['start']}"


def _starts(plan: list[dict[str, Any]]) -> set[str]:
    return {_start(j) for b in plan for j in b["items"]}

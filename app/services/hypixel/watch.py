"""玩家上下线：比较这次和上次看到的在线状态，有变化时给出一条更新。

平时只读 /v2/status（几百字节），状态变了才读 /v2/player 拿准确的登录、退出时间。
Hypixel 的开发者规定不允许持续轮询玩家资料，所以默认关闭、间隔可调、人数有上限。
"""

from __future__ import annotations

from typing import Any

from app.core import persistent_cache as pc
from app.core.timeutil import from_ms, now_ms
from app.services.hypixel import player as api
from app.services.hypixel.stats import game_name
from app.services.updates.common import UpdateItem

MAX_PLAYERS = 40  # 所有群和用户加起来最多监控这么多人
_HOLD = 3  # 状态已离线、但退出时间还没更新时，最多多等几次（换服务器时会短暂显示离线）


def _key(uuid: str) -> str:
    return f"player_watch:{uuid}"


async def state(uuid: str) -> dict[str, Any]:
    """上次看到的状态：{online, at, game}，还没检查过时是空的。"""
    return await pc.get_json(_key(uuid)) or {}


def _times(raw: dict[str, Any]) -> tuple[int, int]:
    return int(raw.get("lastLogin") or 0), int(raw.get("lastLogout") or 0)


async def require_visible(uuid: str) -> None:
    if not any(_times(await api.fetch_player(uuid))):
        raise ValueError("该玩家未公开在线状态，无法监控")


async def fetch(uuid: str, name: str) -> list[UpdateItem]:
    """没有变化时返回空列表。第一次检查返回现在的状态，由订阅记为基线，不推送。"""
    saved = await state(uuid)
    session = await api.fetch_session(uuid)
    online = bool(session.get("online"))
    if saved and online == saved["online"]:
        if saved.pop("hold", 0):
            await pc.set_json(_key(uuid), saved)
        return []
    raw = await api.fetch_player(uuid)
    login, logout = _times(raw)
    if not login and not logout:
        raise ValueError("该玩家未公开在线状态")
    if saved and not online and login > logout and saved.get("hold", 0) < _HOLD:
        await pc.set_json(_key(uuid), {**saved, "hold": saved.get("hold", 0) + 1})
        return []
    at = login if online else logout if logout > login else now_ms()
    game = game_name(session.get("gameType"), session.get("mode")) if online else ""
    await pc.set_json(_key(uuid), {"online": online, "at": at, "game": game})
    return [
        UpdateItem(
            source="player",
            ref_id=uuid,
            event_key=f"{'online' if online else 'offline'}:{at}",
            category="online" if online else "offline",
            title=str(raw.get("displayname") or name),
            summary="",
            published_at=from_ms(at),
            details={"game": game, "minutes": 0 if online or not login or at < login else (at - login) // 60000},
        )
    ]

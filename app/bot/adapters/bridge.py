"""通用接口：其他机器人框架用 WebSocket 接进来，填写 BRIDGE_TOKEN 后启用。

AstrBot 的插件在 integrations/astrbot_plugin_pixelbot/。格式见 docs/接入其他平台.md。

编号：对方平台的用户和群换成 20 位数字，由平台、种类和原编号算出，每次都一样。
这样不同平台的编号不会相同，别人也不能在 Telegram 等平台用同样的数字冒充 QQ 里的管理员。
OneBot（QQ）的编号保持原样，和直接接入时是同一个人。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import itertools
import json
import secrets
from http import HTTPStatus
from typing import Any

import structlog
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from app.bot import core
from app.core.config.settings import settings

logger = structlog.get_logger("bot.bridge")
_QQ = {"aiocqhttp", "onebot", "qq"}  # 编号就是 QQ 号的平台
_TIMEOUT = 60.0  # 对方多久没有回报就当作失败


def make_id(platform: str, kind: str, original: str) -> str:
    """kind 是 user 或 group。"""
    if platform in _QQ and original.isascii() and original.isdigit() and len(original) <= 12:
        return original
    number = int.from_bytes(hashlib.sha256(f"{platform}\n{kind}\n{original}".encode()).digest()[:8]) % 10**19
    return f"9{number:019d}"


def _pack(message: core.Message) -> list[dict[str, str]]:
    return [{"type": s.type, **{k: base64.b64encode(v).decode() if isinstance(v, bytes) else v for k, v in s.data.items()}} for s in message]


class BridgeBot(core.Bot):
    platform = "bridge"

    def __init__(self) -> None:
        self._clients: list[ServerConnection] = []
        self._home: dict[tuple[str, str], ServerConnection] = {}  # 最近从哪个连接收到这个人或群的消息
        self._waiting: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._number = itertools.count(1)

    @property
    def self_id(self) -> str:  # type: ignore[override]
        return str(len(self._clients)) if self._clients else ""

    def owns(self, target_id: str) -> bool:
        return len(target_id) >= 20 or not settings.qq_enabled

    # ---------- 发送 ----------

    async def _deliver(self, target_type: str, target_id: str, message: core.Message, event: core.MessageEvent | None) -> str:
        home = event.raw if event else self._home.get((target_type, target_id))
        # 重启后还不知道是哪个连接的，逐个询问；已经成功的不再问下一个
        clients = [home] if home in self._clients else [] if event else list(self._clients)
        if not clients:
            raise RuntimeError("没有框架连接到通用接口")
        data = {"type": "send", "to": {"type": target_type, "id": target_id}, "reply_to": event.message_id if event else "", "message": _pack(message)}
        error = ""
        for client in clients:
            result = await self._ask(client, data)
            if result.get("ok"):
                return str(result.get("message_id") or "")
            error = str(result.get("error") or "对方没有说明原因")[:300]
        raise core.ActionFailed(error)

    async def _ask(self, client: ServerConnection, data: dict[str, Any]) -> dict[str, Any]:
        number = next(self._number)
        future = self._waiting[number] = asyncio.get_running_loop().create_future()
        try:
            await client.send(json.dumps({**data, "id": number}, ensure_ascii=False))
            return await asyncio.wait_for(future, _TIMEOUT)
        finally:
            self._waiting.pop(number, None)

    # ---------- 接收 ----------

    async def _receive(self, client: ServerConnection, data: dict[str, Any]) -> None:
        platform, user, group = str(data["platform"]), data["user"], data.get("group") or {}
        event = core.MessageEvent(
            user_id=make_id(platform, "user", str(user["id"])),
            group_id=make_id(platform, "group", str(group["id"])) if group.get("id") else None,
            message=core.Message(str(data.get("text") or "").strip()),
            message_id=str(data.get("message_id") or ""),
            role=user.get("role") if user.get("role") in ("admin", "owner") else "member",
            nickname=str(user.get("name") or "")[:64],
            reply_id=str(data.get("reply_to") or ""),
            raw=client,
        )
        self._home["private", event.user_id] = client
        if event.group_id:
            self._home["group", event.group_id] = client

        async def tell(handled: bool) -> None:
            await client.send(json.dumps({"type": "ack", "id": data.get("id"), "handled": handled, "user": event.user_id, "group": event.group_id}))

        await core.handle(self, event, tell)

    async def _connection(self, client: ServerConnection) -> None:
        self._clients.append(client)
        logger.info("bridge_connected", count=len(self._clients))
        try:
            async for raw in client:
                try:
                    data = json.loads(raw)
                    if data["type"] == "result":
                        future = self._waiting.get(data["id"])
                        if future and not future.done():
                            future.set_result(data)
                    elif data["type"] == "message":
                        core.spawn(self._safely(client, data))
                except (ValueError, KeyError, TypeError) as e:
                    logger.warning("bridge_bad_message", error=repr(e))
        except ConnectionClosed:
            pass
        finally:
            self._clients.remove(client)
            self._home = {k: v for k, v in self._home.items() if v is not client}
            logger.info("bridge_disconnected", count=len(self._clients))

    async def _safely(self, client: ServerConnection, data: dict[str, Any]) -> None:
        try:
            await self._receive(client, data)
        except ConnectionClosed:
            pass
        except Exception as e:  # noqa: BLE001 - 一条消息出错不影响其他的
            logger.warning("bridge_message_failed", error=repr(e))

    @staticmethod
    def _check(client: ServerConnection, request: Any) -> Any:
        given = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if not secrets.compare_digest(given.encode(), settings.bridge_token.encode()):
            return client.respond(HTTPStatus.UNAUTHORIZED, "Token 不正确\n")
        return None

    async def run(self) -> None:
        async with serve(self._connection, settings.bridge_host, settings.bridge_port, process_request=self._check, max_size=2**20) as server:
            logger.info("bridge_listening", host=settings.bridge_host, port=settings.bridge_port)
            await server.serve_forever()

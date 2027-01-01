"""把 AstrBot 收到的消息转给 PixelBot，再把回复和推送发回去。

协议见 PixelBot 的 docs/接入其他平台.md。这里只负责转发，指令和权限都在 PixelBot 里。
"""

import asyncio
import base64
import json
import re
from collections import OrderedDict

import aiohttp
import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.star import Context, Star, StarTools

_ACK_TIMEOUT = 10  # PixelBot 多久没有回应就交还给 AstrBot
_KEEP = 300  # 保留最近几条消息，用来回复


class PixelBotPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.ws: aiohttp.ClientWebSocketResponse | None = None
        self.task: asyncio.Task | None = None
        self.sending: set[asyncio.Task] = set()
        self.waiting: dict[int, asyncio.Future] = {}
        self.events: OrderedDict[str, AstrMessageEvent] = OrderedDict()
        self.places: dict[str, str] = {}  # PixelBot 的编号 → AstrBot 的会话或用户编号
        self.count = 0

    async def initialize(self):
        self.places = await self.get_kv_data("places", {}) or {}
        self.task = asyncio.create_task(self._run())

    async def terminate(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    # ---------- 收到消息 ----------

    @filter.event_message_type(filter.EventMessageType.ALL, priority=100)
    async def on_message(self, event: AstrMessageEvent):
        """不是 PixelBot 的指令时什么都不做，照常交给 AstrBot 和其他插件。"""
        chain = event.get_messages()
        text = "".join(c.text for c in chain if isinstance(c, Comp.Plain)).strip()
        if not text or self.ws is None or self.ws.closed:
            return
        quoted = next((c.id for c in chain if isinstance(c, Comp.Reply)), "")
        group = event.get_group_id()
        message_id = str(event.message_obj.message_id or "")
        self.count += 1
        number = self.count
        future = self.waiting[number] = asyncio.get_running_loop().create_future()
        try:
            await self.ws.send_json({
                "type": "message",
                "id": number,
                "platform": event.get_platform_name(),
                "user": {"id": str(event.get_sender_id()), "name": event.get_sender_name(), "role": self._role(event)},
                "group": {"id": str(group)} if group else None,
                "text": text,
                "message_id": message_id,
                "reply_to": str(quoted or ""),
            })
            self._remember_event(f"{event.unified_msg_origin}\n{message_id}", event)
            ack = await asyncio.wait_for(future, _ACK_TIMEOUT)
        except (asyncio.TimeoutError, ConnectionError) as e:
            logger.warning(f"PixelBot 没有回应：{e!r}")
            return
        finally:
            self.waiting.pop(number, None)
        await self._remember_places(event, ack)
        if ack.get("handled"):
            event.stop_event()  # 已经由 PixelBot 处理，不再交给其他插件和大模型

    @staticmethod
    def _role(event: AstrMessageEvent) -> str:
        """群主和管理员可以在群里使用 /mute。只有 QQ 会提供群身份，其他平台以 AstrBot 的管理员为准。"""
        raw = getattr(event.message_obj, "raw_message", None)
        try:
            role = raw["sender"]["role"]
        except (TypeError, KeyError, AttributeError, IndexError):
            role = ""
        return role if role in ("owner", "admin") else "admin" if event.is_admin() else "member"

    def _remember_event(self, key: str, event: AstrMessageEvent):
        self.events[key] = event
        while len(self.events) > _KEEP:
            self.events.popitem(last=False)

    async def _remember_places(self, event: AstrMessageEvent, ack: dict):
        found = {f"user:{ack['user']}": str(event.get_sender_id())}
        found[f"group:{ack['group']}" if ack.get("group") else f"private:{ack['user']}"] = event.unified_msg_origin
        if any(self.places.get(k) != v for k, v in found.items()):
            self.places.update(found)
            await self.put_kv_data("places", self.places)

    # ---------- 发送 ----------

    async def _send(self, ws: aiohttp.ClientWebSocketResponse, data: dict):
        result = {"type": "result", "id": data["id"], "ok": True}
        try:
            to = data["to"]
            origin = self.places.get(f"{to['type']}:{to['id']}")
            if origin is None:
                raise ValueError("AstrBot 还没有收到过这个会话的消息")
            event = self.events.get(f"{origin}\n{data['reply_to']}") if data.get("reply_to") else None
            chain = MessageChain(chain=[self._component(s) for s in data["message"]])
            chain.use_t2i_ = chain.use_markdown_ = False  # 玩家名里的下划线不能当成格式
            if event is not None:
                if self.config.get("quote", True) and data["reply_to"]:
                    chain.chain.insert(0, Comp.Reply(id=data["reply_to"]))
                await event.send(chain)
            elif not await self.context.send_message(origin, chain):
                raise ValueError("这个平台没有启用")
        except Exception as e:  # noqa: BLE001 - 把原因告诉 PixelBot，由它决定重试还是改发文字
            logger.warning(f"PixelBot 的消息发送失败：{e!r}")
            result.update(ok=False, error=str(e) or repr(e))
        if not ws.closed:
            await ws.send_json(result)

    def _component(self, s: dict):
        if s["type"] == "text":
            return Comp.Plain(s["text"])
        if s["type"] == "image":
            return Comp.Image.fromBase64(s["data"])
        if s["type"] == "at":
            return Comp.At(qq=self.places.get(f"user:{s['user']}", s["user"]))
        if s["type"] == "file":
            return Comp.File(name=s["name"], file=self._save(s))
        return Comp.Plain("")

    @staticmethod
    def _save(s: dict) -> str:
        """文件要先存下来才能发送。同名的会覆盖，不会越存越多。"""
        folder = StarTools.get_data_dir("astrbot_plugin_pixelbot") / "files"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (re.sub(r"[^\w.-]", "_", s["name"]).lstrip(".") or "file")
        path.write_bytes(base64.b64decode(s["data"]))
        return str(path)

    # ---------- 连接 ----------

    async def _run(self):
        """保持连接，断开后每 10 秒重试一次。"""
        said = False
        while True:
            url, token = str(self.config.get("url") or "").strip(), str(self.config.get("token") or "").strip()
            if not url or not token:
                logger.warning("PixelBot 插件还没有填写地址或 Token")
                return
            try:
                async with aiohttp.ClientSession() as session, session.ws_connect(url, headers={"Authorization": f"Bearer {token}"}, heartbeat=30, max_msg_size=64 * 2**20) as ws:
                    self.ws, said = ws, False
                    logger.info("已连接 PixelBot")
                    async for message in ws:
                        if message.type == aiohttp.WSMsgType.TEXT:
                            self._receive(ws, json.loads(message.data))
            except aiohttp.WSServerHandshakeError as e:
                logger.error(f"PixelBot 拒绝连接（{e.status}），请检查 Token")
            except Exception as e:  # noqa: BLE001 - 任何错误都不能让重连停下来
                if not said:  # 只提醒一次，不刷屏
                    logger.warning(f"连接不到 PixelBot，会自动重试：{e!r}")
                    said = True
            finally:
                self.ws = None
            await asyncio.sleep(10)

    def _receive(self, ws: aiohttp.ClientWebSocketResponse, data: dict):
        if data["type"] == "ack":
            future = self.waiting.get(data["id"])
            if future and not future.done():
                future.set_result(data)
        elif data["type"] == "send":
            task = asyncio.create_task(self._send(ws, data))
            self.sending.add(task)
            task.add_done_callback(self.sending.discard)

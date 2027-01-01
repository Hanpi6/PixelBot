"""统一异步 HTTP 客户端。

- 复用 httpx.AsyncClient 连接池
- 每个 API 源独立限流（令牌桶 / 简单间隔）
- 超时与重试策略
- 对 429 / 5xx / 网络错误分别处理
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
import structlog

from app.core.exceptions import APINotFoundError, APIRateLimitError, APIError
from app.core.timeutil import now_local

logger = structlog.get_logger("http")

on_request: Callable[[str, float], None] | None = None  # 每次请求结束后调用（来源, 秒数，含排队和重试），机器人用来找出慢的网站


class TrafficMeter:
    """按日统计各 API 的下载流量（压缩后字节数口径，用于按量计费控制）。"""

    def __init__(self) -> None:
        self._day: str = now_local().date().isoformat()
        self._bytes: dict[str, int] = {}
        self._requests: dict[str, int] = {}
        self._lock = asyncio.Lock()

    def _roll(self) -> None:
        today = now_local().date().isoformat()
        if today != self._day:
            self._day = today
            self._bytes = {}
            self._requests = {}

    def record_bytes(self, api: str, nbytes: int) -> None:
        self._roll()
        self._bytes[api] = self._bytes.get(api, 0) + max(0, int(nbytes))
        self._requests[api] = self._requests.get(api, 0) + 1

    async def record(self, api: str, response: httpx.Response) -> None:
        try:
            nbytes = response.num_bytes_downloaded
        except Exception:  # noqa: BLE001
            try:
                nbytes = len(response.content)
            except Exception:  # noqa: BLE001
                nbytes = 0
        async with self._lock:
            self.record_bytes(api, nbytes)

    def snapshot(self) -> dict[str, Any]:
        """当日流量快照。"""
        self._roll()
        total = sum(self._bytes.values())
        return {
            "day": self._day,
            "total_bytes": total,
            "total_mb": round(total / 1024 / 1024, 2),
            "by_api": {
                k: {
                    "bytes": v,
                    "mb": round(v / 1024 / 1024, 3),
                    "requests": self._requests.get(k, 0),
                }
                for k, v in sorted(self._bytes.items(), key=lambda x: -x[1])
            },
        }

    def daily_bytes(self) -> int:
        self._roll()
        return sum(self._bytes.values())

traffic_meter = TrafficMeter()


def _retry_after_seconds(value: str | None, default: float) -> float:
    """解析 Retry-After（秒数或 HTTP 日期），最长等待 60 秒；无法解析时用默认退避。"""
    if not value:
        return default
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = parsedate_to_datetime(value).timestamp() - time.time()
        except (TypeError, ValueError):
            return default
    return min(60.0, max(0.0, seconds))


@dataclass
class RateLimiter:
    """简单令牌桶限流器（单事件循环内使用）。"""

    rate: float  # 每秒允许请求数
    burst: int = 1
    _tokens: float = field(init=False)
    _last: float = field(init=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)

    def __post_init__(self) -> None:
        self._tokens = float(self.burst)
        self._last = time.monotonic()

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            # 按时间补充令牌
            self._tokens = min(
                float(self.burst), self._tokens + (now - self._last) * self.rate
            )
            self._last = now
            if self._tokens < 1.0:
                wait = (1.0 - self._tokens) / self.rate
                await asyncio.sleep(wait)
                self._tokens = 0.0
                self._last = time.monotonic()
            else:
                self._tokens -= 1.0


@dataclass
class APIClient:
    """单个外部 API 的客户端封装。"""

    name: str
    base_url: str
    rate: float = 5.0  # 默认每秒 5 次
    burst: int = 3
    timeout: float = 15.0
    max_retries: int = 3
    headers: dict[str, str] = field(default_factory=dict)
    _limiter: RateLimiter = field(init=False)

    def __post_init__(self) -> None:
        self._limiter = RateLimiter(rate=self.rate, burst=self.burst)

    async def request(self, *args: Any, **kwargs: Any) -> httpx.Response:
        start = time.perf_counter()
        try:
            return await self._request(*args, **kwargs)
        finally:
            if on_request:
                on_request(self.name, time.perf_counter() - start)

    async def _request(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
        expect_status: set[int] | None = None,
    ) -> httpx.Response:
        """发送请求，含限流、重试、错误处理。"""
        merged_headers = {**self.headers, **(headers or {})}
        retries = 0
        while True:
            await self._limiter.acquire()
            try:
                resp = await client.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    headers=merged_headers,
                    timeout=self.timeout,
                )
            except httpx.TimeoutException as e:
                raise APIError(f"[{self.name}] 请求超时: {url}") from e
            except httpx.TransportError as e:
                # 网络错误可重试（含服务端提前断开等 ProtocolError）
                if retries < self.max_retries:
                    retries += 1
                    logger.warning(
                        "network_error_retry",
                        api=self.name,
                        attempt=retries,
                        error=str(e),
                    )
                    await asyncio.sleep(min(2**retries, 8))
                    continue
                raise APIError(f"[{self.name}] 网络错误: {url}") from e

            # 429 限流 → 重试（带退避）
            if resp.status_code == 429:
                if retries < self.max_retries:
                    retries += 1
                    retry_after = resp.headers.get("Retry-After")
                    wait = _retry_after_seconds(retry_after, float(min(2**retries, 8)))
                    logger.warning(
                        "rate_limited_retry", api=self.name, attempt=retries, wait=wait
                    )
                    await asyncio.sleep(wait)
                    continue
                raise APIRateLimitError(f"[{self.name}] 触发限流: {url}")

            # 5xx → 重试
            if resp.status_code >= 500:
                if retries < self.max_retries:
                    retries += 1
                    await asyncio.sleep(min(2**retries, 8))
                    continue
                raise APIError(f"[{self.name}] 服务器错误 {resp.status_code}: {url}")

            # 404
            if resp.status_code == 404 and (expect_status is None or 404 not in expect_status):
                raise APINotFoundError(f"[{self.name}] 资源不存在: {url}")

            await traffic_meter.record(self.name, resp)
            return resp


class HTTPClientManager:
    """统一管理全局 httpx.AsyncClient 与各 API 客户端。"""

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("HTTPClientManager 尚未启动，请先调用 start()")
        return self._client

    async def start(self) -> None:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=15.0,
                limits=httpx.Limits(
                    max_connections=20, max_keepalive_connections=10
                ),
                follow_redirects=True,
            )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def traffic_snapshot(self) -> dict[str, Any]:
        return traffic_meter.snapshot()

    def budget_exceeded(self) -> bool:
        """当日流量是否超过预算（0 表示不限制）。仅用于后台定时任务限流。"""
        from app.core.config.settings import settings

        limit_mb = settings.traffic_budget_mb_per_day
        if not limit_mb:
            return False
        return traffic_meter.daily_bytes() >= limit_mb * 1024 * 1024


# 全局单例
http_manager = HTTPClientManager()

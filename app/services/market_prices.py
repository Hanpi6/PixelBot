"""SkyHelper 公开市场价格表接入（可选数据源，非本仓库代码/数据）。

来源：https://github.com/SkyHelperBot/Prices 的 pricesV2.json（约 780KB，1.4万+ 键）
内容：物品基础价、宠物（按等级/稀有度/皮肤）、附魔书、宝石、重铸石、强化材料、精华等参考价。

说明：
- 只在运行时从公开地址拉取并缓存到本地 SQLite（zlib 压缩，默认 24h），不复制进本仓库
- 可通过 SKYHELPER_PRICES_ENABLED=false 关闭；关闭后 Networth 自动回退到 Bazaar/AH 索引/NPC
- 拉取失败自动降级使用旧缓存，不阻塞查询
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterable

import structlog

from app.core import persistent_cache as pc
from app.core.config.settings import settings
from app.core.exceptions import APIError
from app.core.http_client import APIClient, http_manager
from app.core.timeutil import utcnow
from app.services import coflnet

logger = structlog.get_logger("market_prices")

_CACHE_KEY = "market:skyhelper_prices"
_META_KEY = "market:skyhelper_prices:meta"
_mem: dict[str, float] | None = None
_mem_at: float = 0.0
_lock = asyncio.Lock()

_prices_api = APIClient(
    name="skyhelper_prices",
    base_url="https://gh-proxy.com",
    rate=0.5,
    burst=1,
    timeout=90.0,
    max_retries=1,
)


async def _fetch_from(url: str) -> dict[str, float]:
    resp = await _prices_api.request(
        http_manager.client,
        "GET",
        url,
        expect_status={200},
    )
    data = json.loads(resp.text)
    if not isinstance(data, dict):
        raise ValueError("价格表格式不是 JSON object")
    out: dict[str, float] = {}
    for k, v in data.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            out[str(k)] = float(v)
    if len(out) < 100:
        raise ValueError(f"价格表条目过少（{len(out)}），疑似响应异常")
    return out


async def get_skyhelper_prices(force: bool = False) -> dict[str, float]:
    """获取 SkyHelper 价格表（内存 → SQLite 缓存 → 网络按顺序）。失败返回旧缓存或空字典。"""
    global _mem, _mem_at
    if not settings.skyhelper_prices_enabled:
        return {}
    ttl = max(600, int(settings.skyhelper_prices_ttl))
    now_mono = time.monotonic()
    if not force and _mem is not None and now_mono - _mem_at < ttl:
        return _mem

    if not force:
        try:
            raw = await pc.get_raw(_CACHE_KEY)
        except Exception:  # noqa: BLE001
            raw = None
        if raw:
            try:
                data = json.loads(raw)
                if isinstance(data, dict) and data:
                    _mem = {str(k): float(v) for k, v in data.items()}
                    _mem_at = time.monotonic()
                    return _mem
            except (ValueError, TypeError):
                pass

    async with _lock:
        if not force and _mem is not None and time.monotonic() - _mem_at < ttl:
            return _mem
        urls = [u for u in (settings.skyhelper_prices_url, settings.skyhelper_prices_fallback_url) if u]
        data: dict[str, float] | None = None
        for url in urls:
            try:
                data = await _fetch_from(url)
                logger.info("skyhelper_prices_fetched", url=url, keys=len(data))
                break
            except Exception as e:  # noqa: BLE001
                logger.warning("skyhelper_prices_fetch_failed", url=url[:80], error=repr(e))
        if data is None:
            # 降级：忽略 TTL 使用 kv_cache 中旧数据（不删除缓存）
            try:
                raw = await pc.get_raw(f"{_CACHE_KEY}:stale")
                if raw:
                    data = json.loads(raw)
            except Exception:  # noqa: BLE001
                data = None
            parsed = {str(k): float(v) for k, v in (data or {}).items()}
            if parsed:
                # 网络失败：保留旧数据 1 小时后再尝试刷新，避免每次查询都重试
                _mem = parsed
                _mem_at = time.monotonic() - max(0, ttl - 3600)
            return parsed

        _mem = data
        _mem_at = time.monotonic()
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            await pc.set_raw(_CACHE_KEY, payload, settings.skyhelper_prices_ttl)
            await pc.set_raw(f"{_CACHE_KEY}:stale", payload, 30 * 86400)
            await pc.set_json(
                _META_KEY,
                {"updated_at": utcnow().isoformat(), "keys": len(data)},
                ttl=None,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("skyhelper_prices_cache_failed", error=repr(e))
        return _mem


# ============ 成交价 ============
# SkyHelper 的价格接近当时的最低挂单价，一件乱标价的就会影响结果。/missing 改用 SkyCofl 的成交中位数：
# 一次只能查一件，所以由定时任务慢慢更新，查询时只读缓存

_SOLD_KEY = "market:sold_prices"
_SOLD_FRESH, _SOLD_KEEP = 12 * 3600, 4 * 86400
_SOLD_PAUSE = 2.0  # 每件间隔几秒。SkyCofl 每分钟限 100 次，要留给 /ah 使用


async def get_sold_prices() -> dict[str, float | None]:
    """{物品: 近两天成交中位数，近期没有成交为 None}；没有查过的不在里面。"""
    oldest = time.time() - _SOLD_KEEP
    return {i: price for i, (price, at) in (await pc.get_json(_SOLD_KEY) or {}).items() if at > oldest}


async def refresh_sold_prices(tags: Iterable[str]) -> dict[str, int]:
    """更新超过 12 小时没有更新的；SkyCofl 连不上时保留已经查到的，下次从剩下的继续。"""
    known: dict[str, list[float | None]] = await pc.get_json(_SOLD_KEY) or {}
    due = sorted((t for t in tags if t not in known or known[t][1] < time.time() - _SOLD_FRESH), key=lambda t: known.get(t, [0, 0])[1])
    done = 0
    try:
        for tag in due:
            found = await coflnet.sold_median(tag)
            known[tag] = [found[0] if found else None, time.time()]
            done += 1
            if done % 50 == 0:
                await pc.set_json(_SOLD_KEY, known, _SOLD_KEEP)
            await asyncio.sleep(_SOLD_PAUSE)
    except APIError as e:
        logger.warning("sold_prices_stopped", done=done, left=len(due) - done, error=str(e))
    if done:
        await pc.set_json(_SOLD_KEY, known, _SOLD_KEEP)
    return {"updated": done, "left": len(due) - done}

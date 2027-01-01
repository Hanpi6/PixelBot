"""Phase 13 回归测试：SkyCofl 拍卖行查询与降级、公开接口免 Key、统一缓存、内存释放。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.core.exceptions import APIError


def _auction(price: int, *, stars: int | None = 5, reforge: str = "Heroic", hours: int = 5) -> dict:
    end = datetime.now(timezone.utc) + timedelta(hours=hours)
    return {
        "uuid": f"u{price}",
        "tag": "HYPERION",
        "itemName": "Heroic Hyperion",
        "tier": "MYTHIC",
        "startingBid": price,
        "bin": True,
        "end": end.strftime("%Y-%m-%dT%H:%M:%S"),
        "auctioneerId": "a" * 32,
        "reforge": reforge,
        "enchantments": [{"type": "ultimate_wise", "level": 5}],
        "flatNbt": {"upgrade_level": str(stars)} if stars else {},
    }


@pytest.fixture
async def cofl(temp_db, monkeypatch):
    """替换 SkyCofl 网络层；返回 (请求记录, 响应表)。"""
    from app.core.config.settings import settings
    from app.services import auction, coflnet
    from app.services.skyblock import items

    calls: list[tuple[str, dict | None]] = []
    responses: dict[str, object] = {}

    async def fake_get(path, params=None):
        calls.append((path, params))
        value = responses.get(path, [])
        if callable(value):
            value = value(params)
        if isinstance(value, Exception):
            raise value
        return value

    async def fake_items(sync_if_empty=True):
        return {"HYPERION": {"id": "HYPERION", "name": "Hyperion"}}

    monkeypatch.setattr(settings, "coflnet_enabled", True)
    monkeypatch.setattr(coflnet, "_get", fake_get)
    monkeypatch.setattr(items, "get_items_map", fake_items)
    for cache in (coflnet._bins_cache, coflnet._history_cache, coflnet._tag_cache,
                  auction._mem_pages, auction._parsed_pages, auction._index_mem):
        cache.clear_nowait()
    yield calls, responses
    for cache in (coflnet._bins_cache, coflnet._history_cache, coflnet._tag_cache,
                  auction._mem_pages, auction._parsed_pages, auction._index_mem):
        cache.clear_nowait()


BINS = "/auctions/tag/HYPERION/active/bin"


async def test_ah_uses_coflnet_and_corrects_local_index(cofl):
    from app.services import auction

    calls, responses = cofl
    responses[BINS] = [_auction(530), _auction(500), _auction(1, hours=-1)]
    results, meta = await auction.search_item("hyperion")
    assert [r["price"] for r in results] == [500, 530]  # 升序，已结束的不显示
    assert results[0]["stars"] == 5 and results[0]["modifier"] == "heroic"
    assert 4 * 3600 < results[0]["remaining_seconds"] <= 5 * 3600
    assert meta["source"] == "coflnet"
    assert (await auction.get_price_index())["HYPERION"]["lowest_bin"] == 500

    # 涨价后索引要跟着上调（旧实现只会下调，历史低价永远残留）
    from app.services import coflnet

    coflnet._bins_cache.clear_nowait()
    responses[BINS] = [_auction(900)]
    await auction.search_item("HYPERION")
    assert (await auction.get_price_index())["HYPERION"]["lowest_bin"] == 900
    assert [c[0] for c in calls] == [BINS, BINS]


async def test_ah_filters_are_sent_and_verified(cofl):
    from app.services import auction

    calls, responses = cofl
    responses[BINS] = lambda params: (
        [_auction(700, reforge="withered"), _auction(710, stars=3, reforge="withered")]
        if params["Reforge"] == "withered"
        else []
    )
    results, _ = await auction.search_item(
        "hyperion", stars=5, reforge="Withered", enchant="ultimate_wise:5", min_price=600
    )
    assert [r["price"] for r in results] == [700]
    assert calls[-1][1] == {
        "StartingBid": "600-50000000000", "Stars": "5", "Reforge": "withered", "ultimate_wise": "5-10",
    }
    assert await auction.get_price_index() == {}  # 带筛选的结果不能当作最低价写入索引


async def test_ah_falls_back_to_official_scan(cofl, monkeypatch):
    from app.services import auction

    calls, responses = cofl
    responses[BINS] = APIError("down")
    pages: list[int] = []

    async def fake_fetch(_path, params=None):
        pages.append(params["page"])
        return b"", {
            "success": True, "totalPages": 40, "lastUpdated": 1,
            "auctions": [{"item_name": "Hyperion", "bin": True, "starting_bid": 5, "end": 9e12}],
        }

    monkeypatch.setattr(auction, "fetch_public", fake_fetch)
    results, meta = await auction.search_item("hyperion", scan_pages=1)
    assert len(results) == 1 and meta["source"] == "hypixel" and pages == [0]
    assert "1/40" in meta["scope_text"]
    calls.clear()
    await auction.search_item("hyperion", max_pages=1)  # 显式指定页数时不经过 SkyCofl
    assert calls == []


async def test_coflnet_cooldown_after_failure(monkeypatch):
    from app.core.http_client import http_manager
    from app.services import coflnet

    hits: list[int] = []

    class Resp:
        def __init__(self, code: int) -> None:
            self.status_code, self.text = code, "[]"

    code = 400

    async def fake_request(*_a, **_k):
        hits.append(1)
        return Resp(code)

    monkeypatch.setattr(coflnet, "_down_until", 0.0)
    monkeypatch.setattr(coflnet, "_failures", 0)
    monkeypatch.setattr(coflnet._api, "request", fake_request)
    await http_manager.start()
    try:
        for _ in range(2):  # 物品不存在不算故障
            with pytest.raises(APIError):
                await coflnet._get("/x")
        assert len(hits) == 2
        code = 503
        for _ in range(3):
            with pytest.raises(APIError):
                await coflnet._get("/x")
        assert len(hits) == 4  # 偶尔一次失败不停用，连续两次才暂停
    finally:
        await http_manager.close()


def _ago(days: int) -> str:
    """只看最近 30 天的成交，所以示例的日期要跟着今天变。"""
    return f"{datetime.now(timezone.utc) - timedelta(days=days):%Y-%m-%dT00:00:00}"


async def test_ahtrend_uses_sold_history(cofl):
    from app.services import auction
    from app.services import output_system as out

    _, responses = cofl
    responses["/item/price/HYPERION/history/month"] = [
        {"min": 100.0, "max": 900.0, "avg": 500.0, "volume": 3, "time": _ago(3)},
        {"min": 0, "max": 0, "avg": 0, "volume": 0, "time": _ago(2)},
        {"min": 150.0, "max": 900.0, "avg": 500.0, "volume": 4, "time": _ago(1)},
    ]
    trend = await auction.price_trend("Hyperion")
    assert (trend["latest"], trend["min"], trend["samples"], trend["change_pct"]) == (150, 100, 7, 50)
    for key in ("ah.result", "ahtrend.result"):
        assert "SkyCofl" in out.validate(key, out.DEF_MAP[key]["default"])["preview"]


async def test_ahtrend_drops_giveaway_prices_but_keeps_real_crashes(cofl):
    from app.services import auction, coflnet

    _, responses = cofl

    async def trend(prices):
        await coflnet._history_cache.clear()
        responses["/item/price/HYPERION/history/month"] = [{"min": p, "volume": 2, "time": _ago(len(prices) - i)} for i, p in enumerate(prices)]
        return await auction.price_trend("HYPERION")

    t = await trend([500.0, 40.0, 500.0, 520.0, 1.0, 520.0, 1.0, 400.0, 500.0, 100.0])
    assert t["points"] == [500, 500, 520, 520, 400, 500] and (t["min"], t["latest"]) == (400, 500)
    assert "已去掉 4 天" in t["scope_text"]
    t = await trend([500.0] * 6 + [100.0] * 4)
    assert len(t["points"]) == 10 and t["latest"] == 100 and t["anomaly"] == "low"
    assert "去掉" not in t["scope_text"]


async def test_public_endpoints_do_not_need_or_send_key(monkeypatch):
    from app.core.config.settings import settings
    from app.core.http_client import http_manager
    from app.services.hypixel import public

    seen: dict = {}

    class Resp:
        status_code = 200
        text = '{"success": true, "products": {}}'
        content = b"{}"

    async def fake_request(_client, _method, url, **kwargs):
        seen.update(kwargs, url=url)
        return Resp()

    monkeypatch.setattr(settings, "hypixel_api_key", "")
    monkeypatch.setattr(public._api, "request", fake_request)
    await http_manager.start()
    try:
        await public.fetch_public("/v2/skyblock/bazaar")
    finally:
        await http_manager.close()
    assert seen["url"].endswith("/v2/skyblock/bazaar") and "headers" not in seen


async def test_get_or_fetch_downloads_once(temp_db):
    from app.core import persistent_cache as pc

    count = 0

    async def fetch():
        nonlocal count
        count += 1
        await asyncio.sleep(0.01)
        return b'{"a": 1}', {"a": 1}

    results = await asyncio.gather(*(pc.get_or_fetch("k", 60, fetch) for _ in range(5)))
    assert results == [{"a": 1}] * 5 and count == 1
    await pc.get_or_fetch("k", 60, fetch, force=True)
    assert count == 2
    assert not pc._running  # 用完即回收


async def test_expired_entries_are_released_without_access():
    from app.core.cache import AsyncTTLCache, purge_expired_caches

    cache: AsyncTTLCache[int] = AsyncTTLCache(default_ttl=60)
    await cache.set("dead", 1, ttl=0)
    await cache.set("live", 2)
    assert purge_expired_caches() >= 1
    assert await cache.size() == 1


async def test_name_history_and_uuid_cache(monkeypatch):
    from app.core.http_client import http_manager
    from app.services.minecraft import player

    hits: list[str] = []

    class Resp:
        status_code = 200

        def __init__(self, text: str) -> None:
            self.text = text

    async def mojang(_c, _m, url, **_k):
        hits.append(url)
        return Resp('{"id": "069a79f444e94726a5befca90e38aaf5"}')

    async def laby(_c, _m, url, **_k):
        assert "069a79f4-44e9-4726-a5be-fca90e38aaf5" in url
        assert url.endswith("/names")
        return Resp('[{"name": "Old", "changed_at": null}, {"name": "－", "changed_at": "2015", "hidden": true},'
                    ' {"name": "New", "changed_at": "2020-01-01T03:04:05+00:00"}]')

    monkeypatch.setattr(player._mojang_api, "request", mojang)
    monkeypatch.setattr(player._laby_api, "request", laby)
    player._name_uuid_cache.clear_nowait()
    await http_manager.start()
    try:
        uuid = await player.name_to_uuid("Notch")
        assert await player.name_to_uuid("notch") == uuid and len(hits) == 1
        history = await player.get_name_history(uuid)
        assert history == [{"name": "Old", "date": ""}, {"name": None, "date": "2015 年"}, {"name": "New", "date": "2020-01-01 11:04:05"}]
    finally:
        await http_manager.close()
        player._name_uuid_cache.clear_nowait()

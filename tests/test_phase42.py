"""第四十二阶段：物品别名，以及只写开头几个字母也能找到集市物品。"""

import pytest

from app.core.cache import AsyncTTLCache
from app.core.config.settings import settings
from app.services import alias_admin, app_settings, bazaar, item_aliases, monitoring
from app.services.bazaar import lookup
from app.services.skyblock import items as item_db
from test_phase9_permissions_settings import admin_client  # noqa: F401

NAMES = {"SLUDGE_JUICE": "Sludge Juice", "MELON_JUICE": "Melon Juice", "ENCHANTED_GLOWSTONE_DUST": "Enchanted Glowstone Dust", "HYPERION": "Hyperion"}
ITEMS = {k: {"id": k, "name": v, "tier": "RARE"} for k, v in NAMES.items()}
PRODUCTS = {k: {"quick_status": {"buyMovingWeek": n}} for n, k in enumerate(("ENCHANTED_GLOWSTONE_DUST", "MELON_JUICE", "SLUDGE_JUICE"))}


def _find(text):
    return lookup.find(text, PRODUCTS, ITEMS, lambda p: PRODUCTS[p]["quick_status"]["buyMovingWeek"])


@pytest.mark.parametrize("text", ["sl ju", "slud ju", "sludge ju", "slu jui", "sludge juice", "SLUDGE JU"])
def test_short_words_find_the_item(text):
    assert _find(text).best == "SLUDGE_JUICE"


def test_looser_rules_only_apply_when_nothing_else_fits():
    assert _find("ju") == lookup.Found(None, ["SLUDGE_JUICE", "MELON_JUICE"], True)
    assert _find("juice").others == ["SLUDGE_JUICE", "MELON_JUICE"]
    assert _find("enchant glow dus").best == "ENCHANTED_GLOWSTONE_DUST"
    assert _find("zz ju") == _find("x") == lookup.Found()


async def test_uncertain_matches_are_listed_instead_of_opened(monkeypatch):
    names = {"AOTE_STONE": "Warped Stone", "SLUDGE_JUICE": "Sludge Juice", "COD_GENERATOR_12_STONE": "Cod Minion XII Upgrade Stone", "ICE_BAIT": "Ice Bait"}
    items = {k: {"id": k, "name": v} for k, v in names.items()}
    find = lambda q: lookup.find(q, names, items, lambda _p: 1)  # noqa: E731
    assert find("sj") == lookup.Found(None, ["SLUDGE_JUICE"], True)  # 首字母
    assert find("ic") == lookup.Found(None, ["ICE_BAIT"], True)  # 只写了一个词的开头
    assert find("aote") == lookup.Found(None, ["AOTE_STONE"])  # 只有编号对得上，名称里没有
    for level in ("I", "XI"):  # 1 级和 11 级都不是 12 级
        assert find(f"Cod Minion {level}") == lookup.Found()
    assert find("cod minion 12").best == "COD_GENERATOR_12_STONE"

    async def fake_items():
        return items

    monkeypatch.setattr(bazaar, "_items", fake_items)
    products = {k: {} for k in names}
    assert await bazaar.resolve_product_id("sj", products) is None  # 价格监控不能用猜的
    assert await bazaar.resolve_product_id("sludge juice", products) == "SLUDGE_JUICE"


def test_alias_text():
    text = item_aliases.dump(item_aliases.parse("Sludge  Juice ＝ Juice， SJ、juice\n\nHyperion=hype\nHyperion=hyp"))
    assert text == "Sludge Juice=juice、sj\nHyperion=hype、hyp"
    for bad in ("Hyperion", "Hyperion=", "=hype", "A=b=c", "A=x\nB=x", f"A={'x' * 31}"):
        with pytest.raises(ValueError):
            item_aliases.parse(bad)


@pytest.fixture
def market(temp_db, monkeypatch):
    from app.bot.commands import market

    async def products():
        return {"products": PRODUCTS}

    async def items(*_a, **_k):
        return ITEMS

    async def brief(ids):
        return [{"product_id": i} for i in ids]

    async def query_product(pid):
        return {"item_name": NAMES[pid], "product_id": pid, "rarity": "", "npc_price": None}

    async def window(*_a):
        return {"points": [], "complete": True, "days": [], "source": ""}

    monkeypatch.setattr(settings, "item_aliases", "")
    monkeypatch.setitem(app_settings._BASELINE, "item_aliases", "")
    monkeypatch.setattr(bazaar, "get_bazaar_all", products)
    monkeypatch.setattr(bazaar, "brief", brief)
    monkeypatch.setattr(bazaar, "query_product", query_product)
    monkeypatch.setattr(bazaar, "product_window", window)
    monkeypatch.setattr(item_db, "get_items_map", items)
    monkeypatch.setattr(item_db, "_load_memory", items)
    monkeypatch.setattr(alias_admin, "_products", AsyncTTLCache(maxsize=1, default_ttl=60.0))  # 不用其他测试留下的
    return market


async def test_alias_command(market):
    edit = lambda text: market.edit_alias(text, "QQ:9")  # noqa: E731
    assert "暂无物品别名" in await edit("")
    assert "juice、果汁" in await edit("sludge juice = Juice、果汁")
    assert "juice、果汁、sj" in await edit("sl ju=sj")  # 加在原有的后面，物品名也可以简写
    assert "Hyperion 的别名：hype" in await edit("hyperion = hype")
    assert "Golden Dragon 的别名：gdrag" in await edit("golden dragon = gdrag")  # 宠物不在物品库里
    assert "已经是 Sludge Juice 的别名" in await edit("hyperion = juice")
    assert "另一个物品的名称" in await edit("sludge juice = Melon Juice")
    assert "Melon Juice" in await edit("juice = x") and "没有找到物品" in await edit("no such thing = x")
    assert await edit("hyperion") == await edit("hyperion =") == await edit("= x") and "用法" not in await edit("")
    assert "已删除「hype」" in await edit("hype off") and "没有「hype」" in await edit("hype off")
    assert settings.item_aliases == "Sludge Juice=juice、果汁、sj\nGolden Dragon=gdrag"


async def test_alias_opens_the_item_directly(market, monkeypatch):
    assert (await market.bazaar_ctx("juice", 168, "7 天"))[0] == "bazaar.list"
    monkeypatch.setattr(settings, "item_aliases", "Sludge Juice=juice\nHyperion=hype")
    key, ctx = await market.bazaar_ctx("JUICE", 168, "7 天")
    assert key == "bazaar.result" and ctx["name"] == "Sludge Juice"
    assert [s["product_id"] for s in ctx["similar"]] == ["MELON_JUICE"]  # 其他对得上的仍然看得到
    assert (await market.bazaar_ctx("juice", 168, "7 天", listing=True))[1]["total"] == 2
    key, ctx = await market.bazaar_ctx("hype", 168, "7 天")
    assert key == "bazaar.not_found" and ctx["other"] == "Hyperion"
    rule = await monitoring.get_rule(await monitoring.create_rule("ah", "hype", "below", 5))
    assert rule["item_id"] == "Hyperion"
    assert await bazaar.resolve_product_id("juice", PRODUCTS) == "SLUDGE_JUICE"


async def test_a_new_item_wins_over_an_older_alias(market, monkeypatch):
    monkeypatch.setattr(settings, "item_aliases", "Sludge Juice=melon juice")  # 设别名时还没有这个物品
    assert (await market.bazaar_ctx("Melon Juice", 168, "7 天"))[1]["name"] == "Melon Juice"
    assert await bazaar.resolve_product_id("melon juice", PRODUCTS) == "MELON_JUICE"


async def test_items_sold_on_the_bazaar_are_never_called_missing(market, monkeypatch):
    monkeypatch.setattr(lookup, "find", lambda *_a: lookup.Found())
    key, ctx = await market.bazaar_ctx("sludge ju", 168, "7 天")
    assert key == "bazaar.not_found" and ctx["other"] == ""


async def test_auction_search_uses_the_alias(market, monkeypatch):
    from app.bot.core import Message

    from test_phase18 import _group_event

    asked = []

    async def list_bins(query, *_a, **_k):
        asked.append(query)
        raise RuntimeError("stop")

    async def allowed(*_a):
        return True

    async def fail(*_a):
        return None

    monkeypatch.setattr(settings, "item_aliases", "Hyperion=hype")
    monkeypatch.setattr(market.permissions, "feature_allowed", allowed)
    monkeypatch.setattr(market.auction_svc, "list_bins", list_bins)
    monkeypatch.setattr(market.auction_svc, "price_trend", list_bins)
    monkeypatch.setattr(market, "fail", fail)
    await market.handle_ahs(None, _group_event("x"), Message("Hype star=5"))
    await market.handle_ahtrend(None, _group_event("x"), Message("hype 30d"))
    assert asked == ["Hyperion", "Hyperion"]


async def test_settings_page_shows_what_the_bot_saved(admin_client, monkeypatch):
    import app.database as db
    from app.database.models_auth import SystemSetting

    app_settings._ensure_baseline()
    async with db.async_session_factory() as session:  # 机器人是另一个进程，只写了数据库
        session.add(SystemSetting(key="item_aliases", value="Hyperion=hype"))
        await session.commit()
    try:
        items = (await admin_client.get("/api/admin/settings")).json()["items"]
        assert next(i for i in items if i["key"] == "item_aliases")["value"] == "Hyperion=hype"
        assert (await admin_client.put("/api/admin/settings/item_aliases", json={"value": "Hyperion"})).status_code == 400
    finally:
        await app_settings.reset_setting("item_aliases")


async def test_alias_page(market, admin_client):
    base = "/api/admin/item-aliases"
    assert (await admin_client.get(base)).json() == {"items": [], "text": ""}
    assert (await admin_client.get(f"{base}/suggest?q=sl ju")).json()["names"] == ["Sludge Juice"]
    assert (await admin_client.get(f"{base}/suggest?q=juice")).json()["names"] == ["Melon Juice", "Sludge Juice"]
    assert (await admin_client.post(base, json={"name": "sludge juice", "aliases": "Juice、sj"})).json() == {"name": "Sludge Juice", "aliases": ["juice", "sj"]}
    for name, aliases, said in (("juice", "x", "Melon Juice"), ("nothing here", "x", "没有找到"), ("Hyperion", "sj", "已经是 Sludge Juice"), ("Hyperion", "、", "请填写"), ("Hyperion", "melon juice", "另一个物品")):
        r = await admin_client.post(base, json={"name": name, "aliases": aliases})
        assert r.status_code == 400 and said in r.json()["detail"]
    assert (await admin_client.delete(f"{base}?alias=JUICE")).json()["aliases"] == ["sj"]
    assert (await admin_client.delete(f"{base}?alias=juice")).status_code == 404
    await admin_client.put("/api/admin/settings/item_aliases", json={"value": "Hyperion=hype\nHyperoin=typo"})
    assert [(i["name"], i["known"]) for i in (await admin_client.get(base)).json()["items"]] == [("Hyperion", True), ("Hyperoin", False)]

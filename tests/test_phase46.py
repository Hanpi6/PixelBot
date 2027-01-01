"""phase46：全面代码审查后的修正。每个测试对应审查报告里的一项，编号写在说明里。"""

from __future__ import annotations

import asyncio
import re
import zipfile
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select, update

import app.database as db
from app.core.config.settings import settings
from app.core.timeutil import utcnow
from app.database.models_business import NotificationLog
from app.renderer import cards, sample
from app.services import output_system as out
from app.services.notifications import Notifier

U = "8f3a1c526d0e4b7a9c412e5f7a90b6d8"


async def _logs() -> list[NotificationLog]:
    async with db.async_session_factory() as s:
        return list((await s.execute(select(NotificationLog).order_by(NotificationLog.id))).scalars())


# ---------- 指令 ----------


@pytest.fixture
async def say(temp_db):
    from app.bot import core
    from app.services import command_registry, custom_commands, permissions

    async def clear():
        for m in (command_registry, custom_commands, permissions):
            await m.invalidate_cache()

    core.load_commands()
    sent: list[str] = []

    class FakeBot(core.Bot):
        broken = False

        async def _deliver(self, target_type, target_id, message, event):
            sent.append(message.extract_plain_text())
            if self.broken:
                raise core.ActionFailed("x")
            return "1"

    bot = FakeBot()

    async def _say(text: str, group: str | None = "7", qq: str = "5") -> list[str]:
        await clear()
        sent.clear()
        await core.handle(bot, core.MessageEvent(qq, core.Message(text), group_id=group, message_id="1", nickname="n"))
        return list(sent)

    _say.bot = bot
    yield _say
    await clear()


async def _group(**fields):
    from app.database.models_auth import GroupConfig

    async with db.async_session_factory() as s:
        s.add(GroupConfig(group_id="7", **fields))
        await s.commit()


async def test_feature_switch_follows_the_admin_page(say):
    """A-02：后台给指令换了功能开关，群里关闭新的开关后不回复；清空后不受限制。"""
    from app.services import command_registry as cr

    await _group(features_enabled="market")
    assert await say("/mc") == [] and await say("/bz")
    await cr.save_command("mc", {"feature": "market"})
    assert await say("/mc")
    await cr.save_command("bazaar", {"feature": "query"})
    assert await say("/bz") == []
    await cr.save_command("bazaar", {"feature": ""})
    assert await say("/bz")
    assert await say("ping") == []  # 直接发 ping 也一样
    await cr.save_command("ping", {"feature": ""})
    assert await say("ping")


async def test_unexpected_error_gets_a_reply(say, monkeypatch):
    """A-03：指令出错时有回复；发送失败时不再发第二条。"""
    from app.bot.commands import ping as ping_mod

    async def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(ping_mod, "out", SimpleNamespace(render=boom))
    got = await say("/ping")
    assert len(got) == 1 and "请稍后再试" in got[0]
    monkeypatch.setattr(ping_mod, "out", out)
    say.bot.broken = True
    assert len(await say("/ping")) == 1


@pytest.mark.parametrize("text", ["/monitor pause ²", "/monitor pause 99999999999999999999", "/monitor add bz ENCHANTED_DIAMOND below nan", "/ahs hyperion max=abc"])
async def test_odd_numbers_are_explained(say, text):
    """A-03、E-05：看不懂的数字要说明，不能没有回应。"""
    got = await say(text, group=None)
    assert got and "出错" not in got[0]


def test_ah_price_words():
    """E-05：max=800m 是 8 亿。"""
    from app.bot.commands import market

    assert market._parse_ah_args("hyperion max=800m min=1.5b")["max"] == 8e8
    with pytest.raises(ValueError):
        market._parse_ah_args("hyperion max=abc")


async def test_only_four_saves_at_once(say, monkeypatch):
    """D-01：存档很占内存，同时只读取 4 份；不读存档的查询不受影响。"""
    from app.bot import core, query

    now = {"busy": 0, "most": 0}

    async def load(q):
        now["busy"] += 1
        now["most"] = max(now["most"], now["busy"])
        await asyncio.sleep(0.02)
        now["busy"] -= 1
        return "stats.empty", {"player": "x", "game": "g", "key": "k"}

    async def fake_parse(event, text):
        return query.Query(U, "Steve")

    async def quiet(*a, **k):
        return None

    monkeypatch.setattr(query, "parse", fake_parse)
    monkeypatch.setattr(query, "reply", quiet)
    monkeypatch.setattr(query, "saves", asyncio.Semaphore(4))
    event = core.MessageEvent("5", core.Message(""), group_id=None, message_id="1", nickname="n")
    for save, most in ((True, 4), (False, 10)):
        monkeypatch.setattr(core, "commands", {})
        cmd = query.player_command("phase46test", set(), "sb.usage", load, save=save)
        now["most"] = 0
        handler = cmd.handlers[0]
        await asyncio.gather(*(handler(event, core.Message("")) for _ in range(10)), return_exceptions=True)
        assert now["most"] == most


# ---------- 通知 ----------


def _sender(log: list, ok: bool = True):
    async def send(target, content):
        log.append((target, content))
        return ok

    return send


async def test_push_waits_while_offline(temp_db):
    """C-04：平台没有连接时保留，不计次数；超过 24 小时才放弃。"""
    n, sent, online = Notifier(), [], [False]
    assert await n.send("a", "group", "7", "早")  # C-08：网站进程没有发送器，只排队
    n.register_sender("group", _sender(sent))
    n.reachable = lambda _t: online[0]
    assert await n.send("b", "group", "7", "晚")
    for _ in range(5):
        await n.retry_failed()
    assert not sent and [(r.status, r.retry_count) for r in await _logs()] == [("pending", 0)] * 2
    async with db.async_session_factory() as s:
        await s.execute(update(NotificationLog).where(NotificationLog.event_id == "a").values(created_at=utcnow() - timedelta(hours=25)))
        await s.commit()
    await n.retry_failed()
    assert [r.status for r in await _logs()] == ["failed", "pending"]
    online[0] = True
    await n.retry_failed()
    assert [c for _, c in sent] == ["晚"]


async def test_same_push_is_sent_once(temp_db):
    """C-06：同时处理同一条时只发一次。"""
    n, sent = Notifier(), []

    async def slow(target, content):
        await asyncio.sleep(0.05)
        sent.append(content)
        return True

    n.register_sender("group", slow)
    await n.enqueue("a", "group", "7", "x")
    await asyncio.gather(n.retry_failed(), n.retry_failed(), n.send("a", "group", "7", "x"), n.send("a", "group", "7", "x", force=True))
    assert sent == ["x"]


async def test_failed_push_waits_before_retrying(temp_db):
    """F-08：失败后至少等 2 分钟才重试。"""
    n, sent = Notifier(), []
    n.register_sender("group", _sender(sent, ok=False))
    assert not await n.send("a", "group", "7", "x")
    await n.retry_failed()
    row = (await _logs())[0]
    assert len(sent) == 1 and row.retry_count == 1 and row.next_retry_at > utcnow() + timedelta(seconds=100)


async def test_cancel_also_drops_waiting_retries(temp_db):
    """C-07：关闭锻造推送时，等待重试的也取消。"""
    n = Notifier()
    n.register_sender("private", _sender([], ok=False))
    await n.send("forge:5:1", "private", "5", "x")
    await n.cancel("forge:5:")
    assert await _logs() == []


async def test_deleted_rule_number_can_push_again(temp_db, monkeypatch):
    """C-05：规则删除后编号重复使用，新规则照常提醒。"""
    from app.services import monitoring
    from app.services.notifications import notifier

    sent: list = []
    monkeypatch.setattr(notifier, "_senders", {"private": _sender(sent)})

    async def price(*a, **k):
        return 5.0, {"status": "ok"}

    now = utcnow()
    for day in (0, 1):
        rid = await monitoring.create_rule(monitor_type="bazaar", item_id="X", item_name="X", condition="below", threshold=10, owner_qq="5", targets=[("private", "5")])
        async with db.async_session_factory() as s:
            await s.execute(update(monitoring.MonitorRule).values(created_at=now - timedelta(days=5 - day)))
            await s.commit()
        await monitoring.check_rule(rid, value_provider=price, now=now)
        await monitoring.delete_rule(rid)
    assert len(sent) == 2


async def test_interrupted_work_is_closed_on_start(temp_db):
    """C-09：重启前执行到一半的操作和申请不会一直停在「处理中」。"""
    from app.database.models_ops import TaskRequest
    from app.services import bot_requests, task_control
    from app.services.bot_requests import BotRequest

    now = utcnow()
    async with db.async_session_factory() as s:
        s.add(TaskRequest(kind="run", job_id="j", status="processing", requested_by="x", created_at=now))
        s.add(BotRequest(kind="friend", flag="f", qq="5", status="approved", error=bot_requests._WORKING, created_at=now))
        s.add(BotRequest(kind="friend", flag="g", qq="6", status="approved", error="", created_at=now))
        await s.commit()
    await task_control.fail_interrupted()
    await bot_requests.reopen_interrupted()
    async with db.async_session_factory() as s:
        task = (await s.execute(select(TaskRequest))).scalar_one()
        states = [r.status for r in (await s.execute(select(BotRequest).order_by(BotRequest.id))).scalars()]
    assert task.status == "error" and "重启" in task.error and states == ["pending", "approved"]


# ---------- 订阅和市长 ----------


def _news(key: str):
    from app.services.updates.common import UpdateItem

    return UpdateItem(source="hypixel", ref_id="skyblock_news", event_key=key, category="release", title=key, summary="", raw_content="", url="", published_at=utcnow(), details={})


async def test_subscription_survives_first_failure_and_restart(temp_db, monkeypatch):
    """C-02：添加时读取失败，之后不会把旧消息全部推送；C-03：推送先排队再记录，中途重启不会漏。"""
    from app.services import subscriptions as subs
    from app.services.notifications import notifier

    sent, state = [], {"items": None}

    async def fetch(sub, force, limit=10):
        if state["items"] is None:
            raise RuntimeError("offline")
        return list(state["items"])

    monkeypatch.setattr(subs, "_fetch_events", fetch)
    monkeypatch.setattr(notifier, "_senders", {"private": _sender(sent)})
    sub = await subs.add_subscription("hypixel", owner_qq="5", targets=[("private", "5")])
    state["items"] = [_news("old1"), _news("old2")]
    await subs.check_subscription(sub["id"])
    assert not sent

    state["items"].insert(0, _news("new"))

    class Crash(BaseException):
        pass

    real = subs.notifier.enqueue

    async def enqueue(*a, **k):
        await real(*a, **k)
        raise Crash

    monkeypatch.setattr(subs.notifier, "enqueue", enqueue)
    with pytest.raises(Crash):  # 排好第一条就中断
        await subs.check_subscription(sub["id"])
    monkeypatch.setattr(subs.notifier, "enqueue", real)
    await subs.check_subscription(sub["id"])
    assert len(sent) == 1 and "new" in sent[0][1]


async def test_hypixel_recovery_is_not_lost(temp_db, monkeypatch):
    """C-10：重启或有人手动查看，都不会漏掉「已恢复」。"""
    from app.services.updates import hypixel

    page = {"status": {"indicator": "major", "description": "Outage"}, "incidents": [], "scheduled_maintenances": [], "components": []}

    async def request(*a, **k):
        return httpx.Response(200, json=page)

    monkeypatch.setattr(hypixel._status_api, "request", request)
    monkeypatch.setattr(hypixel, "http_manager", SimpleNamespace(client=None))
    await hypixel.fetch_status()
    page["status"] = {"indicator": "none", "description": "All Systems Operational"}
    hypixel.invalidate_cache()
    await hypixel.fetch_status(force=True)
    hypixel.invalidate_cache()
    assert any("恢复" in i.summary for i in await hypixel.fetch_status())


async def test_mayor_state_error_is_not_a_first_run(temp_db, monkeypatch):
    """C-11：数据库读不到时抛出错误，不能当成第一次运行。"""
    from app.services import mayor

    class Broken:
        def __call__(self):
            raise OSError("locked")

    monkeypatch.setattr(db, "async_session_factory", Broken())
    with pytest.raises(OSError):
        await mayor._get_state()


# ---------- 例行清理 ----------


async def test_player_history_follows_the_setting(temp_db, monkeypatch):
    """D-04：三张玩家历史表默认保留 90 天，天数可以在后台改，0 是永久保留。"""
    from app.database.models_business import CoopNetworthHistory, NetworthHistory, PlayerSnapshot
    from app.services import app_settings, housekeeping

    monkeypatch.setattr(settings, "player_history_keep_days", 90)  # 测试结束后还原
    models, now = (PlayerSnapshot, NetworthHistory, CoopNetworthHistory), utcnow()
    async with db.async_session_factory() as s:
        for days in (1, 60, 100):
            at = now - timedelta(days=days)
            s.add(PlayerSnapshot(uuid=U, profile_id="p", data_json="{}", created_at=at))
            s.add(NetworthHistory(uuid=U, profile_id="p", total=1, created_at=at))
            s.add(CoopNetworthHistory(profile_id="p", coop_total=1, created_at=at))
        await s.commit()

    async def left() -> list[int]:
        async with db.async_session_factory() as s:
            return [len((await s.execute(select(m.id))).all()) for m in models]

    assert app_settings.SETTING_DEFS["player_history_keep_days"]["min"] == 0
    assert type(settings).model_fields["player_history_keep_days"].default == 90
    await app_settings.set_setting("player_history_keep_days", 0)
    await housekeeping.run()
    assert await left() == [3, 3, 3]
    for days, expected in ((90, 2), (30, 1)):
        await app_settings.set_setting("player_history_keep_days", days)
        await housekeeping.run()
        assert await left() == [expected] * 3


# ---------- 市场 ----------


def test_empty_side_has_no_price():
    """E-04：没有挂单时官方给 0，不是真的价格。"""
    from app.services import bazaar

    a = bazaar.analyze_product({"product_id": "X", "sell_summary": [], "buy_summary": [], "quick_status": {"buyPrice": 0, "sellPrice": 0}})
    assert a["buy_price"] is None and a["sell_price"] is None and a["spread"] is None


async def test_partial_scan_keeps_a_lower_price(temp_db):
    """E-11：只扫描前几页时不能把最低价改高；看过这件物品的全部拍卖时可以。"""
    from app.services import auction as ah

    def found(price):
        return {"HYPERION": {"lowest_bin": price, "item_name": "Hyperion", "sample_count": 1}}

    async def price():
        return (await ah.get_price_index())["HYPERION"]["lowest_bin"]

    await ah._apply_scan_index(found(100.0), utcnow(), full_scan=True)
    await ah._apply_scan_index(found(900.0), utcnow(), full_scan=False)
    assert await price() == 100
    await ah._apply_scan_index(found(80.0), utcnow(), full_scan=False)
    assert await price() == 80
    await ah._apply_scan_index(found(900.0), utcnow(), full_scan=False, whole_item=True)
    assert await price() == 900


def test_item_count_is_read():
    """E-14：一组物品的数量要读出来。"""
    from app.services.skyblock.nbt import decode_item_bytes
    from tests.conftest import build_item_bytes

    assert decode_item_bytes(build_item_bytes({"item_id": "ENCHANTED_DIAMOND", "count": 64}))["count"] == 64


# ---------- 玩家资料 ----------


def _save(**extra) -> dict:
    from tests.conftest import build_container_b64

    return {
        "currencies": {"coin_purse": 1000.0}, "leveling": {"experience": 5000},
        "inventory": {"inv_contents": {"data": build_container_b64([{"item_id": "HYPERION"}])}},
        "pets_data": {"pets": [{"type": "ENDER_DRAGON", "tier": "EPIC", "exp": 18_000_000, "heldItem": "PET_ITEM_TIER_BOOST"}]}, **extra,
    }  # fmt: skip


def _profile(member: dict, **extra) -> dict:
    return {"profile_id": "p", "cute_name": "Mango", "selected": True, "members": {U: member}, **extra}


def _card(key: str, **changes):
    ctx = {**sample.context(key, out.sample_context(key)), **changes}
    return str(cards.build(key, ctx)), out.render_default(key, **{**out.sample_context(key), **changes})


def test_closed_api_is_said_in_networth():
    """E-01：没有开放物品栏 API 时说明结果不完整；银行读不到时写未知，不是 0。"""
    from app.services.networth import PriceProvider, compute_coop, compute_personal
    from app.services.skyblock import format as fmt

    full, shut = _save(), {**_save(), "inventory": None}
    assert not compute_personal(_profile(full), U, PriceProvider())["closed"]
    ctx = fmt.networth_ctx(compute_personal(_profile(shut), U, PriceProvider()), "Steve")
    assert ctx["closed"] and ctx["bank_balance"] is None
    coop = fmt.coop_ctx(compute_coop(_profile(shut), PriceProvider()), "Steve")
    assert coop["bank"] is None and coop["members"][0]["closed"] and coop["coop_total"] >= 1000
    for key in ("networth.result", "sb.result"):
        for text in _card(key, closed=True):
            assert "未开放物品栏 API" in text
        assert not any("未开放物品栏" in t for t in _card(key))
    for text in _card("coop.result", bank=None, members=[{**m, "closed": True} for m in out.sample_context("coop.result")["members"]]):
        assert "未知" in text and "未开放物品栏 API" in text


def test_skill_cap_has_to_be_unlocked():
    """E-02：农业和驯服 50 级以上要自己解锁，/skill 和 /exp 一致。"""
    from app.services.skyblock import sbxp
    from app.services.skyblock.player import parse_member_summary

    def levels(**extra):
        m = _save(player_data={"experience": {"SKILL_FARMING": 2e8, "SKILL_TAMING": 2e8, "SKILL_MINING": 2e8}}, **extra)
        skills = parse_member_summary(_profile(m), U)["skills"]
        return [skills[f"SKILL_{k}"]["level"] for k in ("FARMING", "TAMING", "MINING")], skills["SKILL_FARMING"]["maxed"], sbxp.earned(m)["skills"]

    low, maxed, xp = levels()
    assert low == [50, 50, 60] and not maxed
    some, _, more = levels(jacobs_contest={"perks": {"farming_level_cap": 3}})
    assert some == [53, 50, 60] and more == xp + 90
    full, maxed, _ = levels(jacobs_contest={"perks": {"farming_level_cap": 10}}, pets_data={"pet_care": {"pet_types_sacrificed": list("abcdefghij")}})
    assert full == [60, 60, 60] and maxed


async def test_missing_museum_is_not_empty(temp_db, monkeypatch):
    """E-03：博物馆资料里没有这个人时是读不到，不是什么都没捐。"""
    from app.services.skyblock import player as sp

    async def data(_pid):
        return {"members": {U: {"items": {}}}}

    monkeypatch.setattr(sp, "_fetch_museum_data", data)
    assert await sp.get_donated_ids("p", U) == [] and await sp.get_donated_ids("p", "b" * 32) is None


def test_unreadable_progress_is_unknown():
    """E-08：收集和击杀读不到时写未知；地牢加成读不到物品栏时说明。"""
    from app.services.skyblock import dungeons
    from app.services.skyblock import format as fmt
    from app.services.skyblock.player import parse_member_summary

    s = parse_member_summary(_profile(_save()), U)
    ctx = fmt.collection_ctx({"selected": s, "member": {}, "fetched_at": None}, "Steve")
    assert ctx["minion_crafted"] is None and ctx["bestiary_kills"] is None
    blank = {k: ctx[k] for k in ("minion_crafted", "minion_types", "bestiary_kills", "collections")}
    for text in _card("collection.result", **blank):
        assert "未知" in text and "可能未在游戏内开放 API" in text
    assert dungeons.read_boosts({})["closed"] and not dungeons.read_boosts(_save())["closed"]
    for text in _card("etc.result", closed=True):
        assert "未开放物品栏 API" in text
    rtca = {**out.sample_context("dungeon.result")["rtca"], "closed": True}
    for text in _card("dungeon.result", rtca=rtca):
        assert "未开放物品栏 API" in text


def test_tier_boost_counts_for_the_pet_page():
    """E-09：手持 Tier Boost 的宠物高一级稀有度；缺少和可升级的宠物仍按原来的算。"""
    from app.services.skyblock import format as fmt
    from app.services.skyblock.player import parse_member_summary

    s = parse_member_summary(_profile(_save()), U)
    pet = s["pets"][0]
    assert (pet["tier"], pet["base_tier"]) == ("legendary", "epic")
    assert "Ender Dragon" in [u["name"] for u in fmt._pet_gaps(s["pets"])[1]]


def test_guild_networth_leaves_out_unknown_level():
    """D-02：读不到等级时不写「0 级」。"""
    members = [{**m, "sb_level": None, "closed": False} for m in out.sample_context("guildnw.result")["members"]]
    assert "0 级" not in _card("guildnw.result", members=members)[0]


def test_word_replacement_leaves_players_alone(monkeypatch):
    """E-12：名称替换不改玩家 ID，同一句里的其他文字照常替换。"""
    monkeypatch.setattr(settings, "card_words", "Healer=治疗\n绑定=连接")
    text = out.render_default("bind.show", **{**out.sample_context("bind.show"), "name": "Healer", "others": ["Healer"]})
    assert "Healer" in text and "治疗" not in text and "连接" in text and "\ue0f0" not in text
    members = [{**m, "name": "Healer", "title_text": ""} for m in out.sample_context("guild.list")["members"]]
    for body in _card("guild.list", members=members):
        assert "Healer" in body and "治疗" not in body and "\ue0f0" not in body


def test_huge_pack_image_is_never_read(tmp_path, monkeypatch):
    """D-03：太大的图片在建立目录时就排除，不用解压。"""
    from app.renderer import pack

    with zipfile.ZipFile(tmp_path / "a.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("assets/minecraft/textures/item/hyperion.png", b"\0" * (pack._MAX_IMAGE + 1))
        z.writestr("assets/minecraft/textures/item/terminator.png", b"\0" * 10)
    found = pack.scan(tmp_path / "a.zip")
    assert "TERMINATOR" in found and "HYPERION" not in found


# ---------- 后台 ----------


def _client(role: str | None, *, csrf: bool = True):
    from fastapi import FastAPI

    from app.api.dependencies import get_current_user
    from app.api.routes import admin, admin_security

    app = FastAPI()
    app.include_router(admin.router)
    app.include_router(admin_security.router)
    if role:
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, username="x", role=role, is_active=True)
    extra = {"headers": {"X-CSRF-Token": "t"}, "cookies": {"qqbot_csrf": "t"}} if csrf else {}
    return app, httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", **extra)


def _routes():
    """后台全部接口：(方法, 路径, 需要的身份)。身份从声明的依赖里读出来。"""
    from app.api.dependencies import require_admin, require_readonly, require_super_admin
    from app.api.routes import admin, admin_security

    roles = {require_readonly: "readonly", require_admin: "admin", require_super_admin: "super_admin"}
    for router in (admin.router, admin_security.router):
        for r in router.routes:
            found = {roles[d.call] for d in r.dependant.dependencies if d.call in roles}
            path = re.sub(r"\{\w+(:\w+)?\}", "1", r.path)
            for method in r.methods - {"HEAD"}:
                yield method, path, max(found, key=["readonly", "admin", "super_admin"].index, default=None)


async def test_every_admin_route_checks_role_and_csrf(temp_db):
    """F-09：每个接口都要求登录；身份低一级会被拒绝；会改数据的没有 CSRF 也会被拒绝。"""
    routes = list(_routes())
    assert len(routes) > 100
    _, guest = _client(None)
    wrong = []
    async with guest:
        for method, path, _role in routes:
            if (await guest.request(method, path)).status_code != 401:
                wrong.append(("guest", method, path))
    for role, lower in (("admin", "readonly"), ("super_admin", "admin")):
        _, low = _client(lower)
        async with low:
            for method, path, need in routes:
                if need == role and (await low.request(method, path)).status_code != 403:
                    wrong.append((lower, method, path))
    _, bare = _client("super_admin", csrf=False)
    async with bare:
        for method, path, _role in routes:
            if method != "GET" and (await bare.request(method, path)).status_code != 403:
                wrong.append(("csrf", method, path))
    assert not wrong
    only_reads = {p for m, p, role in routes if m != "GET" and role == "readonly"}
    assert only_reads <= READONLY_POSTS  # 新增的写入接口要用 require_admin 以上


READONLY_POSTS = {
    "/api/admin/commands/route-preview", "/api/admin/custom-commands/preview", "/api/admin/sensitive/test",
}  # fmt: skip


async def test_marked_users_are_always_listed(temp_db):
    """F-02：很久没活动的封禁用户和黑名单群也要列出。"""
    from app.database.models_auth import GroupConfig, QQUser

    now = utcnow()
    async with db.async_session_factory() as s:
        s.add(QQUser(qq_id="99999", is_banned=True, last_active_at=now - timedelta(days=99)))
        s.add(GroupConfig(group_id="99999", is_blacklisted=True, last_active_at=now - timedelta(days=99)))
        for i in range(4):
            s.add(QQUser(qq_id=f"1000{i}", last_active_at=now))
            s.add(GroupConfig(group_id=f"1000{i}", last_active_at=now))
        await s.commit()
    _, c = _client("readonly")
    async with c:
        for path, key in (("qq-users", "qq_id"), ("groups", "group_id")):
            d = (await c.get(f"/api/admin/{path}?limit=2")).json()
            assert "99999" in [i[key] for i in d["items"]] and d["hidden"] == 2


async def test_emptied_interval_goes_back_to_default(temp_db):
    """F-03：清空间隔和冷却是恢复默认；没有送出的栏位不变。"""
    from app.services import monitoring, subscriptions

    rid = await monitoring.create_rule(monitor_type="ah", item_id="X", item_name="X", condition="below", threshold=10, owner_qq="5", check_interval=7200, cooldown=7200)
    sub = await subscriptions.add_subscription("skyblock_version", baseline=False, config={"interval": 7200})
    _, c = _client("admin")
    async with c:
        await c.patch(f"/api/admin/monitor/rules/{rid}", json={"note": "n"})
        assert (await monitoring.get_rule(rid))["cooldown"] == 7200
        await c.patch(f"/api/admin/monitor/rules/{rid}", json={"check_interval": None, "cooldown": None})
        assert (await c.patch(f"/api/admin/subscriptions/{sub['id']}", json={"paused": False})).json()["interval"] == 7200
        after = (await c.patch(f"/api/admin/subscriptions/{sub['id']}", json={"interval": None})).json()
    rule = await monitoring.get_rule(rid)
    assert (rule["check_interval"], rule["cooldown"]) == (1800, 3600)
    assert after["interval"] == subscriptions.SOURCE_CONFIG["skyblock_version"]["interval"]


async def test_template_loops_are_limited(temp_db):
    """F-07：模板里的大循环直接报错，不会卡住网站；正常大小的可以用。"""
    for bad in ("{% for a in range(100000) %}{% endfor %}", "{% for a in range(200) %}{% for b in range(200) %}{% for c in range(200) %}{% endfor %}{% endfor %}{% endfor %}"):
        with pytest.raises(ValueError, match="range"):
            await out.preview_template("ping.ok", bad)
    assert (await out.preview_template("ping.ok", "{% for a in range(3) %}{{ a }}{% endfor %}"))["preview"] == "012"


async def test_export_gives_the_newest_rows(temp_db, monkeypatch):
    """B-02：超过上限时导出最近的。"""
    import json

    from app.database.models_ops import TaskRequest
    from app.services import db_admin

    async with db.async_session_factory() as s:
        s.add_all(TaskRequest(kind="run", job_id=str(i), status="done", requested_by="x", created_at=utcnow()) for i in range(6))
        await s.commit()
        path = (await s.connection()).engine.url.database
    monkeypatch.setattr(db_admin, "db_path", lambda: __import__("pathlib").Path(path))
    rows = json.loads((await db_admin.export_table("task_requests", limit=2))[0])["rows"]
    assert [r["job_id"] for r in rows] == ["5", "4"]


async def test_card_preview_can_be_cached():
    """F-04：接口自己设置了缓存时，中间层不改掉。"""
    from fastapi import FastAPI, Response

    from app.api import middleware

    app = FastAPI()

    @app.get("/api/a")
    def a():
        return Response("x", headers={"Cache-Control": "private, max-age=300"})

    @app.get("/api/b")
    def b():
        return Response("x")

    cls = next(v for v in vars(middleware).values() if isinstance(v, type) and v.__module__ == middleware.__name__ and hasattr(v, "_gate"))
    app.add_middleware(cls)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.get("/api/a")).headers["cache-control"] == "private, max-age=300"
        assert (await c.get("/api/b")).headers["cache-control"] == "no-store"

"""phase38：锻造完成推送、公会名单、发送前的敏感内容审查。"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update

import app.database as db
from app.core import safety
from app.core.config.settings import settings
from app.core.exceptions import APIError
from app.core.timeutil import now_ms, utcnow
from app.database.models_business import NotificationLog
from app.renderer import cards, sample
from app.services import output_system as out
from app.services import subscriptions as subs
from app.services.notifications import notifier
from app.services.output_system import samples
from app.services.skyblock import extras, forge

U = "a" * 32
MIN = 60_000


def job(slot: int, end: int | None, start: int = 0) -> dict:
    return {"slot": str(slot), "name": f"Item {slot}", "icon": "X", "start": start or slot, "end": end}


@pytest.fixture
def world(temp_db, monkeypatch):
    """假的锻造状态：w.jobs 是现在查到的，w.now 是现在的时间，w.asked 是查询了几次。"""
    w = SimpleNamespace(jobs=[], now=now_ms(), asked=0, error=None)

    async def jobs(uuid, profile=None, *, refresh=True):
        w.asked += 1
        if w.error:
            raise w.error
        return w.jobs

    async def identify(name, fallback=""):
        return U, "Steve"

    monkeypatch.setattr(settings, "forge_watch_enabled", True)
    monkeypatch.setattr(settings, "forge_merge_minutes", 10)
    monkeypatch.setattr(forge, "_jobs", jobs)
    monkeypatch.setattr(forge, "now_ms", lambda: w.now)
    monkeypatch.setattr(subs.mc_player, "identify", identify)
    return w


async def rows() -> list[NotificationLog]:
    async with db.async_session_factory() as session:
        return list((await session.execute(select(NotificationLog).order_by(NotificationLog.next_retry_at, NotificationLog.target_type))).scalars())


# ---------- 锻造 ----------


def test_close_finishes_share_one_push(monkeypatch):
    monkeypatch.setattr(settings, "forge_merge_minutes", 10)
    plan = forge.batches([job(3, 30 * MIN), job(1, 0 * MIN), job(2, 9 * MIN), job(4, 11 * MIN)])
    assert [(b["at"], [j["slot"] for j in b["items"]]) for b in plan] == [(9 * MIN, ["1", "2"]), (11 * MIN, ["4"]), (30 * MIN, ["3"])]


def test_forge_jobs_apply_quick_forge():
    [titanium, *_] = extras.forge_jobs(samples.MEMBER)
    assert titanium["end"] - titanium["start"] < extras._data("forge")["times"]["REFINED_TITANIUM"] * 1000


async def test_forgenotify_pushes_to_the_group_and_in_private(world):
    world.jobs = [job(1, world.now + 60 * MIN), job(2, world.now + 65 * MIN), job(3, world.now + 300 * MIN), job(4, world.now - 1), job(5, None)]
    ctx = await forge.arm("5", "777", U, "Steve")
    assert len(ctx["pushes"]) == 2 and ctx["count"] == 3 and ctx["group"] and ctx["private"]
    assert [j["slot"] for j in ctx["done"]] == ["4"] and [j["slot"] for j in ctx["unknown"]] == ["5"]
    first = (await rows())[:2]
    assert [(r.target_type, r.target_id) for r in first] == [("group", "777"), ("private", "5")]
    assert first[0].content.endswith("\n[CQ:at,qq=5]") and "[CQ:" not in first[1].content
    assert "Item 1" in first[1].content and "Item 2" in first[1].content
    text = out.render_default("forgenotify.result", **ctx)
    assert "2 条锻造推送" in text and "本群和私聊" in text


async def test_forgenotify_again_replaces_only_what_is_not_due(world):
    world.jobs = [job(1, world.now + 60 * MIN), job(2, world.now + 300 * MIN)]
    await forge.arm("5", None, U, "Steve")
    await forge.arm("55", None, U, "Steve")  # 开头相同的另一个 QQ 不受影响
    async with db.async_session_factory() as session:  # 第一条已经到时间
        first = (await rows())[0].id
        await session.execute(update(NotificationLog).where(NotificationLog.id == first).values(next_retry_at=utcnow() - timedelta(seconds=5)))
        await session.commit()
    world.now += 1000
    world.jobs = [job(3, world.now + 90 * MIN)]
    await forge.arm("5", "777", U, "Steve")
    left = await rows()
    assert first in [r.id for r in left] and len([r for r in left if r.target_id == "55"]) == 2
    assert [r.target_type for r in left if "Item 3" in r.content] == ["group", "private"]
    assert not [r for r in left if r.target_id == "5" and "Item 2" in r.content]


async def test_failed_query_keeps_the_old_pushes(world):
    world.jobs = [job(1, world.now + 60 * MIN)]
    await forge.arm("5", None, U, "Steve")
    world.error = APIError("x")
    with pytest.raises(APIError):
        await forge.arm("5", None, U, "Steve")
    assert len(await rows()) == 1


async def test_scheduled_push_waits_until_its_time(world, monkeypatch):
    sent = []

    async def deliver(kind, target, content):
        sent.append(content)
        return True, ""

    monkeypatch.setattr(notifier, "_deliver", deliver)
    world.jobs = [job(1, world.now + 60 * MIN)]
    await forge.arm("5", None, U, "Steve")
    await notifier.retry_failed()
    assert not sent
    async with db.async_session_factory() as session:
        await session.execute(update(NotificationLog).values(next_retry_at=utcnow()))
        await session.commit()
    await notifier.retry_failed()
    await notifier.retry_failed()
    assert len(sent) == 1


async def test_monitor_polls_rarely_and_reports_on_time(world):
    world.jobs = [job(1, world.now - 5 * MIN), job(2, world.now + 30 * MIN), job(3, world.now + 34 * MIN)]
    assert await forge.fetch(U, "Steve") == []  # 开始监控之前完成的不推送
    assert not await forge.needs_check(U)
    world.now += 34 * MIN
    assert await forge.needs_check(U)
    [item] = await forge.fetch(U, "Steve")
    assert [j["slot"] for j in item.details["items"]] == ["2", "3"] and world.asked == 1  # 到时间不用再查一次
    assert not await forge.needs_check(U)

    # 两次查询之间开始又完成的，下次查询时补上；已经推送过、还留在格子里的不重复
    world.now += 26 * MIN
    world.jobs = [*world.jobs[1:], job(4, world.now - 3 * MIN)]
    [item] = await forge.fetch(U, "Steve")
    assert [j["slot"] for j in item.details["items"]] == ["4"] and world.asked == 2
    world.now += settings.forge_watch_interval * 1000
    assert await forge.fetch(U, "Steve") == []


async def test_monitor_keeps_a_batch_across_polls(world, monkeypatch):
    monkeypatch.setattr(settings, "forge_watch_interval", 600)
    world.jobs = [job(1, world.now + 9 * MIN), job(2, world.now + 15 * MIN)]
    await forge.fetch(U, "Steve")
    world.now += 11 * MIN  # 第 1 格已经完成，还在等第 2 格
    assert await forge.fetch(U, "Steve") == []
    world.now += 4 * MIN
    [item] = await forge.fetch(U, "Steve")
    assert [j["slot"] for j in item.details["items"]] == ["1", "2"]


async def test_monitor_failure_does_not_lose_a_push(world):
    world.jobs = [job(1, world.now + 60 * MIN)]
    await forge.fetch(U, "Steve")
    world.error, world.now = APIError("x"), world.now + 60 * MIN
    assert len(await forge.fetch(U, "Steve")) == 1
    world.now += 10 * MIN
    with pytest.raises(APIError):
        await forge.fetch(U, "Steve")
    assert not await forge.needs_check(U)  # 隔一会再试，不会每分钟查


async def test_forgemonitor_needs_a_binding_and_pushes_in_private(world, monkeypatch):
    from app.bot.commands import skyblock_extra as cmd
    from app.services import player_bindings

    monkeypatch.setattr(cmd.mc_player, "identify", subs.mc_player.identify)
    event = SimpleNamespace(get_user_id=lambda: "10001", group_id=None)

    async def do(text):
        got = await cmd._forge_monitor(event, text.split())
        assert len((await out.render("forgemonitor.result", **{**cmd._MONITOR_CTX, **got})).strip()) > 5, got  # 每一种结果都有文字
        return got

    assert (await do("steve"))["state"] == (await do("test steve"))["state"] == "unbound"
    assert not [s for s in await subs.list_subscriptions() if s["source"] == "forge"] and not await rows()

    await player_bindings.add("555", "steve")
    added = await do("steve")
    assert added["state"] == "added" and "555" in out.render_default("forgemonitor.result", **added)
    [sub] = [s for s in await subs.list_subscriptions() if s["source"] == "forge"]
    assert [(t["target_type"], t["target_id"]) for t in sub["targets"]] == [("private", "555")]
    assert (await do("steve"))["state"] == "exists" and len((await do(""))["players"]) == 1

    assert (await do("test steve"))["sent"]
    [test] = await rows()
    assert (test.target_type, test.target_id) == ("private", "555") and "推送测试" in test.content and "Steve 的锻造已完成" in test.content

    await subs.add_target(sub["id"], "group", "777")  # 后台加的群推送不受影响
    assert (await do("del steve"))["state"] == "removed" and (await do("del steve"))["state"] == "not_found"
    [sub] = [s for s in await subs.list_subscriptions() if s["source"] == "forge"]
    assert [t["target_id"] for t in sub["targets"]] == ["777"]


async def test_forgenotify_test_goes_where_real_pushes_go(world):
    assert await forge.push_test("5", "777", "Steve")
    sent = {r.target_type: r.content for r in await rows()}
    assert set(sent) == {"private", "group"} and "[CQ:at,qq=5]" in sent["group"] and "CQ" not in sent["private"]


def test_forge_results_explain_the_push():
    assert "/forgenotify" in extras.forge_ctx(samples.MEMBER)["foot"]
    assert "不会持续监控" in out.render_default("forgenotify.result", **out.sample_context("forgenotify.result"))
    from app.services.command_registry import DEFAULT_COMMANDS

    assert next(c for c in DEFAULT_COMMANDS if c["key"] == "forgemonitor")["permission"] == "super"


async def test_only_the_admin_page_can_add_a_forge_monitor(world, monkeypatch):
    with pytest.raises(ValueError, match="只能由管理员"):
        await subs.add_subscription("forge", "steve", owner_qq="1")
    sent = []

    async def send(event_id, kind, target, content, **_):
        sent.append((kind, target, content))
        return True

    monkeypatch.setattr(notifier, "send", send)
    world.jobs = [job(1, world.now + 30 * MIN)]
    sub = await subs.add_subscription("forge", "steve", targets=[("group", "777")], admin=True)
    await subs.run_due_subscriptions(players=True)
    assert not sent and world.asked == 1
    world.now += 30 * MIN
    await subs.run_due_subscriptions(players=True)
    await subs.run_due_subscriptions(players=True)
    assert [s[:2] for s in sent] == [("group", "777")] and "Steve 的锻造已完成" in sent[0][2]
    assert next(m for m in subs.sources_meta() if m["source"] == "forge")["admin_only"]
    assert (await subs.test_push(sub["id"]))["queued"] == 1


# ---------- 公会 ----------


def test_guild_tag_uses_the_guild_colour():
    ctx = {**samples.GUILD, "tag_color": "dark_aqua"}
    for key in ("guild.result", "guild.list"):
        card = cards.build(key, ctx)
        assert card.title == "Peach Garden" and card.tag[0] == "[PEACH]"
        assert card.tag[1] == cards.e.legible(cards.mc_color("dark_aqua"))
    assert cards.build("guild.list", {**ctx, "tag": ""}).tag is None


def test_guild_list_holds_every_member_in_text_and_card():
    people = [{**samples.GUILD["members"][i % 6], "no": i + 1, "name": "W" * 16, "rank": "Officer" if i < 9 else "Member"} for i in range(125)]
    ctx = {**samples.GUILD, "members": people, "count": 125}
    text = out.render_default("guild.list", **ctx)
    assert text.count("W" * 16) == 125 and len(text) < 3900 + 1500 and text.count("【") == 2
    card, art = sample.prepare(cards.build("guild.list", ctx), {})
    assert [len(s.blocks[0].items) for s in card.sections] == [9, 116]
    assert cards.draw(card, art)[:4] == b"\x89PNG"


# ---------- 敏感内容 ----------
# 这里只用编出来的词，不要写真正的敏感词


@pytest.fixture
def listed(monkeypatch):
    monkeypatch.setattr(settings, "sensitive_words", safety.pack("badword\n坏词语\n坏词\nbad phrase\n=bad\n=tas\n4321"))


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("BadWord123", "B********3"), ("xXB4dw0rdXx", "x*********x"), ("b_a_d_w_o_r_d", "b***********d"), ("Tank4321", "T******1"), ("坏词语", "坏*语"), ("坏 词 语", "坏***语"), ("坏词", "坏*"),
        ("[MVP+] BadWord123 在线", "[MVP+] B********3 在线"), ("Bad Phrase", "B********e"), ("ＢＡＤＷＯＲＤ", "Ｂ*****Ｄ"), ("bad", "b*d"),
        ("badge class", "badge class"), ("4321", "4321"), ("14,321 coins", "14,321 coins"), ("745", "745"), ("8f3a1c52-6d0e-4b7a-9c41-2e5f7a904321", "8f3a1c52-6d0e-4b7a-9c41-2e5f7a904321"),
    ],
)  # fmt: skip
def test_masking_keeps_only_the_ends(listed, text, shown):
    assert safety.clean(text) == shown


def test_nothing_is_masked_until_an_admin_fills_the_list():
    from app.core.config.settings import Settings

    assert Settings.model_fields["sensitive_words"].default == ""
    assert safety.clean("BadWord123 坏词语") == "BadWord123 坏词语"


def test_cards_hide_names_everywhere(listed):
    ctx = {**samples.GUILD, "name": "BadPhrase", "members": [{**samples.GUILD["members"][0], "name": "BadWord123"}]}
    card = cards.build("guild.list", ctx)
    assert card.title == "B*******e" and card.sections[0].blocks[0].items[0]["name"][-1][0] == "B********3"
    assert cards.build("sb.result", {**out.sample_context("sb.result"), "player": "BadWord123"}).player == "B********3"


async def test_everything_sent_is_reviewed(listed, monkeypatch):
    """回复、推送和文件都经过 core.Bot，新的平台不用自己处理。"""
    from app.bot import core, review

    got = []

    class FakeBot(core.Bot):
        async def _deliver(self, target_type, target_id, message, event):
            got.append(message)
            return ""

    bot, event = FakeBot(), core.MessageEvent("5", core.Message("/x"))
    await bot.push("group", "1", core.parse_push("[CQ:at,qq=4321] BadWord123"))
    assert got.pop() == core.Message([core.MessageSegment.at(4321), core.MessageSegment.text(" B********3")])
    await bot.send(event, "BadWord123")
    assert got.pop().extract_plain_text() == "B********3"
    await bot.send_file(event, b"x", "BadWord123.png")
    assert got.pop()[0].data == {"data": b"x", "name": "B********3.png"}

    monkeypatch.setattr(review.safety, "clean", lambda _t: 1 / 0)  # 审查出错时不能照原样发出去
    await bot.send(event, "BadWord123")
    assert got.pop().extract_plain_text() == review.BLOCKED


def test_editing_the_list(monkeypatch):
    assert safety.pack(" 坏词 \n=bad\n\n坏词\n") == "坏词\n=bad" and safety.pack("") == ""
    for wrong in ("a", "x" * 41):
        with pytest.raises(ValueError):
            safety.pack(wrong)
    monkeypatch.setattr(settings, "sensitive_words", "=bad")
    monkeypatch.setattr(settings, "sensitive_enabled", False)
    assert safety.clean("bad") == "bad"

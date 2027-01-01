"""第二十八阶段：记录每个指令的耗时。"""

import asyncio
from contextlib import suppress
from functools import partial

import pytest
from test_phase18 import _group_event


@pytest.fixture
def timing():
    from app.bot import timing

    timing.recent.clear()
    yield timing
    timing.recent.clear()


@pytest.fixture
def run(timing):
    """让一个临时的指令走一遍流程。"""
    from app.bot import core

    class FakeBot(core.Bot):
        async def _deliver(self, target_type, target_id, message, event):
            await asyncio.sleep(0.05)
            return "1"

    async def go(handler, text):
        matcher = core.Matcher()
        matcher.handle()(partial(handler, matcher))
        event = _group_event(text)
        with timing.record(event), suppress(RuntimeError):
            await matcher.run(FakeBot(), event, core.Message())

    return go


async def test_each_step_is_recorded(timing, run, monkeypatch):
    from app.core import http_client

    client = http_client.APIClient(name="slow_site", base_url="")

    async def request(*_a, **_k):
        await asyncio.sleep(0.06)

    monkeypatch.setattr(client, "_request", request)

    async def handler(matcher):
        await asyncio.create_task(client.request())  # 图标等在另一个任务里下载，也要算进来
        with timing.step("draw"):
            await asyncio.sleep(0.03)
        await matcher.finish("ok")

    await run(handler, "/sb SomePlayer")
    (row,) = timing.recent
    assert row["command"] == "/sb" and "SomePlayer" not in str(row)
    assert row["site"] == "slow_site" and row["site_seconds"] >= 0.05
    assert row["data"] >= 0.05 and row["draw"] >= 0.02 and row["send"] >= 0.04 and row["icons"] == 0
    assert abs(row["total"] - row["data"] - row["draw"] - row["send"]) <= 0.03


async def test_no_reply_is_not_recorded_and_failures_are(timing, run):
    async def silent(_matcher):
        return None

    async def broken(matcher):
        await matcher.send("查询失败")
        raise RuntimeError

    await run(silent, "/x")
    assert not timing.recent
    await run(broken, "/y")
    assert timing.recent[0]["command"] == "/y"


async def test_steps_outside_a_command_do_nothing(timing):
    with timing.step("draw"):
        pass
    timing._requested("x", 1.0)
    assert not timing.recent

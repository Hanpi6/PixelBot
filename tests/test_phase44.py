"""第四十四阶段：实验性功能。可能违反 Hypixel 规定的功能默认关闭，关闭后一次都不查询。"""

from pathlib import Path

import pytest

from app.core.config.settings import Settings, settings
from app.services import app_settings, command_registry
from app.services import output_system as out
from app.services import subscriptions as subs
from app.services.command_registry import DEFAULT_COMMANDS
from app.services.skyblock import forge
from test_phase32 import hypixel  # noqa: F401
from test_phase38 import MIN, job, world  # noqa: F401

KEYS = {k: d for k, d in app_settings.SETTING_DEFS.items() if d["category"] == app_settings.EXPERIMENTAL}


def test_everything_is_off_by_default_and_explained():
    switches = [k for k, d in KEYS.items() if d["type"] == "bool"]
    assert switches == ["player_watch_enabled", "forge_watch_enabled"]
    assert not any(Settings.model_fields[k].default for k in switches)
    page = Path("frontend/static/admin/pages/experimental.js").read_text(encoding="utf-8")
    assert all(f"'{k}'" in page for k in KEYS) and all(t in page for t in ("使用方法", "风险", "责任"))
    ours = [c for c in DEFAULT_COMMANDS if c["category"] == "experimental"]
    assert {c["key"] for c in ours} == {"watch", "forgemonitor"}
    assert all("默认关闭" in "".join(c["details"]) and "责任" in "".join(c["details"]) for c in ours)
    assert "watch" in command_registry.QUIET  # 单独一栏之后仍然不公开


async def test_a_disabled_forge_monitor_never_reads_the_profile(world, monkeypatch):  # noqa: F811
    world.jobs = [job(1, world.now + 30 * MIN)]
    sub = await subs.add_subscription("forge", "steve", targets=[("group", "777")], admin=True)
    assert world.asked == 1
    monkeypatch.setattr(settings, "forge_watch_enabled", False)
    world.now += 3 * settings.forge_watch_interval * 1000
    assert await forge.needs_check(sub["ref_id"])  # 已经到时间
    await subs.run_due_subscriptions(players=True)
    assert "未启用" in (await subs.check_subscription(sub["id"]))["error"]  # 后台手动检查也不查询
    with pytest.raises(ValueError, match="未启用"):
        await subs.add_subscription("forge", "steve", admin=True)
    assert world.asked == 1
    assert not next(s for s in subs.sources_meta() if s["source"] == "forge")["enabled"]
    monkeypatch.setattr(settings, "forge_watch_enabled", True)
    await subs.run_due_subscriptions(players=True)
    assert world.asked == 2  # 重新开启后，原来的名单继续使用


async def test_a_disabled_watch_never_asks_hypixel(hypixel, monkeypatch):  # noqa: F811
    await subs.add_subscription("player", "steve", owner_qq="1", targets=[("private", "1")])
    monkeypatch.setattr(settings, "player_watch_enabled", False)

    async def asked(*_a, **_k):
        raise AssertionError("不应该查询")

    monkeypatch.setattr(subs.watch, "fetch", asked)
    result = await subs.run_due_subscriptions(players=True)
    assert result["checked"] == 0


async def test_forgemonitor_says_it_is_off(world, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from app.bot.commands import skyblock_extra as cmd
    from app.services import player_bindings

    monkeypatch.setattr(cmd.mc_player, "identify", subs.mc_player.identify)
    monkeypatch.setattr(settings, "forge_watch_enabled", False)
    await player_bindings.add("555", "steve")
    event = SimpleNamespace(get_user_id=lambda: "10001", group_id=None)
    listed = await cmd._forge_monitor(event, [])
    assert "未启用" in await out.render("forgemonitor.result", **{**cmd._MONITOR_CTX, **listed})
    with pytest.raises(ValueError, match="未启用"):
        await cmd._forge_monitor(event, ["steve"])
    assert (await cmd._forge_monitor(event, ["steve", "off"]))["state"] == "not_found"  # 关闭时仍然可以取消

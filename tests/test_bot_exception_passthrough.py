"""回归测试：指令处理器内的 finish（Finished）不能被宽泛 except 当成业务错误。"""

from __future__ import annotations

import pytest
from app.bot.core import Message
from app.bot.core import Finished


class _FakeEvent:
    def get_user_id(self) -> str:
        return "90000"


async def test_sub_list_finish_is_not_turned_into_error(monkeypatch):
    from app.bot.commands import subscriptions as cmd_mod

    calls: list[str] = []

    async def fake_finish(text=""):
        calls.append(str(text))
        raise Finished

    async def fake_is_admin(event):
        return True

    async def fake_list():
        return []

    monkeypatch.setattr(cmd_mod.sub_cmd, "finish", fake_finish)
    monkeypatch.setattr(cmd_mod, "_is_admin", fake_is_admin)
    monkeypatch.setattr(cmd_mod.subscriptions, "list_subscriptions", fake_list)

    with pytest.raises(Finished):
        await cmd_mod.handle_sub(None, _FakeEvent(), Message("list"))
    assert len(calls) == 1
    assert "暂无订阅" in calls[0]
    assert "操作失败" not in calls[0]


async def test_customcmd_list_finish_is_not_turned_into_error(monkeypatch):
    from app.bot.commands import custom as cmd_mod

    calls: list[str] = []

    async def fake_finish(text=""):
        calls.append(str(text))
        raise Finished

    async def fake_is_admin(qq):
        return True

    async def fake_list():
        return []

    monkeypatch.setattr(cmd_mod.custom_cmd, "finish", fake_finish)
    monkeypatch.setattr(cmd_mod.permissions, "is_admin", fake_is_admin)
    monkeypatch.setattr(cmd_mod.cc, "list_commands", fake_list)

    with pytest.raises(Finished):
        await cmd_mod.handle_customcmd(None, _FakeEvent(), Message("list"))
    assert len(calls) == 1 and "暂无自定义指令" in calls[0]
    assert "操作失败" not in calls[0]

"""SkyBlock 日历指令，不用查玩家。

/calendar 当月日历　/events 全年活动　/fc [p2] 未来的农业竞赛
/fc 当季 作物…  机器人管理员填写本月的当季作物（公开资料里没有），之后的竞赛会标出来
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any


from app.bot.core import Finished, Message, MessageEvent, on_command
from app.bot.query import fail, reply, take_text_flag
from app.services import command_registry, permissions
from app.services import output_system as out
from app.services.skyblock import calendar

calendar_cmd = on_command("calendar", aliases={"calender", "日历"})
events_cmd = on_command("events", aliases={"event", "活动"})
fc_cmd = on_command("fc", aliases={"farmingcontests", "farmingcontest", "农业竞赛"})


def _simple(cmd: Any, key: str, load: Callable[[], Awaitable[dict[str, Any]]]) -> None:
    @cmd.handle()
    async def _handle(event: MessageEvent, arg: Message) -> None:
        try:
            await reply(cmd, key, {**await load(), "cmd": await command_registry.command_names("events", "fc")}, as_text=take_text_flag(arg.extract_plain_text())[1])
        except Finished:
            raise
        except Exception as e:  # noqa: BLE001
            await fail(cmd, e)


_simple(calendar_cmd, "calendar.result", calendar.calendar_context)
_simple(events_cmd, "events.result", calendar.events_context)


async def _season(words: list[str]) -> None:
    found = [calendar.crop_name(w) for w in words]
    if wrong := [w for w, crop in zip(words, found) if crop is None]:
        await fc_cmd.finish(await out.render("fc.season_usage", word="、".join(wrong)))
    crops = [c for c in dict.fromkeys(found) if c]
    await fc_cmd.finish(await out.render("fc.season", crops=crops, until=await calendar.set_season(crops)))


@fc_cmd.handle()
async def handle_fc(event: MessageEvent, arg: Message) -> None:
    text, as_text = take_text_flag(arg.extract_plain_text())
    words = text.split()
    try:
        if words and words[0] in ("当季", "season") and await permissions.is_admin(str(event.get_user_id())):
            await _season([w for w in re.split(r"[\s,，、]+", text)[1:] if w])
        page = re.fullmatch(r"p?(\d{1,2})", words[0].lower()) if len(words) == 1 else None
        if words and not page:
            await fc_cmd.finish(await out.render("fc.usage"))
        data = await calendar.contests_context(int(page[1]) if page else 1)
        name = (await command_registry.command_names("fc"))["fc"]
        await reply(fc_cmd, "fc.result", {**data, "next": f"/{name} p{data['page'] + 1}" if data["page"] < data["pages"] else ""}, as_text=as_text)
    except Finished:
        raise
    except Exception as e:  # noqa: BLE001
        await fail(fc_cmd, e)

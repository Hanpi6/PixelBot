"""第二十九阶段：时间精确到秒、工作人员称号、标签左右留白。"""

from datetime import datetime, timedelta

import pytest

from app.renderer import engine, theme
from app.services.hypixel.identity import last_seen, parse_rank


def test_times_have_year_and_seconds():
    from app.bot.commands.market import _fmt_time_left
    from app.services.hypixel.stats import _span
    from app.services.mayor import left_text

    who = {"status": "offline", "last_logout": 1_798_000_000_000}
    assert engine._status_text(who) == "离线，2026-12-23 12:26:40 下线"
    assert last_seen(who) == "最后上线 2026-12-23 12:26:40"
    assert [_fmt_time_left(s) for s in (93_784, 3_661, 61, 5, 0)] == ["1天2小时3分4秒", "1小时1分1秒", "1分1秒", "5秒", "已结束"]
    now = datetime(2026, 12, 28)
    assert left_text(now + timedelta(days=1, seconds=5), now) == "1 天 0 小时 0 分 5 秒"
    assert left_text(now + timedelta(seconds=65), now) == "1 分 5 秒" and left_text(now, now) == "0 秒"
    assert _span(3_725) == "1 小时 2 分 5 秒" and _span(3_720, exact=False) == "1 小时 2 分"  # 来源只有分钟


@pytest.mark.parametrize("raw", [{"rank": "ADMIN"}, {"rank": "STAFF"}, {"rank": "OWNER", "prefix": "§c[§6ዞ§c]"}, {"prefix": "§c[§6ዞ§c]"}])
def test_staff_symbol(raw):
    rank = parse_rank(raw)
    assert (rank["text"], rank["color"], rank["text_color"]) == ("ዞ", "red", "gold")


def test_youtube_is_white_with_or_without_prefix():
    for raw in ({"rank": "YOUTUBER"}, {"rank": "YOUTUBER", "prefix": "§c[§fYOUTUBE§c]"}):
        assert parse_rank(raw) == {"text": "YOUTUBE", "color": "red", "text_color": "white"}
    assert parse_rank({"prefix": "§d[PIG§b+++§d]"})["plus"] == "+++"


@pytest.mark.parametrize("font", list(theme.themes()))
def test_tags_are_even_on_both_sides(font):
    with theme.using(font):
        left, right = engine.face(60, "strong").ink("ዞ")
        assert right - left > 10  # 每套字体都画得出这个符号
        for texts in (("MVP", "++"), ("MVP", "+"), ("VIP", "+"), ("PIG", "+++"), ("ዞ",)):
            f, spots = engine._pill(texts, 64)
            for text, (start, width) in zip(texts, spots):
                a, b = f.ink(text)
                assert start + a == width - (start + b)

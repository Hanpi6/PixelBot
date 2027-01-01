"""第二十七阶段：后台可以改时区，所有显示的时间都跟着换算。"""

from datetime import datetime, timedelta

import pytest

from app.core import timeutil
from app.core.config.settings import settings
from app.core.timeutil import ZONES, fmt_published, fmt_time, now_local, zone, zone_name


@pytest.fixture
def use_zone(monkeypatch):
    return lambda name: monkeypatch.setattr(settings, "bot_timezone", name)


@pytest.mark.parametrize(("name", "text"), [("UTC+8", "2026-12-28 10:15:00"), ("UTC-5", "2026-12-27 21:15:00"), ("UTC+5:30", "2026-12-28 07:45:00"), ("UTC-3:30", "2026-12-27 22:45:00"), ("UTC+0", "2026-12-28 02:15:00")])
def test_every_input_is_converted(use_zone, name, text):
    use_zone(name)
    for value in (datetime(2026, 12, 28, 2, 15), "2026-12-28T02:15:00Z", "2026-12-28T11:15:00+09:00"):
        assert fmt_time(value) == text


def test_all_zones_are_valid_and_wrong_values_fall_back(use_zone):
    for name in ZONES:
        use_zone(name)
        assert zone_name() == name and -12 <= zone().utcoffset(None) / timedelta(hours=1) <= 14
    use_zone("Asia/Shanghai")
    assert zone_name() == "UTC+8"


def test_date_only_news_never_moves_to_another_day(use_zone):
    from app.services.notifications.templates import push_ctx
    from app.services.updates.common import parse_human_date, summarize_hypixel_news

    use_zone("UTC-5")
    day = parse_human_date("8th December 2026")
    assert fmt_published(day) == "2026-12-08"
    assert "2026-12-08" in summarize_hypixel_news({"title": "x"}, day, "official")
    assert fmt_published(datetime(2026, 12, 8, 1, 30)) == "2026-12-07 20:30:00"
    assert push_ctx({"title": "x", "source": "hypixel", "published_at": day})["date"] == "2026-12-08"


def test_dungeon_reset_and_card_footer(use_zone, monkeypatch):
    from app.renderer import engine
    from app.services.skyblock import dungeons, format as sb_format

    now = 20_000 * 86_400_000 + 5 * 3_600_000
    recent = dungeons.recent_runs({"dungeons": {"daily_runs": {"current_day_stamp": 20_000, "completed_runs_count": 3}}}, now)
    drawn = []
    real = engine.Pen.text
    monkeypatch.setattr(engine.Pen, "text", lambda self, x, y, text, *a, **k: drawn.append(text) or real(self, x, y, text, *a, **k))
    for name, reset in (("UTC+8", "08:00:00（UTC+8）"), ("UTC-5", "19:00:00（UTC-5）"), ("UTC+5:30", "05:30:00（UTC+5:30）")):
        use_zone(name)
        assert sb_format._recent(recent)["reset"] == reset  # 重置固定在 UTC 0 点，只换显示
        assert recent["today"] == 3
        drawn.clear()
        engine.render(engine.Card("x", sections=[]))
        assert any(t.startswith("查询时间 ") and t.endswith(f"（{name}）") for t in drawn)


def test_days_and_chart_lines_follow_the_zone(use_zone):
    from app.renderer.engine import Chart
    from app.services.bazaar.lookup import by_day

    start = datetime(2026, 12, 20, 0, 0)
    rows = [{"at": start + timedelta(hours=h)} for h in range(96)]
    times = [timeutil.to_ms(r["at"]) for r in rows]
    for name, first in (("UTC+0", 24), ("UTC+8", 16), ("UTC-5", 5)):
        use_zone(name)
        assert len(by_day(rows, 96)[0][1]) == first  # 第一天有几个小时
        chart = Chart(times, [("a", [1.0] * 96, (1, 2, 3))], str)
        spots = chart._dates(0, 95)
        assert spots[0][0] == first % 24 or spots[0][0] == first


def test_daily_traffic_and_reply_variables_use_the_zone(use_zone):
    from app.core.http_client import TrafficMeter
    from app.services.custom_commands import render_reply

    for name in ("UTC-12", "UTC+14"):  # 这两个时区的日期永远不同
        use_zone(name)
        today = now_local().date().isoformat()
        assert TrafficMeter().snapshot()["day"] == today and render_reply("{date}") == today


async def test_the_setting_is_saved_and_checked(temp_db, use_zone):
    from app.services import app_settings

    use_zone("UTC+8")
    await app_settings.refresh_from_db()  # 启动时会先读一次
    await app_settings.set_setting("bot_timezone", "UTC-5")
    assert zone_name() == "UTC-5"
    with pytest.raises(ValueError):
        await app_settings.set_setting("bot_timezone", "UTC+99")
    await app_settings.reset_setting("bot_timezone")
    assert zone_name() == "UTC+8"

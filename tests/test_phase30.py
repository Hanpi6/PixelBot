"""标题背景和卡片排版。"""

import datetime

import pytest
from PIL import Image

from app.renderer import cards, scenes, theme
from app.renderer import engine as e
from app.renderer.theme import face
from app.services.hypixel import stats
from app.services.output_system.samples import game_raw


def test_every_game_has_its_own_scene():
    keys = [g["key"] for g in stats.games()]
    assert not [k for k in keys if k not in scenes.ART]
    assert len({tuple(scenes.ART[k]) for k in keys}) == len(keys)
    for game in stats.games():
        assert cards.build("stats.result", stats.game_ctx(game_raw(game), game["key"], "Steve")).scene == game["key"]


@pytest.mark.parametrize("name", scenes.ART)
def test_scene_art_is_valid(name):
    """超出大小会盖到标题文字；颜色写错会在画的时候才报错。"""
    rows = scenes.ART[name]
    assert len({len(r) for r in rows}) == 1
    assert len(rows) <= scenes.MAX_ROWS and len(rows[0]) <= scenes.MAX_COLS
    assert set("".join(rows)) <= {*scenes._COLORS, "g", "l", "."}


@pytest.mark.parametrize("hour", [6, 12, 18, 23])
def test_scene_stays_clear_of_the_title(monkeypatch, hour):
    monkeypatch.setattr(scenes, "now_local", lambda: datetime.datetime(2026, 12, 28, hour))
    pictures = {}
    for name in ("bedwars", "walls", "没有这个游戏"):
        pictures[name] = Image.new("RGB", (e.W, e.SKY))
        scenes.draw(pictures[name], "same", name)
    left = (0, 0, e.W - e.PAD - 290, e.SKY)
    assert pictures["bedwars"].crop(left).tobytes() == pictures["walls"].crop(left).tobytes()
    assert pictures["bedwars"].tobytes() != pictures["没有这个游戏"].tobytes()


@pytest.mark.parametrize("font", [theme.DEFAULT, "minecraft"])
def test_wrap_keeps_long_ids_and_avoids_short_last_lines(font):
    with theme.using(font):
        f, uuid = face(28), "8f3a1c52-6d0e-4b7a-9c41-2e5f7a90b6d8"
        lines = e.wrap(uuid, f, 420)
        assert "".join(lines) == uuid and len(lines) > 1
        assert all(f.length(ln) <= 420 for ln in lines) and lines[0].endswith("-")
        text = "挂单买入再挂单卖出，已扣除手续费"
        for limit in range(200, 500, 20):
            lines = e.wrap(text, f, limit)
            assert "".join(lines) == text and len(lines[-1]) > 3
            assert all(f.length(ln) <= limit for ln in lines)


def test_half_panels_are_balanced():
    assert e._sides([100, 100, 100, 100]) == [0, 1, 0, 1]
    heights = [630, 670, 510, 430, 330, 360, 380]
    sides = e._sides(heights)
    cols = [sum(h for h, s in zip(heights, sides) if s == c) for c in (0, 1)]
    assert sides[0] == 0 and abs(cols[0] - cols[1]) < 150


def test_two_column_rows_line_up():
    items = [{"title": "Gemstone Collection", "sub": "一二三" * 20, "value": "1"}, {"title": "A", "value": "2"}, {"title": "B", "value": "3"}]
    one, two = e.Rows(items, compact=True), e.Rows(items, compact=True, cols=2)
    assert two.measure(1252) < e.Rows(items, compact=True).measure(598)
    assert one.measure(1252) > 0


def test_stats_only_leaves_room_for_notes_where_used():
    plain, noted = ("甲", "1"), ("乙", "2", None, "说明")
    assert e.Stats([noted, plain], cols=1).measure(500) == e.Stats([plain, plain], cols=1).measure(500) + 44

"""图标的来源与下载、名称替换。"""

from __future__ import annotations

import io
import json
import re
from types import SimpleNamespace

import pytest
from PIL import Image

from app.core import wording
from app.core.config.settings import settings
from app.gamedata import load
from app.renderer import assets, cards, engine, skin
from app.services import output_system as out


def _png(size=(16, 16), color=(200, 40, 40, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", size, color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def site(monkeypatch, tmp_path):
    """假的 SkyCofl 和 Mojang：pages 里没有的都是 404，down 里的网站连不上。"""
    s = SimpleNamespace(pages={}, down=set(), calls=[], dir=tmp_path)

    async def request(client, method, url, **kw):
        s.calls.append(url)
        if any(url.startswith(d) for d in s.down):
            raise TimeoutError("连不上")
        body = s.pages.get(url.rpartition("/")[2])
        return SimpleNamespace(status_code=404 if body is None else 200, content=body or b"")

    monkeypatch.setattr(settings, "card_item_icons", True)
    for name, value in (("_DIR", tmp_path), ("_paused_until", 0.0), ("_failures", 0), ("http_manager", SimpleNamespace(client=None))):
        monkeypatch.setattr(assets, name, value)
    monkeypatch.setattr(skin, "http_manager", SimpleNamespace(client=None))
    monkeypatch.setattr(assets._api, "request", request)
    monkeypatch.setattr(skin._textures, "request", request)
    assets._memory.clear()
    assets._missing.clear()
    yield s
    assets._memory.clear()
    assets._missing.clear()


def test_every_drawn_icon_is_requested(monkeypatch):
    """卡片上画的每个图标都要先登记，否则永远只会显示第一个字（大图标以前就漏了）。"""
    drawn: set[str] = set()
    real = engine.Pen.icon
    monkeypatch.setattr(engine.Pen, "icon", lambda self, x, y, size, item, *a, **k: (drawn.add(str(item)) if item else None, real(self, x, y, size, item, *a, **k))[1])
    for key in cards.CARDS:
        drawn.clear()
        card = cards.build(key, out.sample_context(key))
        cards.draw(card)
        assert drawn <= engine.needs(card)[0], key


def test_fixed_icons_exist_on_skycofl():
    """这些写法查过，SkyCofl 没有图。"""
    wrong = {"SKELETON_SKULL", "BREWING_STAND", "SKULL_ITEM", "COCOA_BEANS", "NETHER_WART"}
    assert not wrong & set(assets.common())
    assert {"PET_SKELETON", "BREWING_STAND_ITEM", "INK_SACK:3", "WITHER_RELIC"} <= set(assets.common())
    assert all(re.fullmatch(r"[0-9a-f]{40,64}", v) for v in load("icon_heads").values())


async def test_icon_names_and_second_source(site):
    head = Image.new("RGBA", (64, 64), (90, 160, 90, 255))
    buf = io.BytesIO()
    head.save(buf, format="PNG")
    site.pages = {"INK_SACK:3": _png(), "RUNE_HEARTS": _png(), "BONZO_STAFF": _png(), "ATTRIBUTE_SHARD": _png(), load("icon_heads")["PET_BEE"]: buf.getvalue()}
    got = await assets.icons({"INK_SACK:3", "RUNE_HEARTS_1", "STARRED_BONZO_STAFF", "PET_BEE", "SHARD_BRAND_NEW", "NOTHING"})
    assert set(got) == {"INK_SACK:3", "RUNE_HEARTS_1", "STARRED_BONZO_STAFF", "PET_BEE", "SHARD_BRAND_NEW"}
    assert got["PET_BEE"].size == (96, 96) and got["PET_BEE"].getpixel((48, 30))[3] == 255 and got["PET_BEE"].getpixel((1, 1))[3] == 0
    # 新碎片用的是通用图，不保存，以后有了自己的图才会换上
    assert {p.stem for p in site.dir.iterdir()} == {"INK_SACK-3", "RUNE_HEARTS_1", "STARRED_BONZO_STAFF", "PET_BEE"}


async def test_skycofl_down(site):
    site.pages = {load("icon_heads")["PET_BEE"]: _png((64, 64))}
    site.down = {assets._BASE}
    assert set(await assets.icons({"PET_BEE", "HYPERION"})) == {"PET_BEE"}
    assert assets._paused_until == 0.0  # 偶尔一张失败不暂停
    for item in ("A1", "A2", "A3"):
        await assets.icons({item})
    assert assets._paused_until > 0


async def test_preload_only_once(site, monkeypatch):
    monkeypatch.setattr(assets, "common", lambda: ["HYPERION", "WHEAT"])
    site.pages = {"HYPERION": _png(), "WHEAT": _png()}
    assert assets.status() == (0, 2)
    await assets.preload(gap=0)
    assert len(site.calls) == 2 and assets.status() == (2, 0)
    await assets.preload(gap=0)
    assert len(site.calls) == 2


async def test_own_picture_wins(site):
    (site.dir / "HYPERION.png").write_bytes(_png((40, 40)))
    assert (await assets.icons({"HYPERION"}))["HYPERION"].size == (40, 40) and site.calls == []


def test_words_are_checked():
    assert wording.parse(" 地牢 ＝ 地宫 \n\n农业=种田") == {"地牢": "地宫", "农业": "种田"}
    for bad in ("地牢", "=地宫", "地牢=", "a=b=c", "a=b\na=c", "a=b\nb=c", "x" * 31 + "=y"):
        with pytest.raises(ValueError):
            wording.parse(bad)


def test_swap(monkeypatch):
    monkeypatch.setattr(settings, "card_words", "地牢=地宫\n农业=农业技能\nHyperion=海波龙\ndungeon=地宫")
    assert wording.swap("地牢到 50 级，查 /dungeon，Hyperion 和 Hyperion_X") == "地宫到 50 级，查 /dungeon，海波龙 和 Hyperion_X"
    assert wording.swap(wording.swap("农业")) == "农业技能"
    assert wording.original("地宫") == "地牢"
    monkeypatch.setattr(settings, "card_words", "坏掉的内容")
    assert wording.swap("地牢") == "地牢"


def _texts(node, found):
    if isinstance(node, str):
        found.append(node)
    elif isinstance(node, dict):
        [_texts(v, found) for v in node.values()]
    elif isinstance(node, (list, tuple)):
        [_texts(v, found) for v in node]
    elif hasattr(node, "__dataclass_fields__"):
        [_texts(getattr(node, f), found) for f in node.__dataclass_fields__]
    return found


async def test_names_change_everywhere(monkeypatch, temp_db):
    from app.services.skyblock import sbxp

    before = {k: engine.needs(cards.build(k, out.sample_context(k))) for k in cards.CARDS}
    player = cards.build("dungeon.result", out.sample_context("dungeon.result")).player
    monkeypatch.setattr(settings, "card_words", f"地牢=地宫\n{player}=别人")
    for key in cards.CARDS:
        card = cards.build(key, out.sample_context(key))
        assert "地牢" not in json.dumps(_texts(card, []), ensure_ascii=False), key
        assert engine.needs(card) == before[key]
        cards.draw(card)
    card = cards.build("dungeon.result", out.sample_context("dungeon.result"))
    assert card.player == player and "地宫 Catacombs" in _texts(card, [])
    text = await out.render("dungeon.result", **out.sample_context("dungeon.result"))
    assert "地宫" in text and "地牢" not in text
    assert sbxp.find_category("地宫") == sbxp.find_category("地牢") is not None


def test_kept_names(monkeypatch):
    """原来和新的一样，表示固定不变；没有作用时保存时去掉。"""
    words = wording.parse("地牢=地宫\n地牢大厅=地牢大厅\n农业=农业")
    assert wording.tidy(words) == {"地牢": "地宫", "地牢大厅": "地牢大厅"}
    monkeypatch.setattr(settings, "card_words", "地牢=地宫\n地牢大厅=地牢大厅")
    assert wording.swap("地牢大厅，地牢等级") == "地牢大厅，地宫等级"


def test_catalog(monkeypatch):
    from pathlib import Path

    from app.services import names

    monkeypatch.setattr(settings, "card_words", "地牢=地宫\n地牢等级=副本等级\n自己加的=别的")
    data = names.catalog()
    rows = {i["name"]: i for g in data["groups"] for i in g["items"]}
    assert len(rows) == sum(len(g["items"]) for g in data["groups"]) > 150  # 每个名称只有一行
    assert rows["地牢"]["own"] == "地宫" and rows["地牢大厅"]["auto"] == "地宫大厅" and rows["地牢大厅"]["own"] == ""
    assert (rows["地牢等级"]["own"], rows["地牢等级"]["auto"]) == ("副本等级", "地宫等级")
    assert rows["农业"]["en"] == "Farming" and rows["私人岛屿"]["en"] == "Private Island" and rows["起床战争"]["en"] == "Bed Wars"
    assert [n for n, i in rows.items() if not i["en"]] == []  # 每个名称都要有英文原名，新增的补到 names.json 的 en
    assert data["others"] == [["自己加的", "别的"]]
    # 每个名称都符合保存时的规则
    wording.parse("\n".join(f"{n}={n}" for n in rows))
    # names.json 列的词都真的用在程序里，不会出现改了没有反应的名称
    root = Path(__file__).resolve().parents[1] / "app"
    code = "".join(p.read_text(encoding="utf-8") for d in ("renderer", "services/output_system", "services/skyblock") for p in (root / d).rglob("*.py"))
    assert [n for g in load("names")["groups"] for n in g["names"] if n not in code] == []


def test_use_english_name(monkeypatch):
    """改成英文原名时，「农业 Farming」不会变成「Farming Farming」。"""
    monkeypatch.setattr(settings, "card_words", "农业=Farming")
    assert wording.swap("农业 Farming，农业等级") == "Farming，Farming等级"


async def test_words_setting(temp_db):
    from app.services import app_settings

    assert app_settings._coerce("card_words", "地牢 ＝ 地宫\n") == "地牢=地宫"
    assert app_settings._coerce("card_words", "地牢=地宫\n农业=农业") == "地牢=地宫"
    with pytest.raises(ValueError):
        app_settings._coerce("card_words", "地牢")


def test_old_dungeon_name_still_works(monkeypatch):
    """默认名称从「地下城」改成「地牢」，后台以前填过的替换和玩家的旧说法都要能用。"""
    from app.services.skyblock import sbxp

    for words in ("", "地下城=地牢"):
        monkeypatch.setattr(settings, "card_words", words)
        assert sbxp.find_category("地牢") == sbxp.find_category("地下城") == "dungeon"
        assert "地牢" in sbxp.category_names() and wording.swap("地牢大厅") == "地牢大厅"


def test_old_command_words_still_work():
    from app.services.command_registry import DEFAULT_COMMANDS

    words = {c["key"]: c["aliases"] for c in DEFAULT_COMMANDS}
    for key, both in (("dungeon", {"地牢", "地下城"}), ("hotm", {"山心", "采矿之心"}), ("hotf", {"树心", "森林之心"})):
        assert both <= set(words[key])

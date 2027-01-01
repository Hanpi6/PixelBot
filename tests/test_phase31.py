"""phase31：/expguide 的具体来源、/hotm、/hotf、日历和农业竞赛。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.gamedata import load
from app.services import mayor as sb
from app.services.skyblock import calendar, sbxp, trees, xpsteps
from app.services.skyblock import sbxp_rules as rules

NOW = datetime(2026, 12, 28, 9, 20, 26, tzinfo=timezone.utc)


def _src(**member):
    return {"member": member, "team": [member], "garden": None, "museum": None}


# ---------- 经验来源 ----------


def test_task_ids_match_the_rules_and_the_limits():
    tasks = {t["key"]: t for t in sbxp.tasks()}
    for key, ids in load("xp_tasks").items():
        if key.startswith("_") or key in ("contacts", "parts"):
            continue
        hits = [rules.task_xp(i, list(tasks.values())) for i in ids]
        assert all(h and h[0] == key for h in hits), key
        assert sum(h[1] for h in hits) <= rules.max_of(tasks[key]), key
    for key, names in load("xp_tasks")["parts"].items():
        assert len(names) == len(rules.rules_of(tasks[key])), key


def test_ladder_only_counts_the_difference():
    step = {"cost": 0, "xp": 3}
    got = list(xpsteps._ladder(2, [(1, {**step, "cost": 1}), (4, {**step, "cost": 10}), (5, {**step, "cost": 90})]))
    assert [(s["cost"], s["xp"]) for s in got] == [(10, 6), (90, 3)]  # 低的不列；高一级只算多出来的


def test_museum_counts_lower_items_once():
    """捐了高级的，低级的也算；已经捐过的不再给经验。"""
    worth, lower = load("sbxp_tables")["museum"], load("sbxp_tables")["museum_children"]
    high = "ADVANCED_GARDENING_AXE"
    low = lower[high]
    rows = xpsteps.buyable({**_src(), "museum": ["HYPERION"]}, {high: 10.0, low: 9.0}.get, {}, None)
    assert [(s["icon"], s["xp"]) for s in rows] == [(high, worth[high] + worth[low])]
    rows = xpsteps.buyable({**_src(), "museum": [low]}, {high: 10.0, low: 9.0}.get, {}, None)
    assert [s["xp"] for s in rows] == [worth[high]]


def test_minions_are_in_order_and_include_other_minions():
    member = {"player_data": {"crafted_generators": ["WHEAT_1", "WHEAT_2"]}}
    rows = xpsteps.buyable(_src(**member), lambda k: 1.0, {}, None)
    wheat = [s["name"] for s in rows if s["name"].startswith("Wheat Minion")]
    assert wheat[0] == "Wheat Minion III" and len(wheat) == 9  # XII 要向 NPC 兑换，没有价格
    book = load("xp_costs")["minions"]
    need = next(t for t in book["REVENANT"]["tiers"] if t and any(k.startswith("ZOMBIE_GENERATOR") for k in t))
    assert need  # Revenant 用 Zombie Minion 合成
    first = next(s for s in rows if s["name"] == "Revenant Minion I")
    assert first["cost"] >= sum(book["ZOMBIE"]["tiers"][0].values())


def test_accessories_use_the_best_of_each_family():
    names = {k: {"name": k, "tier": t, "category": "ACCESSORY"} for k, t in (("WOLF_TALISMAN", "COMMON"), ("WOLF_RING", "RARE"), ("NIGHT_CRYSTAL", "RARE"))}
    price = {"WOLF_TALISMAN": 5.0, "WOLF_RING": 100.0}.get
    got = xpsteps.buyable(_src(), price, names, [{"item_id": "WOLF_TALISMAN", "rarity": "common"}])
    assert [(s["icon"], s["xp"]) for s in got] == [("WOLF_RING", 5)]  # 8 - 3；没有价格的不列
    assert xpsteps.buyable(_src(), price, names, None) == []  # 读不到护符袋时不猜


def test_guide_marks_levels_and_adds_up():
    member = {"leveling": {"experience": 1095, "completed_tasks": []}, "player_data": {"crafted_generators": ["WHEAT_1"]}}
    first = xpsteps.guide(member, 1, lambda k: 1000.0, {}, museum=[])
    every = [xpsteps.guide(member, n, lambda k: 1000.0, {}, museum=[]) for n in range(1, first["pages"] + 1)]
    rows = [r for g in every for s in g["groups"] for r in s["rows"]]
    assert first["groups"][0]["title"] == "升到 11 级" and len(rows) == min(first["count"], 99 * xpsteps.PAGE_SIZE)
    spent = [r["spent"] for r in rows]
    assert spent == sorted(spent) and first["cost"] >= spent[-1]
    assert xpsteps.guide(member, 999, lambda k: 1000.0, {})["page"] <= 99


def test_playable_sources_are_specific():
    member = {"leveling": {"experience": 100, "completed_tasks": ["COMPLETE_CATACOMBS0"]}, "slayer": {"slayer_bosses": {"zombie": {"xp": 20, "boss_kills_tier_0": 3}}}, "player_data": {"experience": {"SKILL_COMBAT": 60}}}
    seen = []
    for page in range(1, 100):
        g = xpsteps.guide(member, page, lambda k: None, {}, only="play")
        seen += [r["name"] for s in g["groups"] for r in s["rows"]]
        if page >= g["pages"]:
            break
    assert "首次通关 F1" in seen and "通关地牢入口" not in seen
    assert "Revenant Horror Slayer 3 级" in seen and "首次击败 Revenant Horror II" in seen and "首次击败 Revenant Horror I" not in seen
    only = xpsteps.guide(member, 1, lambda k: None, {}, only="dungeon")
    assert {r["category"] for s in only["groups"] for r in s["rows"]} == {"dungeon"}


def test_powder_total_is_not_counted_twice():
    """powder_mithril 是累计总量，已经包含花掉的（公开存档里等于 powder_mithril_total + powder_spent_mithril）。"""
    a = sbxp.earned({"mining_core": {"powder_mithril": 480_000, "powder_mithril_total": 240_000, "powder_spent_mithril": 240_000}})
    assert a["powder"] == 200


# ---------- 天赋树 ----------


@pytest.mark.parametrize("kind", ["hotm", "hotf"])
def test_every_perk_has_a_place_and_a_text(kind):
    nodes = load("trees")[kind]
    spots = [tuple(n["at"]) for n in nodes.values()]
    assert len(set(spots)) == len(spots) and all(0 <= x < 7 for x, _ in spots)
    for key, n in nodes.items():
        text = trees.effect(n, n["max"])
        assert text and "{" not in text, key
        assert len(n.get("levels", ())) in (0, n["max"]), key


def test_tree_uses_the_selected_slot():
    member = {
        "skill_tree": {
            "nodes": {"mining": {"mole": 5}, "mining_2": {"mole": 200, "professional": 77, "core_of_the_mountain": 8, "pickobulus": 1}}, "experience": {"mining": 1_178_957.5}, "tokens_spent": {"mountain": 1, "mountain_2": 21},
            "selected_ability": {"mining": "maniac_miner", "mining_2": "pickobulus"}, "selected_skill_tree_slot": {"mining": 2},
        },
        "mining_core": {"powder_mithril": 8_741_932, "powder_spent_mithril": 1, "powder_spent_mithril_2": 8_611_585},
    }  # fmt: skip
    t = trees.tree_ctx("hotm", member)
    by = {n["key"]: n for n in t["nodes"]}
    assert (t["slot"], t["tier"], t["tokens"], t["ability"]) == (2, 9, 21, "Pickobulus")
    assert t["powders"] == [{"name": "秘银矿粉", "icon": "MITHRIL_ORE", "total": 8_741_932, "spent": 8_611_585, "left": 130_347}]
    assert by["mole"]["level"] == 200 and by["mole"]["effect"].endswith("+400") and by["mole"]["next_cost"] is None
    assert by["professional"]["next_cost"] == int(79**2.3) and by["core_of_the_mountain"]["next_cost"] == 1_000_000 and by["core_of_the_mountain"]["powder"] == "冰川矿粉"
    assert trees.tree_ctx("hotf", member) is None and trees.tree_ctx("hotm", {}) is None


# ---------- 日历 ----------


def test_contests_follow_the_real_schedule():
    """公开行程的真实时间：2026-12-28 09:15 UTC 起每小时一场。"""
    v = calendar.contests_view(NOW, 1, calendar.Plan({1_798_449_300: ["Wheat", "Melon", "Cactus"]}))
    assert [r["start_text"] for r in v["contests"][:2]] == ["2026-12-28 17:15:00", "2026-12-28 18:15:00"]
    assert v["contests"][0]["ongoing"] and not v["contests"][1]["ongoing"] and [c["icon"] for c in v["contests"][0]["crops"]] == ["WHEAT", "MELON", "CACTUS"]
    assert len(v["contests"]) == 20 and v["pages"] == 5 and v["unknown"] == 19
    last = calendar.contests_view(NOW, 99, calendar.Plan({}))
    assert last["page"] == 5 and last["contests"][-1]["index"] == 100
    assert calendar.contests_view(NOW + timedelta(minutes=20), 1, calendar.Plan({}))["contests"][0]["start_text"] == "2026-12-28 18:15:00"  # 结束后换下一场


def test_season_crops_only_count_in_their_month():
    month = int(sb.skyblock_now(NOW)["abs_day"] // sb.SB_MONTH_DAYS)
    plan = {1_798_449_300 + i * 3600: ["Wheat"] for i in range(20)}
    rows = calendar.contests_view(NOW, 1, calendar.Plan(plan, {"month": month, "crops": ["Wheat"]}))["contests"]
    assert rows[0]["crops"][0]["hot"] and not rows[-1]["crops"][0]["hot"]
    assert [calendar.crop_name(w) for w in ("wheat", "地狱疣", "sugarcane", "cocoa_beans", "x")] == ["Wheat", "Nether Wart", "Sugar Cane", "Cocoa Beans", None]


def test_year_events_and_mayor_terms():
    mayor = {"name": "Marina", "election_year": 533, "perks": [{"name": "Fishing Festival"}], "minister": {"name": "Finnegan", "perk_name": "Grand Feast"}}
    v = calendar.events_view(NOW, mayor)
    names = [e["name"] for e in v["events"]]
    assert v["year"] == 534 and "Year of the Seal" in names and "Year of the Pig" not in names
    assert "Grand Feast" in names and "Harvest Feast" not in names
    assert names.count("Fishing Festival") == 9  # Late Spring 27 就任，之后每个月一次
    spooky = next(e for e in v["events"] if e["name"] == "Spooky Festival")
    assert (spooky["start_text"], spooky["end_text"], spooky["state"]) == ("2026-12-29 07:35:00", "2026-12-29 08:35:00", "upcoming")
    plain = calendar.events_view(NOW, None)
    assert not plain["mayor_known"] and "Harvest Feast" in [e["name"] for e in plain["events"]]


def test_month_view_marks_today_and_uses_the_zone(monkeypatch):
    from app.core.config.settings import settings

    v = calendar.calendar_view(NOW, None)
    assert len(v["days"]) == 31 and [d["day"] for d in v["days"] if d["state"] == "today"] == [17] and v["start_text"] == "2026-12-28 11:55:00"
    assert v["days"][16]["contest"] and v["days"][0]["auction"] and not v["days"][2]["contest"]
    monkeypatch.setattr(settings, "bot_timezone", "UTC+0")
    assert calendar.calendar_view(NOW, None)["start_text"] == "2026-12-28 03:55:00"


async def test_schedule_failure_still_shows_times(temp_db, monkeypatch):
    async def down(*_, **__):
        raise RuntimeError("down")

    monkeypatch.setattr(calendar._api, "_request", down)
    assert await calendar._schedule() == {}
    until = await calendar.set_season(["Wheat"], NOW)
    assert until == "2026-12-28 22:15:00"


# ---------- 卡片 ----------


@pytest.mark.parametrize("font", ["default", "minecraft"])
def test_account_card_shows_the_whole_uuid(font):
    from app.renderer import engine, theme

    theme.use(font)
    uuid = "8f3a1c52-6d0e-4b7a-9c41-2e5f7a90b6d8"
    facts = engine.Facts([("曾用名", "3 个"), ("皮肤模型", "经典（Steve）"), ("UUID", uuid)])
    assert [len(r) for r in facts._rows(580)] == [2, 1]
    size = facts._size(("UUID", uuid), 532)
    f = engine.face(size or engine.S, "strong")
    assert "".join(engine.wrap(uuid, f, 532, 2)) == uuid


def test_crop_and_perk_names_are_not_split():
    from app.renderer import engine

    for name in [*load("events")["crops"], *(n["name"] for k in ("hotm", "hotf") for n in load("trees")[k].values())]:
        f = engine._word_face(name, 26, 146)
        assert all(f.length(w) <= 146 for w in name.split()), name

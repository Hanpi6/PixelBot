"""phase33：存档的其他内容、徽章、Fire Sale、Bingo 和 Elite 的农业竞赛资料。"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.core.config.settings import settings
from app.renderer import cards, sample
from app.services import command_registry as registry
from app.services import output_system as out
from app.services import subscriptions as subs
from app.services.notifications.templates import render_update
from app.services.output_system import samples
from app.services.skyblock import boards, calendar, extras
from app.services.skyblock import format as fmt

BUILDERS = {
    "sbextras": extras.extras_ctx, "autopet": extras.autopet_ctx, "cf": extras.factory_ctx, "gtc": extras.corpses_ctx, "eh": extras.events_ctx, "ahh": extras.auctions_ctx, "forge": extras.forge_ctx, "contest": extras.contest_ctx,
    "rift": extras.rift_ctx, "safari": extras.safari_ctx, "trophy": extras.trophy_ctx, "abiphone": extras.abiphone_ctx, "garden": lambda m: extras.garden_ctx(m, {}),
}  # fmt: skip


# ---------- 存档的其他内容 ----------


@pytest.mark.parametrize("key", BUILDERS)
def test_empty_save_still_draws(key):
    """新玩家的存档几乎是空的，文字和卡片都不能出错。"""
    ctx = {**out.sample_context(f"{key}.result"), **BUILDERS[key]({})}
    assert out.render_default(f"{key}.result", **ctx).strip()
    card, art = sample.prepare(cards.build(f"{key}.result", ctx), {})
    assert cards.draw(card, art)[:4] == b"\x89PNG"


def test_trophy_background_is_the_best_tier():
    fish = {"blobfish": 5, "blobfish_bronze": 4, "blobfish_silver": 1, "gusher": 1, "gusher_bronze": 1, "total_caught": 6, "last_caught": "blobfish/silver"}
    data = extras.trophy_ctx({"trophy_fish": fish, "leveling": {"completed_tasks": ["TROPHY_BULLFROG_BRONZE", "TROPHY_BULLFROG_GOLD"]}})
    best = {f["name"]: f["best"] for f in (*data["fish"], *data["frogs"])}
    assert best["Blobfish"] == "silver" and best["Gusher"] == "bronze" and not best["Slugfish"]
    assert best["Bullfrog"] == "gold" and data["total"] == 6
    icons = {f["name"]: f["icon"] for f in data["fish"]}
    assert icons["Blobfish"] == "BLOBFISH_SILVER"


def test_every_contact_is_listed_once():
    data = extras.abiphone_ctx({"nether_island_player_data": {"abiphone": {"active_contacts": ["pet_sitter", "somebody_new"]}}})
    names = [c["name"] for c in data["contacts"]]
    assert len(names) == len(set(names)) == 88  # 87 个已知的，加上名单里没有的新联系人
    by = {c["name"]: c for c in data["contacts"]}
    assert by["Kat"]["added"] is True and by["Somebody New"]["added"] is True and by["Jax"]["added"] is False
    assert by["Rusty"]["added"] is None  # 编号没有核对到，不能写成未添加


def test_chip_costs():
    cost = extras._data("chips")["cost"]
    chips = {c["name"]: c for c in extras.chips_of({"cropshot": 20, "sowledge": 19, "evergreen": 1})["items"]}
    assert chips["Cropshot"]["left"] == 0 and chips["Cropshot"]["spent"] == sum(cost)
    assert chips["Sowledge"]["next"] == chips["Sowledge"]["left"] == cost[-1]
    assert chips["Evergreen"]["next"] == cost[0] and chips["Evergreen"]["left"] == sum(cost)


def test_garden_lists_every_crop():
    data = extras.garden_ctx({}, {"garden_experience": 100, "resources_collected": {"WHEAT": 1000}, "crop_upgrade_levels": {"WHEAT": 3}})
    assert data["available"] and len(data["crops"]) == 13
    wheat = data["crops"][0]
    assert (wheat["name"], wheat["count"], wheat["upgrade"]) == ("Wheat", 1000, 3) and 0 < wheat["milestone"] < wheat["milestone_max"]
    assert data["copper"] is None  # 读不到不写成 0


def test_bank_pages_are_newest_first():
    rows = [{"timestamp": 1_700_000_000_000 + i * 1000, "action": "DEPOSIT" if i % 2 else "WITHDRAW", "initiator_name": "§6Steve", "amount": 10} for i in range(30)]
    first, last = (extras.bank_ctx({"banking": {"balance": 5, "transactions": rows}}, p) for p in (1, 9))
    assert first["pages"] == 2 and last["page"] == 2 and first["records"][0]["time"] > last["records"][0]["time"]
    assert first["records"][0]["name"] == "Steve" and first["deposits"] == first["withdrawals"] == 150
    assert extras.bank_ctx({}, 1)["balance"] is None


# ---------- 徽章 ----------


def test_emblem_keeps_its_colour():
    assert fmt.emblem("FARMING_MASTER")["color"] == "gold" and fmt.emblem("FARMING_MASTER")["symbol"] == "✿"
    assert not fmt.emblem("NOT_AN_EMBLEM") and not fmt.emblem(None)


# ---------- 不公开的指令 ----------


async def test_coop_bank_is_not_advertised(temp_db):
    """使用者要求：/coopbankhistory 不出现在 /help、网站和其他指令的回复里，但可以用。"""
    routed = await registry.route_text("/coopbankhistory Steve p2")
    assert routed == {"kind": "pass", "command": "coopbankhistory"}
    listed = {str(t).lower() for c in await registry.get_commands() for t in (c["name"], *(c.get("aliases") or []))}
    assert "coopbankhistory" not in listed
    assert not [d["key"] for d in out.DEFS if "coopbankhistory" in d["default"] and not d["key"].startswith("coopbank.")]


# ---------- Fire Sale 和 Bingo ----------


async def test_firesale_batches_are_pushed_once(temp_db, monkeypatch):
    sales = [{"item_id": "A", "start": 1_800_000_000_000, "end": 1_800_100_000_000, "amount": 7500, "price": 1800}, {"item_id": "B", "start": 1_800_000_000_000, "end": 1_800_100_000_000, "amount": 1, "price": 2}, {"item_id": "C", "start": 1_900_000_000_000, "end": 1_900_100_000_000, "amount": 1, "price": 2}]

    async def fetch(path, params=None):
        return b"{}", {"sales": sales}

    async def name(item, default=None):
        return f"{item} Skin"

    monkeypatch.setattr(boards, "fetch_public", fetch)
    monkeypatch.setattr(boards.items, "item_name", name)
    found = await boards.fetch_firesales(force=True)
    assert [i.title for i in found] == ["C Skin", "A Skin、B Skin"]
    text = await render_update({"source": "firesale", "title": found[1].title, "category": "sale", "details": found[1].details}, "Fire Sale")
    assert "1,800 Gems，限量 7,500" in text
    assert "firesale" in {s["source"] for s in subs.sources_meta()}


def test_new_skins_get_a_readable_name():
    assert boards._guess_name("PET_SKIN_WOLF_TACTICAL_CANINE") == "Wolf Tactical Canine Pet Skin" and boards._guess_name("WOLFHOUND_TACTICAL") == "Wolfhound Tactical"


def test_bingo_tiers_and_player():
    board = {"id": 60, "name": "December 2026", "start": 1_796_101_200_000, "end": 1_796_706_000_000, "goals": [
        {"id": "a", "name": "Team", "lore": "§aAll", "tiers": [10, 20, 30], "progress": 25}, {"id": "b", "name": "Own", "lore": "Do §eit§7."}, {"id": "c", "name": "Other", "lore": "x"},
    ]}  # fmt: skip
    view = boards.bingo_view(board, {"completed_goals": ["b"], "points": 7}, datetime(2026, 12, 3, tzinfo=timezone.utc))
    assert (view["community"][0]["tier"], view["community"][0]["tiers"]) == (2, 3)
    assert [g["done"] for g in view["personal"]] == [True, False] and view["personal"][0]["about"] == "Do it." and view["ongoing"]


# ---------- Elite 的农业竞赛 ----------


async def test_elite_is_off_without_contact(temp_db, monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("没有填联系方式时不能请求")

    monkeypatch.setattr(settings, "elite_contact", "")
    monkeypatch.setattr(calendar._elite, "request", boom)
    assert await calendar._elite_schedule(530) == {}


async def test_elite_sends_the_contact(temp_db, monkeypatch):
    seen = []

    class Reply:
        content = b'{"status": "predicted", "contests": {"1798000000": ["Wheat", "Carrot", "Melon"]}}'

    async def request(client, method, url, headers=None, **_):
        seen.append((url, headers["User-Agent"]))
        return Reply()

    monkeypatch.setattr(settings, "elite_contact", "bot@example.com")
    monkeypatch.setattr(calendar, "http_manager", SimpleNamespace(client=None))
    monkeypatch.setattr(calendar._elite, "request", request)
    data = await calendar._elite_schedule(530)
    assert data[1798000000]["predicted"] and "Wheat" in data[1798000000]["crops"]
    assert all("/contests/at/" in url and "bot@example.com" in agent for url, agent in seen)


def test_elite_only_fills_gaps_and_is_credited():
    now = datetime(2026, 12, 28, tzinfo=timezone.utc)
    empty = calendar.contests_view(now, 1, calendar.Plan({}))
    starts = [round(calendar.sb.day_start(d).timestamp()) for d in range(int(calendar.sb.skyblock_now(now)["abs_day"]) - 1, int(calendar.sb.skyblock_now(now)["abs_day"]) + 12)]
    elite = {ts: {"crops": ["Wheat", "Carrot", "Melon"], "predicted": True} for ts in starts}
    official = {ts: ["Cactus", "Potato", "Pumpkin"] for ts in starts}
    filled, kept = calendar.contests_view(now, 1, calendar.Plan({}, None, elite)), calendar.contests_view(now, 1, calendar.Plan(official, None, elite))
    assert empty["link"] == "" and empty["unknown"] == len(empty["contests"])
    assert filled["link"] == calendar.ELITE_LINK and any(r["predicted"] for r in filled["contests"])
    assert kept["link"] == "" and not any(r["predicted"] for r in kept["contests"])


def test_samples_are_complete():
    """示例存档要覆盖每一种查询，后台预览才有内容。"""
    assert all(samples.EXTRAS[k]["groups"] for k in BUILDERS if "groups" in samples.EXTRAS[k])


@pytest.mark.parametrize(
    ("member", "text"),
    [
        ({"skill_tree": {"experience": {"mining": 3000}}}, "目前没有正在锻造的物品"),
        ({"forge": {"forge_processes": {"forge_1": {}}}}, "目前没有正在锻造的物品"),
        ({"mining_core": {"experience": 2999}}, "需要山心 2 级"),
        ({}, "玩家尚未解锁，或未开放 API"),
    ],
)
def test_empty_forge_says_why(member, text):
    ctx = {**out.sample_context("forge.result"), **extras.forge_ctx(member)}
    shown = out.render_default("forge.result", **ctx)
    assert text in shown and "/forgenotify" not in shown
    [note] = cards.build("forge.result", ctx).sections[0].blocks
    assert text in note.text


async def test_player_without_skyblock_is_shown_by_name(monkeypatch):
    from app.core.exceptions import APINotFoundError
    from app.services.minecraft import player as mc
    from app.services.skyblock import player

    async def nothing(*_a, **_k):
        return {"profiles": None}

    monkeypatch.setattr(player, "_fetch_json_cached", nothing)
    await mc._uuid_name_cache.set("c" * 32, "Kick")
    with pytest.raises(APINotFoundError, match="数据：Kick$"):
        await player.get_profiles("c" * 32)

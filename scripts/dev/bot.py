"""让机器人回复指令，走真实的流程（权限、指令改名、绑定、卡片），玩家数据是假的，不连 QQ 也不用密钥。

    python scripts/dev/bot.py                          # 跑一遍常用查询
    python scripts/dev/bot.py dungeon "nw p2"        # 指定指令，不用写斜线（Git Bash 会把斜线当成路径）
    python scripts/dev/bot.py --group --role owner mute "skill 文字"
    python scripts/dev/bot.py --qq 10001 adminstatus  # 10001 是超级管理员

卡片存到 logs/dev/bot/。假玩家叫 Steve，QQ 5 会先绑定好；有两个存档：Pomegranate 和 Mango（新号，用来看空资料）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time

from _env import OUT, setup

setup("bot")

from app.bot import core  # noqa: E402
from app.core.config.settings import settings  # noqa: E402
from app.core.exceptions import APINotFoundError  # noqa: E402
from app.core.http_client import http_manager  # noqa: E402
from app.database import init_db  # noqa: E402
from app.services import networth as nw  # noqa: E402
from app.services.hypixel import player as hp  # noqa: E402
from app.services.minecraft import player as mc  # noqa: E402
from app.services.output_system import samples  # noqa: E402
from app.services.skyblock import boards  # noqa: E402
from app.services.skyblock import player as sp  # noqa: E402
from tests.conftest import build_container_b64 as box  # noqa: E402

FOLDER = OUT / "bot"
FOLDER.mkdir(exist_ok=True)
U, V, W = "8f3a1c526d0e4b7a9c412e5f7a90b6d8", "ab" * 16, "cd" * 16  # W 已经退出合作存档
CATA = 569809640  # 地牢满级需要的经验


def member(k: float) -> dict:
    """一个后期玩家的存档，k 是经验和财产的倍数。"""
    low = CATA - 93e6 - 116.25e6 - 75e6
    skills = dict(COMBAT=387, MINING=200, FARMING=150, FISHING=41, ALCHEMY=70, TAMING=100, ENCHANTING=120, FORAGING=80, CARPENTRY=58, HUNTING=6)
    armor = [{"item_id": f"INFERNAL_CRIMSON_{x}", "stars": 10, "modifier": "ancient"} for x in ("BOOTS", "LEGGINGS", "CHESTPLATE")]
    return {
        "leveling": {"experience": 56430 * k, "completed_tasks": ["FAST_TRAVEL_END", "KILL_SUPERIOR_DRAGON", "ABIPHONE_alda"]},
        "currencies": {"coin_purse": 3.8e8 * k, "essence": {"WITHER": {"current": 1e6}}},
        "profile": {"bank_account": 1e9},
        "player_data": {
            "experience": {f"SKILL_{n}": x * 1e6 for n, x in skills.items()},
            "perks": {"heart_of_gold": 5, "cold_efficiency": 5, "unbridled_rage": 5, "toxophilite": 5, "diamond_in_the_rough": 3},
            "crafted_generators": [f"WHEAT_{i}" for i in range(1, 12)],
        },
        "slayer": {
            "slayer_bosses": {
                "zombie": {"xp": 1000755, "boss_kills_tier_3": 226, "boss_kills_tier_4": 474},
                "spider": {"xp": 1003505, "boss_kills_tier_4": 490},
                "blaze": {"xp": 402007, "boss_kills_tier_3": 657},
                "vampire": {"xp": 3170, "boss_kills_tier_4": 1},
            }
        },
        "dungeons": {
            "dungeon_types": {
                "catacombs": {"experience": CATA + 845e6 * k, "tier_completions": {"7": 291}, "fastest_time": {"7": 281619}},
                "master_catacombs": {"tier_completions": {"7": 2266, "6": 151}, "fastest_time_s_plus": {"7": 289164}, "best_score": {"7": 317}},
            },
            "player_classes": {
                "healer": {"experience": CATA + 127e6},
                "mage": {"experience": low + 1.16e6},
                "berserk": {"experience": low + 69e6},
                "archer": {"experience": CATA + 3e7},
                "tank": {"experience": low + 21e6},
            },
            "selected_dungeon_class": "archer",
            "secrets": 46838,
        },
        "nether_island_player_data": {"selected_faction": "mages", "mages_reputation": 12450, "barbarians_reputation": 3120, "kuudra_completed_tiers": {"none": 40, "infernal": 184}, "dojo": {"dojo_points_mob_kb": 1000}},
        "attributes": {"stacks": {"catacombs_graduate": 25, "mana_steal": 24}},
        "accessory_bag_storage": {"highest_magical_power": 2207, "selected_power": "bloody"},
        "pets_data": {"pets": [{"type": "GOLDEN_DRAGON", "tier": "LEGENDARY", "exp": 2.2e8, "active": True}, {"type": "BLACK_CAT", "tier": "LEGENDARY", "exp": 3e7}]},
        "inventory": {
            "inv_armor": {"data": box([*armor, {"item_id": "GOLDEN_NECRON_HEAD", "enchantments": {"hecatomb": 9}}])},
            "inv_contents": {"data": box([{"item_id": "HYPERION", "modifier": "heroic", "stars": 5}, {"item_id": "TERMINATOR", "stars": 7}, {"item_id": "BEDROCK"}])},
            "bag_contents": {"talisman_bag": {"data": box([{"item_id": "SCARF_GRIMOIRE"}, {"item_id": "BINGO_RELIC"}])}},
        },
    }


def merged(base: dict, extra: dict) -> dict:
    """两份存档合在一起，同一个字段以 base 为准。"""
    return {**extra, **{k: merged(v, extra[k]) if isinstance(v, dict) and isinstance(extra.get(k), dict) else v for k, v in base.items()}}


PROFILES = [
    {"profile_id": "p1", "cute_name": "Pomegranate", "selected": True, **samples.PROFILE, "members": {U: merged(member(1), samples.MEMBER), V: member(0.4), W: {**member(0.1), "profile": {"deletion_notice": {"timestamp": 1786665600000}}}}},
    {"profile_id": "p2", "cute_name": "Mango", "game_mode": "ironman", "members": {U: {"leveling": {"experience": 300}}}},
]
PRICES = {
    "HYPERION": 1.06e9, "TERMINATOR": 8e8, "SCARF_GRIMOIRE": 5e7, "BINGO_RELIC": 1.59e9, "BEDROCK": 3e9, "ESSENCE_WITHER": 3000,
    "LVL_1_LEGENDARY_GOLDEN_DRAGON": 6e8, "LVL_100_LEGENDARY_GOLDEN_DRAGON": 7e8, "LVL_200_LEGENDARY_GOLDEN_DRAGON": 1.1e9, "LVL_100_LEGENDARY_BLACK_CAT": 6e7,
    **{f"INFERNAL_CRIMSON_{x}": 5e8 for x in ("BOOTS", "LEGGINGS", "CHESTPLATE")},
}  # fmt: skip


async def name_to_uuid(name):
    if name.lower() != "steve":
        raise APINotFoundError(f"玩家不存在：{name}")
    return U


def fixed(value):
    async def call(*_, **__):
        return value

    return call


async def uuid_to_name(uuid):
    return {U: "Steve", V: "XiaoMai"}.get(uuid)


mc.name_to_uuid, mc.uuid_to_name = name_to_uuid, uuid_to_name
sp.get_profiles = nw.get_profiles = fixed(PROFILES)
sp.get_garden_raw = fixed(samples.GARDEN)
sp.get_bingo = fixed([{"key": 60, "completed_goals": ["3", "4", "6"], "points": 95}, {"key": 59, "completed_goals": [], "points": 1145}])


async def fetch_public(path: str, *_, **__) -> tuple[bytes, dict]:
    now = int(time.time() * 1000)
    if "firesales" in path:
        data = {"sales": [{"item_id": "WOLFHOUND_TACTICAL", "start": now - 86_400_000, "end": now + 86_400_000, "amount": 7500, "price": 1800}, {"item_id": "PET_SKIN_WOLF_TACTICAL_CANINE", "start": now + 86_400_000, "end": now + 5 * 86_400_000, "amount": 2500, "price": 950}]}
        return json.dumps(data).encode(), data
    data = {"id": 60, "name": "December 2026", "start": now - 86_400_000, "end": now + 5 * 86_400_000, "goals": [{"id": str(i), "name": n, "lore": a, **({"tiers": t, "progress": p} if t else {})} for i, (n, a, t, p) in enumerate(samples._GOALS)]}
    return json.dumps(data).encode(), data


boards.fetch_public = fetch_public
sp.get_donated_ids = fixed(["ABYSSAL", "HYPERION"])



def bedwars():
    """起床战争：总数和各个模式。"""
    total = {"wins": 1204, "losses": 811, "final_kills": 5930, "final_deaths": 702, "kills": 8412, "deaths": 7350, "beds_broken": 2480, "beds_lost": 930}
    data = {f"{k}_bedwars": v for k, v in total.items()}
    for mode, part in {"eight_one": 0.3, "eight_two": 0.25, "four_three": 0.1, "four_four": 0.3, "two_four": 0.03, "castle": 0.02, "eight_two_rush": 0.01, "four_four_lucky": 0.02}.items():
        data |= {f"{mode}_{k}_bedwars": int(v * part) for k, v in total.items()}
    ores = {f"{k}_resources_collected_bedwars": v for k, v in {"iron": 412880, "gold": 61204, "diamond": 9310, "emerald": 5127}.items()}
    return {**data, **ores, "Experience": 1273975, "games_played_bedwars": 2015, "coins": 182340, "slumber": {"tickets": 4120}}


STATS = {
    "Bedwars": bedwars(),
    "SkyWars": {"skywars_experience": 86400, "win_streak": 2, "wins": 610, "losses": 1920, "kills": 5210, "deaths": 1988, "assists": 402, "time_played": 512000, "coins": 1204000, "cosmetic_tokens": 6200, "souls": 88, "heads": 412, "opals": 3, "shard": 9000, "arrows_shot": 12004, "arrows_hit": 3300,
                "chests_opened": 21000, "enderpearls_thrown": 2100, "void_kills": 1800, "melee_kills": 2100, "bow_kills": 90, "wins_solo_normal": 120, "losses_solo_normal": 300, "kills_solo_normal": 800, "deaths_solo_normal": 310, "wins_team_insane": 300, "losses_team_insane": 700, "kills_team_insane": 2500, "deaths_team_insane": 800},
    "Duels": {"wins": 2310, "losses": 1405, "kills": 2455, "deaths": 1390, "best_overall_winstreak": 41, "rounds_played": 3800, "coins": 90000, "melee_hits": 80000, "melee_swings": 200000, **{f"{m}_{k}": 20 * i + n for i, m in enumerate(("classic_duel", "bow_duel", "sumo_duel", "boxing_duel", "combo_duel", "potion_duel", "op_duel", "uhc_duel", "uhc_four", "bridge_duel", "bridge_doubles", "bridge_four", "sw_duel", "sw_doubles", "blitz_duel", "spleef_duel", "parkour_eight"), 1) for k, n in (("wins", 9), ("losses", 4))}},
    "Arcade": {"coins": 300000, "wins_party": 41, "round_wins_party": 420, "total_stars_party": 5200, "wins_zombies": 3, "zombie_kills_zombies": 9120, "best_round_zombies": 30, "wins_mini_walls": 12, "kills_mini_walls": 90, "pixel_party": {"wins": 7, "games_played": 40}, "wins_hole_in_the_wall": 5, "hitw_record_f": 21},
    "MurderMystery": {"wins": 402, "games": 1120, "kills": 1377, "deaths": 640, "coins": 51000, "murderer_wins": 80, "detective_wins": 31, "quickest_murderer_win_time_seconds": 41, "wins_MURDER_CLASSIC": 300, "games_MURDER_CLASSIC": 900, "kills_MURDER_CLASSIC": 1000, "deaths_MURDER_CLASSIC": 500},
    "TNTGames": {"wins": 210, "coins": 40000, "wins_tntrun": 120, "deaths_tntrun": 300, "record_tntrun": 402, "wins_tntag": 30, "kills_tntag": 200, "wins_capture": 60, "kills_capture": 900, "deaths_capture": 700},
    "BuildBattle": {"wins": 88, "score": 6420, "games_played": 390, "coins": 20000, "total_votes": 3000, "wins_solo_normal": 50, "wins_guess_the_build": 38},
    "Pit": {"profile": {"xp": 260000, "cash": 12004.5, "renown": 40}, "pit_stats_ptl": {"kills": 4100, "deaths": 2900, "assists": 1200, "max_streak": 44, "playtime_minutes": 4200, "cash_earned": 900000}},
    "WoolGames": {"progression": {"experience": 91000}, "coins": 5400, "playtime": 88000, "wool_wars": {"stats": {"wins": 90, "games_played": 170, "kills": 800, "deaths": 600}}, "sheep_wars": {"stats": {"wins": 12, "losses": 20}}},
    "UHC": {"wins": 4, "kills": 120, "deaths": 60, "score": 330, "coins": 44000, "heads_eaten": 140},
}  # fmt: skip
hp.fetch_player = fixed({
    "networkExp": 57600000, "firstLogin": 1455448860000, "achievementPoints": 11240, "karma": 6812400, "userLanguage": "CHINESE_SIMPLIFIED", "rewardScore": 12, "rewardHighScore": 87, "totalRewards": 640, "giftingMeta": {"ranksGiven": 5}, "mostRecentGameType": "BEDWARS",
    "quests": {"a": {"completions": [1] * 1386}}, "challenges": {"all_time": {"BEDWARS__defensive": 742}}, "stats": STATS,
    "newPackageRank": "MVP_PLUS", "monthlyPackageRank": "SUPERSTAR", "rankPlusColor": "BLACK", "lastLogin": int((time.time() - 9000) * 1000), "lastLogout": int((time.time() - 7200) * 1000)})
GUILD = {
    "name": "Peach Garden", "tag": "PEACH", "exp": 161296000, "created": 1562188449000, "description": "SkyBlock 为主", "preferredGames": ["SKYBLOCK"], "guildExpByGameType": {"SKYBLOCK": 98400000, "BEDWARS": 31250000},
    "ranks": [{"name": "Officer", "tag": "OFF", "priority": 2}, {"name": "Member", "default": True, "priority": 1}], "achievements": {"EXPERIENCE_KINGS": 312450, "ONLINE_PLAYERS": 47, "WINNERS": 168},
    "members": [{"uuid": V if i == 1 else U if i == 0 else f"{i:032x}", "rank": "Guild Master" if i == 1 else "Officer" if i < 5 else "Member", "joined": 1684540800000 + i * 86400000, "expHistory": {f"2026-12-{d}": (i * d * 37) % 9000 for d in range(22, 29)}} for i in range(70)],
}
hp.fetch_guild = fixed(GUILD)
hp.fetch_session = fixed({"online": False})
settings.superusers = "10001"
settings.player_watch_enabled = settings.forge_watch_enabled = True  # 实验性功能默认关闭，这里打开才能试
nw.build_pricer = fixed(nw.PriceProvider({}, {}, {}, market_prices=PRICES))

sent: list[str] = []


def show(s: core.MessageSegment) -> str:
    if s.type == "text":
        return s.data["text"]
    if s.type == "at":
        return f"@{s.data['user']}"
    path = FOLDER / f"{len(list(FOLDER.glob('*.png'))) + 1:02}.png"
    path.write_bytes(s.data["data"])
    return f"[{'图片' if s.type == 'image' else '文件'} {path}，{len(s.data['data']) // 1024} KB]"


class FakeBot(core.Bot):
    async def _deliver(self, target_type, target_id, message, event):
        sent.append("".join(show(s) for s in message))
        return ""


async def say(text: str, qq: int, group: bool = False, role: str = "member") -> None:
    sent.clear()
    event = core.MessageEvent(str(qq), core.Message(text), group_id="777" if group else None, role=role, nickname="n")
    start = time.perf_counter()
    await core.handle(FakeBot(), event)
    print(f"\n>>> {text}  ({(time.perf_counter() - start) * 1000:.0f} ms)")
    print("\n".join(sent) or "（没有回复）")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("commands", nargs="*")
    parser.add_argument("--qq", type=int, default=5)
    parser.add_argument("--group", action="store_true", help="当作群消息")
    parser.add_argument("--role", default="member", choices=["member", "admin", "owner"], help="在群里的身份")
    args = parser.parse_args()
    for old in FOLDER.glob("*.png"):
        old.unlink()
    core.load_commands()
    await init_db()
    await http_manager.start()  # 能上网时会下载图标和头像，不能上网就显示文字方块
    await say("/bind steve", args.qq)
    everyday = ["/help", "/sb", "/skill", "/dungeon", "/slayer", "/pet", "/garden", "/exp", "/expguide", "/nw", "/nw p2", "/coop", "/hypixel", "/dungeon Mango", "/sb 文字"]
    for text in args.commands or everyday:
        await say(text if text.startswith("/") else f"/{text}", args.qq, args.group, args.role)
    await http_manager.close()


asyncio.run(main())

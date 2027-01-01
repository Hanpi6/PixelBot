"""Phase 23：小游戏指令独立登记，短简写不会误认其他文字。"""

from __future__ import annotations

from app.services.command_registry import DEFAULT_COMMANDS
from app.services.hypixel import stats
from test_phase12_fixes import say  # noqa: F401


def test_games_are_in_their_own_category():
    kept = {c["key"]: c for c in DEFAULT_COMMANDS if c["category"] == "hypixel"}
    assert set(kept) == {"hypixel", "counts", "guild", *(g["key"] for g in stats.games())}
    assert all(kept[g["key"]]["name"] == g["aliases"][0] for g in stats.games())


async def test_real_messages(say):  # noqa: F811
    assert "/sh 玩家名" in (await say("/sh"))[0]  # 没有绑定时的用法提示，写的是这条指令自己的名字
    assert await say("/shop") == [] and await say("/pitch") == []  # 不能当成 /sh op、/pit ch
    assert await say("/stats") == [] and await say("/stats bw Steve") == []


async def test_online_lists_every_game(say, monkeypatch):  # noqa: F811
    raw = {"playerCount": 900, "games": {
        **{g["type"]: {"players": 5} for g in stats.games() if g["type"] not in ("QUAKECRAFT", "ARENA")}, "SKYBLOCK": {"players": 500}, "NEW_GAME": {"players": 7},
        "LEGACY": {"players": 30, "modes": {"QUAKECRAFT": 9, "ARENA": 0}}, "LIMBO": {"players": 40},
    }}  # fmt: skip
    ctx = stats.counts_ctx(raw)
    games = {g["key"]: g for g in ctx["games"]}
    assert set(games) == {"SKYBLOCK", "NEW_GAME", *(g["type"] for g in stats.games())} and all(g["icon"] for g in games.values())
    assert (ctx["games"][0]["key"], games["QUAKECRAFT"]["players"], games["ARENA"]["players"], games["NEW_GAME"]["name"]) == ("SKYBLOCK", 9, 0, "New Game")
    assert [(p["key"], p["players"]) for p in ctx["places"]] == [("LIMBO", 40), ("LEGACY", 21)]

    async def fetch():
        return raw

    monkeypatch.setattr("app.services.hypixel.player.fetch_counts", fetch)
    text = (await say("/online 文字"))[0]
    assert all(g["name"] in text for g in ctx["games"] + ctx["places"])

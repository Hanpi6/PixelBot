"""用编出来的数据画出每个 Hypixel 小游戏的卡片，存到 logs/dev/games/。

    python scripts/dev/games.py            # 全部
    python scripts/dev/games.py warlords   # 只画一个，名字用 hypixel_games.json 的 key，可以写多个
"""

from __future__ import annotations

import sys

from _env import OUT, setup

setup("games")

from app.renderer import cards, sample  # noqa: E402
from app.services.hypixel import stats  # noqa: E402
from app.services.output_system.samples import game_raw  # noqa: E402

folder = OUT / "games"
folder.mkdir(exist_ok=True)
for game in stats.games():
    if not sys.argv[1:] or game["key"] in sys.argv[1:]:
        card, assets = sample.prepare(cards.build("stats.result", stats.game_ctx(game_raw(game), game["key"], "Steve")), {})
        path = folder / f"{game['key']}.png"
        path.write_bytes(cards.draw(card, assets))
        print(path)

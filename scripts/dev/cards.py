"""用示例数据画出卡片，存到 logs/dev/cards/。

    python scripts/dev/cards.py                    # 全部
    python scripts/dev/cards.py dungeon.result     # 只画一种，可以写多个
    python scripts/dev/cards.py --font minecraft
"""

from __future__ import annotations

import argparse

from _env import OUT, setup

setup("cards")

from app.renderer import cards, sample  # noqa: E402
from app.services import output_system as out  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("keys", nargs="*", choices=[[], *cards.CARDS], metavar="key", help="、".join(cards.CARDS))
parser.add_argument("--font", default=None)
args = parser.parse_args()
folder = OUT / "cards"
folder.mkdir(exist_ok=True)
for key in args.keys or cards.CARDS:
    card, assets = sample.prepare(cards.build(key, sample.context(key, out.sample_context(key))), {})
    path = folder / f"{key}.png"
    path.write_bytes(cards.draw(card, assets, args.font) if args.font else cards.draw(card, assets))
    print(path)

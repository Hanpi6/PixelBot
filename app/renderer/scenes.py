"""标题栏的背景：像素天空，右边画这一类查询的代表物。

所有图案共用一套颜色和同样大小的格子，看起来才是一个系列。图案都是自己画的，没有用别人的材质。
新增图案：在 `ART` 加一项，最多 18 格宽、13 格高，画的是「站在地面上」的样子；最下面留一行空的就会浮在空中。
小游戏的图案和 `gamedata/hypixel_games.json` 的 key 同名，没有图案的用城堡。
"""

from __future__ import annotations

import math
import random
from typing import Any

from PIL import Image, ImageDraw

from app.core.timeutil import now_local

PX = 14  # 一格的大小
MAX_COLS, MAX_ROWS = 18, 13

_SKIES = [  # (开始小时, 由上到下的天空颜色, 草, 树叶)
    (5, [(74, 84, 158), (140, 106, 178), (222, 136, 160), (250, 178, 132)], (106, 168, 84), (78, 140, 74)),
    (9, [(44, 98, 178), (62, 124, 200), (88, 152, 216), (122, 180, 228)], (112, 186, 84), (74, 150, 70)),
    (17, [(52, 48, 122), (112, 68, 146), (190, 88, 134), (232, 138, 102)], (96, 150, 78), (66, 120, 70)),
    (20, [(14, 16, 44), (22, 26, 66), (32, 40, 92), (46, 58, 118)], (62, 118, 88), (42, 92, 78)),
]
_COLORS = {  # 草 g 和树叶 l 跟着天空变，不写在这里
    "k": (34, 32, 46), "1": (66, 64, 80), "2": (92, 90, 108), "3": (138, 138, 158), "4": (190, 194, 210), "5": (242, 243, 250),  # 黑到白
    "R": (150, 40, 46), "r": (212, 66, 62), "o": (240, 138, 52), "Y": (206, 142, 40), "y": (255, 204, 84),  # 红、橙、金
    "E": (34, 104, 84), "e": (72, 170, 112), "a": (164, 228, 140), "C": (40, 142, 158), "c": (104, 222, 224),  # 绿、青
    "B": (44, 76, 168), "b": (84, 134, 230), "P": (106, 54, 150), "p": (170, 98, 214), "i": (255, 150, 182),  # 蓝、紫、粉
    "m": (70, 48, 38), "d": (122, 86, 62), "n": (164, 122, 78), "N": (196, 156, 104), "s": (222, 210, 154), "S": (194, 180, 124),  # 木、土、末地石
}  # fmt: skip
_GROUND = {  # 地面的两行颜色，没有写的用草地
    "skywars": "sS", "megawalls": "md", "tntgames": "sS", "quake": "32", "turbokart": "21", "vampirez": "21", "arena": "Rm", "copsandcrims": "32",
}  # fmt: skip

ART: dict[str, list[str]] = {
    "island": [
        "......lll.......",
        ".....lllll......",
        "....lllllll.....",
        ".....lllll......",
        ".......m........",
        ".......m........",
        "gggggggggggggggg",
        "dddddddddddddddd",
        ".ddd2ddddd2ddd..",
        "..22ddd2ddd22...",
        "...222dd22......",
        ".....2222.......",
        "......22........",
    ],
    "castle": [
        "..1yyy......1yyy..",
        "..1yy.......1yy...",
        "..1.........1.....",
        "3.3.3.....3.3.3...",
        "33333.....33333...",
        "33y33.3.3.33y33...",
        "333333333333333...",
        "33333kmmmk33333...",
        "33y33kmmmk33y33...",
        "33333kmmmk33333...",
    ],
    "minecraft": [
        "......gg......",
        "....gggggg....",
        "..gggggggggg..",
        "gggggggggggggg",
        "nngggggggggggd",
        "nnnngggggggddd",
        "ndnnnnggggdddd",
        "nnnnnnndddddmd",
        "nnndnnnddmdddd",
        "..nnndnddddm..",
        "....nnnddd....",
        "......nd......",
        "..............",
    ],
    "bedwars": [
        "NN................",
        "NN................",
        "NN55555rrrrrrrrr..",
        "NN55555rrrrrrrrrNN",
        "NN55555rrrrrrrrrNN",
        "NN44444RRRRRRRRRNN",
        "NN44444RRRRRRRRRNN",
        "nnnnnnnnnnnnnnnnnn",
        "nn..............nn",
        "nn..............nn",
    ],
    "skywars": [
        "....EEEEE....",
        "..EEeeeeeEE..",
        ".EeeaaaaaeeE.",
        ".EeaaakaaaeE.",
        "EeaaakkkaaaeE",
        "EeaaakkkaaaeE",
        "EeaaakkkaaaeE",
        ".EeaaakaaaeE.",
        ".EeeaaaaaeeE.",
        "..EEeeeeeEE..",
        "....EEEEE....",
        ".............",
    ],
    "duels": [
        "cc.........cc",
        "cCc.......cCc",
        ".cCc.....cCc.",
        "..cCc...cCc..",
        "...cCc.cCc...",
        "....cCcCc....",
        ".....cCc.....",
        "k...cCcCc...k",
        "kk.cCc.cCc.kk",
        ".kkCc...cCkk.",
        "..kk.....kk..",
        ".nnkk...kknn.",
        "nn.........nn",
    ],
    "murdermystery": [
        "4nnn........",
        "4..nnn......",
        "4....nn.....",
        "4.....nn....",
        "4......n..3.",
        "rmmmmmmmmm33",
        "4......n..3.",
        "4.....nn....",
        "4....nn.....",
        "4..nnn......",
        "4nnn........",
    ],
    "tntgames": [
        "........yo....",
        ".......1......",
        "rrRrrrRrrrRrrr",
        "rrRrrrRrrrRrrr",
        "55555555555555",
        "5kkk5k55k5kkk5",
        "55k55kk5k55k55",
        "55k55k5kk55k55",
        "55k55k55k55k55",
        "55555555555555",
        "rrRrrrRrrrRrrr",
        "rrRrrrRrrrRrrr",
    ],
    "arcade": [
        "eeeeeeeeeeee",
        "eaaaaaaaaaae",
        "eaaaaaaaaaae",
        "eaakkaakkaae",
        "eaakkaakkaae",
        "eaaaaaaaaaae",
        "eaaaaaakaaae",
        "eaaaaaaaaaae",
        "eaaaaaaaaaae",
        "eeeeeeeeeeee",
    ],
    "buildbattle": [
        "NnNNnNNnNNnN",
        "nNNnNNnNNnNN",
        "mmmmmmmmmmmm",
        "n444nnnn44nn",
        "n444nnnn44nn",
        "nnmnnnnn43nn",
        "nnmnnnnn44nn",
        "nnmnnnnn43nn",
        "nnmnnnnnmmnn",
        "nnnnnnnnnnnn",
        "mmmmmmmmmmmm",
    ],
    "uhc": [
        "......mm.....",
        ".....mmll....",
        ".....m.ll....",
        "..yyyymyyyy..",
        ".yyyyyyyyyyy.",
        "yy55yyyyyyyyY",
        "y55yyyyyyyyyY",
        "y5yyyyyyyyyyY",
        "yyyyyyyyyyyYY",
        "yyyyyyyyyyyYY",
        ".yyyyyyyyyYY.",
        "..YYYYYYYYY..",
    ],
    "pit": [
        ".......cc.........",
        "......cCc.........",
        "......cCc.........",
        "ggg...cCc......ggg",
        "ddd...cCc......ddd",
        "dddg..cCc.....gddd",
        "dddd.kkkkk....dddd",
        "ddddg..n.....gdddd",
        "ddddd..n.....ddddd",
        "dddddddddddddddddd",
    ],
    "megawalls": [
        "......222222......",
        "......111111......",
        "2222..155155..2222",
        "1111..111111..1111",
        "5115..145541..5115",
        "1441..111111..1441",
        "1111....11....1111",
        "..11....11....11..",
        "..22222222222222..",
        ".......2112.......",
        ".....22211222.....",
        ".......2112.......",
        "........11........",
    ],
    "woolgames": [
        "..........nnnn..",
        ".5555555555nnnnn",
        "55555555555nn5kn",
        "55555555555nnnnn",
        "45555555555nnii.",
        "4555555555554...",
        "4455555555544...",
        ".44444444444....",
        "..nn......nn....",
        "..nn......nn....",
        "..mm......mm....",
    ],
    "blitz": [
        "......yyyyy.",
        ".....yyyyY..",
        "....yyyyY...",
        "...yyyyY....",
        "..yyyyyyyyy.",
        ".yyyyyyyyY..",
        "....yyyyY...",
        "...yyyyY....",
        "...yyyY.....",
        "..yyyY......",
        "..yyY.......",
        ".yY.........",
    ],
    "copsandcrims": [
        "......bb......",
        "bb..bbbbbb..bb",
        "bbbbbbbbbbbbbB",
        "bbbbbbyybbbbbB",
        "bbbbbbyybbbbbB",
        "bbbyyyyyyyybbB",
        "bbbbyyyyyybbbB",
        "bbbbyyyyyybbbB",
        ".bbbyybbyybbB.",
        ".bbbbbbbbbbbB.",
        "..bbbbbbbbBB..",
        "....bbbbBB....",
        "......BB......",
    ],
    "smash": [
        "......5......",
        "......5......",
        ".....554.....",
        ".4...554...4.",
        "..555555554..",
        "...555y554...",
        "55555yyy55444",
        "...555y554...",
        "..555555554..",
        ".4...554...4.",
        ".....554.....",
        "......4......",
        "......4......",
    ],
    "speeduhc": [
        "...cccccc....",
        "..cCCCCCcc...",
        "...ccccCCcnn.",
        ".......cCnnn.",
        ".......nncCc.",
        "......nn.cCc.",
        ".....nn..cCc.",
        "....nn...cCc.",
        "...nn....cCc.",
        "..nn.....cCc.",
        ".nn.......c..",
        "nn...........",
    ],
    "warlords": [
        "...44...nn...44...",
        "..445...nn...544..",
        ".44c5...nn...5c44.",
        "44cc5444nn4445cc44",
        "4ccc5444nn4445ccc4",
        "4ccc5444nn4445ccc4",
        "44cc5444nn4445cc44",
        ".44c5...nn...5c44.",
        "..445...nn...544..",
        "...44...nn...44...",
        "........mm........",
        "........nn........",
        "........mm........",
    ],
    "quake": [
        ".....r......",
        "....rrr.....",
        "...rrrrr....",
        "...55555....",
        "...5bb55....",
        "...5bb55....",
        "...55555....",
        "..R55555R...",
        ".RR55555RR..",
        ".RR.111.RR..",
        ".....y......",
        "....yoy.....",
        ".....o......",
    ],
    "paintball": [
        "....r.....b...",
        ".rr...rr.....b",
        "...rrrrrr..bb.",
        "..rrrrrrrrbbbb",
        ".rrr5rrrrrbbbb",
        ".rr5rrrrrryybb",
        "..rrrrrrryyyy.",
        "r..rrrrrryyyyy",
        "....rrrr.yyyy.",
        ".r....r...yy..",
        "....r.......y.",
        "..............",
    ],
    "walls": [
        "RRR4RRRRR4RRRRR4RR",
        "rrr4rrrrr4rrrrr4rr",
        "444444444444444444",
        "R4RRRRR4RRRRR4RRRR",
        "r4rrrrr4rrrrr4rrrr",
        "444444444444444444",
        "RRR4RRRRR4RRRRR4RR",
        "rrr4rrrrr4rrrrr4rr",
        "444444444444444444",
        "R4RRRRR4RRRRR4RRRR",
        "r4rrrrr4rrrrr4rrrr",
    ],
    "arena": [
        ".....r......",
        ".....rr.....",
        "....rrr..r..",
        "..r.rror.rr.",
        "..rrroorrrr.",
        ".rrroooorrr.",
        ".rrooyooorrr",
        "rrooyyyooorr",
        "rrooyyyyoorr",
        "rroyy5yyyorr",
        ".royy55yyor.",
        "..royy5yor..",
    ],
    "turbokart": [
        ".......nnn........",
        ".......nkn........",
        "1......bbb..1.....",
        "11....bbbbb1......",
        "rrrr..bbbbbrrr....",
        "rrrrrrrrrrrrrrrrr.",
        "RyyRRRRRRRRRRRyyrr",
        ".1111RRRRRRR1111RR",
        "114411.....114411.",
        "114411.....114411.",
        ".1111.......1111..",
    ],
    "vampirez": [
        "1................1",
        "11.....1..1.....11",
        "111....1111....111",
        "2111..111111..1112",
        "21111.1r11r1.11112",
        "211111111111111112",
        "212111115511111212",
        "2.2.11.1111.11.2.2",
        "2...1..1111..1...2",
        "........11........",
        "..................",
        "..................",
    ],
    "skyclash": [
        ".....55555555.",
        ".....5PPPPPP5.",
        "5555555PPPPP5.",
        "5bbbbbb5PPPP5.",
        "5bbyybb5PPPP5.",
        "5byyyyb5PyPP5.",
        "5byyyyb5yyyP5.",
        "5bbyybb5PyPP5.",
        "5bbyybb5PPPP5.",
        "5bbbbbb5PPPP5.",
        "5bbbbbb5PPPP5.",
        "555555555555..",
    ],
    "crazywalls": [
        "ppp4..............",
        "ppp4yyyyy...aa4...",
        "44444444444.444444",
        "a4bbbbb4ooooo4pppp",
        "a4bbbbb4ooooo4pppp",
        "444444444444444444",
        "ooo4rrrrr4aaaaa4bb",
        "ooo4rrrrr4aaaaa4bb",
        "444444444444444444",
        "b4yyyyy4ppppp4rrrr",
        "b4yyyyy4ppppp4rrrr",
    ],
}


def _shade(color: tuple[int, ...], row: int, col: int) -> tuple[int, ...]:
    """每隔几格暗一点，像方块的纹理。"""
    return tuple(max(0, v - 14) for v in color) if (row * 7 + col * 13) % 5 == 0 else color


def _cell(d: ImageDraw.ImageDraw, x: int, y: int, color: Any) -> None:
    d.rectangle((x, y, x + PX - 1, y + PX - 1), fill=color)


def draw(img: Image.Image, seed: str, art: str = "island") -> None:
    """把背景画满整张图。天空的颜色跟着后台设置的时区变化。空岛浮在天上，其他图案站在地面上。"""
    (w, h), hour = img.size, now_local().hour
    _, sky, grass, leaf = [s for s in _SKIES if s[0] <= hour][-1] if hour >= 5 else _SKIES[-1]
    colors = {**_COLORS, "g": grass, "l": leaf}
    d, rng = ImageDraw.Draw(img), random.Random(seed)
    band = math.ceil(h / PX / len(sky))
    for row in range(math.ceil(h / PX)):
        i = min(row // band, len(sky) - 1)
        for col in range(w // PX + 1):
            edge = row % band == band - 1 and i + 1 < len(sky) and (col + row) % 2  # 棋盘状过渡
            _cell(d, col * PX, row * PX, sky[i + 1 if edge else i])
    if sky is _SKIES[-1][1]:
        for _ in range(70):
            sx, sy = rng.randrange(w // PX) * PX, rng.randrange(h // PX - 3) * PX
            if sx > w - 320 or not 28 < sy < 190:  # 不画在标题文字后面
                d.rectangle((sx, sy, sx + 6, sy + 6), fill=(214, 220, 255))
    else:
        tint = tuple(round(v + (255 - v) * 0.2) for v in sky[2])
        for _ in range(3):
            cx, cy = rng.randrange(52, w // PX - 12) * PX, rng.randrange(1, h // PX - 5) * PX
            d.rectangle((cx, cy + PX, cx + 11 * PX, cy + 2 * PX - 1), fill=tint)
            d.rectangle((cx + 2 * PX, cy, cx + 8 * PX, cy + PX - 1), fill=tint)
    art = art if art in ART else "castle"
    rows = ART[art]
    ox = w - (MAX_COLS * PX + len(rows[0]) * PX) // 2 - 20  # 每个图案的中线都在同一个位置
    if art == "island":
        oy = h - len(rows) * PX - 16
    else:
        oy = h - (len(rows) + 2) * PX
        for r, key in enumerate(_GROUND.get(art, "gd")):
            for col in range(w // PX + 1):
                _cell(d, col * PX, h - (2 - r) * PX, _shade(colors[key], r, col))
    for r, row in enumerate(rows):
        for c, key in enumerate(row):
            if key != ".":
                _cell(d, ox + c * PX, oy + r * PX, _shade(colors[key], r, c))

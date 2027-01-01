"""把 Minecraft 资源包里的贴图字体转成 TTF，并裁剪 Unifont 中文字体。

只在更换字体时才需要运行，机器人运行时用不到。需要先安装 fonttools：pip install fonttools
    python scripts/build_fonts.py ascii  资源包.zip      app/renderer/fonts/字体名.ttf    --name "字体名"
    python scripts/build_fonts.py subset unifont.otf    app/renderer/fonts/MinecraftCN.otf
    python scripts/build_fonts.py hex    unifont_all.hex app/renderer/fonts/CardSymbol.ttf --name "Card Symbol"

ascii：读取资源包的 textures/font/ascii.png（16×16 格，编码顺序见 CHARSET）和旁边的 ascii.properties（字宽）。
hex：从 Unifont 的 .hex 文件取出 SkyBlock 等级徽章（app/gamedata/emblems.json）、ዞ 和物品说明符号的点阵。
subset：保留 GB2312、Big5 和常用符号，简体和繁体都能显示。
"""

from __future__ import annotations

import argparse
import io
import json
import re
import zipfile
from pathlib import Path

from fontTools import subset
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from PIL import Image

# 原版 ascii.png 每一格对应的字符；空格表示这一格不使用
CHARSET = (
    " ☺☻♥♦♣♠•◘○◙♂♀♪♫☼►◄↕‼¶§▬↨↑↓→←∟↔▲▼"
    + "".join(chr(c) for c in range(32, 127))
    + "⌂ÇüéâäàåçêëèïîìÄÅÉæÆôöòûùÿÖÜø£Ø×ƒáíóúñÑªº¿®¬½¼¡«»░▒▓│┤╡╢╖╕╣║╗╝╜╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀"
    + "αβΓπΣσμτΦΘΩδ∞∅∈∩≡±≥≤⌠⌡÷≈°∙·√ⁿ²■ "
)
EMBLEMS = "ዞ" + "".join(symbol for symbol, _, _ in json.loads((Path(__file__).resolve().parents[1] / "app/gamedata/emblems.json").read_text(encoding="utf-8"))["emblems"].values())
LORE = "ʬѪଓൠථ༕࿉ᛤᝐ᠅⁍™⋗⎋⏣⒥ⓐⓩ⓪⓵▚♲⚐⚑⚒⚕⚘⚶⛏⛨⦾⧫⫽⬡⬢⬥⬧ꕤꕥꕮꨃ𐓏"  # 物品说明里会出现、其他字体没有的符号
GRID = 8  # 原版字体每格 8×8 像素，基线在第 7 行下面


def outline(bits: list[list[bool]]) -> list[list[tuple[int, int]]]:
    """沿着像素边缘描出轮廓。外圈顺时针、内圈逆时针，正好是 TrueType 的规则。"""
    h, w = len(bits), len(bits[0])
    on = lambda x, y: 0 <= x < w and 0 <= y < h and bits[y][x]  # noqa: E731
    nexts: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for y in range(h):
        for x in range(w):
            if bits[y][x]:
                for a, b, free in (
                    ((x, y), (x + 1, y), not on(x, y - 1)), ((x + 1, y), (x + 1, y + 1), not on(x + 1, y)),
                    ((x + 1, y + 1), (x, y + 1), not on(x, y + 1)), ((x, y + 1), (x, y), not on(x - 1, y)),
                ):  # fmt: skip
                    if free:
                        nexts.setdefault(a, []).append(b)
    loops = []
    while nexts:
        start = next(iter(nexts))
        loop, cur, prev = [start], start, None
        while True:
            options = nexts[cur]
            if len(options) > 1 and prev:  # 两个像素只有一角相接：总是右转，让它们分成两圈
                dx, dy = cur[0] - prev[0], cur[1] - prev[1]
                options.sort(key=lambda p: (p[0] - cur[0], p[1] - cur[1]) != (-dy, dx))
            nxt = options.pop(0)
            if not options:
                del nexts[cur]
            prev, cur = cur, nxt
            if cur == start:
                break
            loop.append(cur)
        loops.append(loop)
    return loops


def simplify(loop: list[tuple[int, int]], tolerance: float) -> list[tuple[int, int]]:
    """去掉多余的点。容差小于一个像素，斜线会变直，直角不受影响。"""
    n = len(loop)
    corners = [p for i, p in enumerate(loop) if (p[0] - loop[i - 1][0]) * (loop[(i + 1) % n][1] - p[1]) != (p[1] - loop[i - 1][1]) * (loop[(i + 1) % n][0] - p[0])]

    def reduce(pts: list[tuple[int, int]]) -> list[tuple[int, int]]:
        (ax, ay), (bx, by) = pts[0], pts[-1]
        length = ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5 or 1
        far, at = max(((abs((bx - ax) * (ay - y) - (ax - x) * (by - ay)) / length, i) for i, (x, y) in enumerate(pts[1:-1], 1)), default=(0, 0))
        return [pts[0], pts[-1]] if far <= tolerance else reduce(pts[: at + 1])[:-1] + reduce(pts[at:])

    first = min(range(len(corners)), key=lambda i: (corners[i][0] + corners[i][1], corners[i]))
    ring = corners[first:] + corners[:first]
    far = max(range(len(ring)), key=lambda i: (ring[i][0] - ring[0][0]) ** 2 + (ring[i][1] - ring[0][1]) ** 2)
    return reduce(ring[: far + 1])[:-1] + reduce([*ring[far:], ring[0]])[:-1]


def build_ascii(pack: str, target: str, name: str) -> None:
    with zipfile.ZipFile(pack) as z:
        path = next(n for n in z.namelist() if n.endswith("textures/font/ascii.png"))
        sheet = Image.open(io.BytesIO(z.read(path))).convert("RGBA").getchannel("A")
        props = path[:-3] + "properties"
        text = z.read(props).decode("utf-8", "ignore") if props in z.namelist() else ""
    widths = {int(a): float(b) for a, b in re.findall(r"width\.(\d+)=([\d.]+)", text)}
    cell = sheet.width // 16
    unit, upm = 1024 // cell, 1024
    glyphs = {".notdef": TTGlyphPen(None).glyph()}
    metrics, cmap = {".notdef": (upm // 2, 0)}, {}
    for code, ch in enumerate(CHARSET):
        if ch == " " and code != 32:
            continue
        box = sheet.crop((code % 16 * cell, code // 16 * cell, code % 16 * cell + cell, code // 16 * cell + cell))
        data = box.load()
        bits = [[data[x, y] > 127 for x in range(cell)] for y in range(cell)]
        right = max((x + 1 for row in bits for x, v in enumerate(row) if v), default=0)
        advance = 4 if ch == " " else widths.get(code) or -(-right * GRID // cell) + 1
        pen = TTGlyphPen(None)
        for loop in outline(bits):
            pts = simplify(loop, cell / GRID / 8)
            if len(pts) >= 3:
                pen.moveTo((pts[0][0] * unit, (cell * 7 // GRID - pts[0][1]) * unit))
                for x, y in pts[1:]:
                    pen.lineTo((x * unit, (cell * 7 // GRID - y) * unit))
                pen.closePath()
        glyph = f"uni{ord(ch):04X}"
        glyphs[glyph], cmap[ord(ch)] = pen.glyph(), glyph
        metrics[glyph] = (round(advance * upm / GRID), 0)
    save_ttf(glyphs, metrics, cmap, upm, target, name)


def save_ttf(glyphs: dict, metrics: dict, cmap: dict[int, str], upm: int, target: str, name: str) -> None:
    fb = FontBuilder(upm, isTTF=True)
    fb.setupGlyphOrder(list(glyphs))
    fb.setupCharacterMap(cmap)
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics({g: (a, fb.font["glyf"][g].xMin if getattr(fb.font["glyf"][g], "numberOfContours", 0) else 0) for g, (a, _) in metrics.items()})
    fb.setupHorizontalHeader(ascent=upm * 7 // 8, descent=-upm // 8)
    fb.setupNameTable({"familyName": name, "styleName": "Regular", "fullName": name, "psName": re.sub(r"\W", "", name)})
    fb.setupOS2(sTypoAscender=upm * 7 // 8, sTypoDescender=-upm // 8, usWinAscent=upm, usWinDescent=upm // 8)
    fb.setupPost()
    fb.save(target)
    print(f"{target}: {len(cmap)} 个字符")


def build_hex(source: str, target: str, name: str) -> None:
    """Unifont 的点阵：每行一个字，例如 12DE:0000…。每个字 8×16 或 16×16，基线在第 14 行下面。只取 EMBLEMS 和 LORE 里的字。"""
    upm, unit = 1024, 64
    glyphs, metrics, cmap = {".notdef": TTGlyphPen(None).glyph()}, {".notdef": (upm // 2, 0)}, {}
    wanted = {ord(c) for c in EMBLEMS + LORE}
    with open(source, encoding="ascii") as f:
        lines = [ln.strip().partition(":") for ln in f]
    for code, _, rows in lines:
        if int(code, 16) not in wanted:
            continue
        n = len(rows) // 16
        bits = [[c == "1" for c in f"{int(rows[i : i + n], 16):0{n * 4}b}"] for i in range(0, len(rows), n)]
        left = min(x for row in bits for x, v in enumerate(row) if v)
        right = max(x + 1 for row in bits for x, v in enumerate(row) if v)
        pen = TTGlyphPen(None)
        for loop in outline([row[left:] for row in bits]):
            pts = simplify(loop, 0)
            pen.moveTo((pts[0][0] * unit, (14 - pts[0][1]) * unit))
            for x, y in pts[1:]:
                pen.lineTo((x * unit, (14 - y) * unit))
            pen.closePath()
        glyph = f"uni{code}"
        glyphs[glyph], cmap[int(code, 16)], metrics[glyph] = pen.glyph(), glyph, ((right - left + 2) * unit, 0)
    if missing := wanted - set(cmap):
        raise SystemExit(f"来源没有这些字：{''.join(map(chr, missing))}")
    save_ttf(glyphs, metrics, cmap, upm, target, name)


def build_subset(source: str, target: str) -> None:
    wanted = {*range(0x20, 0x7F), *range(0xA0, 0x100), *range(0x2010, 0x2040), *range(0x2190, 0x2200), *range(0x25A0, 0x2670), *range(0x2700, 0x27C0), *range(0x3000, 0x3030), *range(0xFF00, 0xFFF0)}
    for codec, rows in (("gb2312", range(0xA1, 0xF8)), ("big5", range(0xA1, 0xFA))):
        for hi in rows:
            for lo in range(0x40, 0xFF):
                try:
                    wanted.add(ord(bytes((hi, lo)).decode(codec)))
                except (UnicodeDecodeError, TypeError):
                    pass
    font = TTFont(source)
    options = subset.Options(layout_features=[], name_IDs=["*"], notdef_outline=True, hinting=False, desubroutinize=False)
    tool = subset.Subsetter(options)
    tool.populate(unicodes=wanted)
    tool.subset(font)
    font.save(target)
    print(f"{target}: {len(font.getBestCmap())} 个字符")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", choices=["ascii", "subset", "hex"])
    ap.add_argument("source")
    ap.add_argument("target")
    ap.add_argument("--name", default="Pack Font")
    a = ap.parse_args()
    {"ascii": build_ascii, "hex": build_hex}[a.kind](a.source, a.target, a.name) if a.kind != "subset" else build_subset(a.source, a.target)

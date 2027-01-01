"""卡片引擎：把「标题 + 若干面板」画成一张 PNG。

写新卡片时只需要组合下面的内容块，高度、换行、分栏和对齐由这里处理：
    Hero 大数字 · Stats 数据格 · Bars 进度条 · Rows 列表（可带物品图标）· Table 表格 · Chart 走势图
    Pairs 两栏 · Terms 名称和说明 · Note 说明 · Chips 小标签 · Meter 单条进度 · Icons 图标排 · Members 成员 · Picture 像素画
    Tiles 说明格子 · Facts 资料格子 · Timeline 时间轴 · Person 一个人物 · Candidates 候选人 · Lore 物品说明
    Tree 天赋树 · Month 月历 · Contests 农业竞赛 · Trophies 奖杯 · Slots 紧凑的小格子
每个内容块实现 measure(宽度) -> 高度 和 draw(画笔, x, y, 宽度)。

图标、头像、称号由 assets.py 在画之前读好；内容块里只写物品 ID（icon）或玩家 UUID（uuid），读不到时会画一个带字的方块。
手机 QQ 里不点开也要能看清，所以字号不要小于 S。
"""

from __future__ import annotations

import io
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import groupby, product
from typing import Any

from PIL import Image, ImageChops, ImageDraw

from app.core.timeutil import fmt_time, from_ms, now_local, zone, zone_name
from app.gamedata import color as mc_color
from app.gamedata import level_color, load
from app.renderer import scenes, theme
from app.renderer.theme import clean, face

W, PAD, GAP, INSET = 1400, 40, 24, 34
S, M, L = 28, 34, 42  # 小字 / 正文 / 小标题

BG = (17, 19, 37)
PANEL = (28, 32, 59)
EDGE = (41, 47, 82)
TILE = (38, 43, 76)
TRACK = (47, 53, 91)
LINE = (44, 50, 86)
GRID = (36, 41, 72)  # 走势图的竖线
INK = (16, 17, 34)
TEXT = (244, 243, 255)
MUTED = (160, 167, 208)
GOLD = (255, 190, 66)
XP = (126, 224, 92)
RED = (255, 107, 107)
AQUA = (94, 214, 224)
PINK = (255, 122, 200)
# 颜色沿用游戏里的稀有度，玩家一眼就能认出来
RARITY = {
    "common": (226, 226, 238), "uncommon": (98, 224, 98), "rare": (112, 138, 255), "epic": (201, 104, 240), "legendary": (255, 182, 46),
    "mythic": (255, 122, 232), "divine": (94, 226, 240), "special": (255, 107, 107), "very_special": (255, 107, 107), "ultimate": (255, 80, 80),
}  # fmt: skip
STATUS = {"online": ((92, 220, 110), "在线"), "offline": ((255, 92, 92), "离线"), "unknown": ((150, 156, 186), "状态未知")}


def mix(a: Any, b: Any, t: float) -> tuple[int, int, int]:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))  # type: ignore[return-value]


def _light(c: Any) -> float:
    return 0.3 * c[0] + 0.59 * c[1] + 0.11 * c[2]


def legible(c: Any) -> Any:
    """游戏里的深色（黑、深蓝、深红）放在深色背景上会看不见，调亮一些。"""
    return mix(c, (255, 255, 255), min(0.55, (90 - _light(c)) / 160)) if _light(c) < 90 else c


# ---------- 文字 ----------
def fit(text: str, f: Any, limit: int) -> str:
    """超出宽度时截断并加省略号。"""
    if f.length(text) <= limit:
        return text
    while text and f.length(text + "…") > limit:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(text: str, f: Any, limit: int, max_lines: int = 99) -> list[str]:
    rows: list[list[str]] = [[]]
    for word in _words(text):
        while f.length(word) > limit and len(word) > 1:  # 一整行都放不下的长编号断开写，有连字号时断在连字号后面
            n = next((i for i in range(len(word) - 1, 0, -1) if f.length(word[:i]) <= limit), 1)
            n = word.rfind("-", 0, n) + 1 or n
            rows += [[word[:n]], []]
            word = word[n:]
        if rows[-1] and f.length("".join(rows[-1]) + word) > limit:
            rows.append([word.lstrip()])
        else:
            rows[-1].append(word)
    while len(rows) > 1 and len("".join(rows[-1]).strip()) <= 3 and len(rows[-2]) > 1 and f.length(rows[-2][-1] + "".join(rows[-1])) <= limit:
        rows[-1].insert(0, rows[-2].pop())  # 最后一行只剩一两个字时，从上一行带一些下来
    lines = [ln for ln in ("".join(r).strip() for r in rows) if ln]
    if len(lines) > max_lines:
        lines = [*lines[: max_lines - 1], fit(" ".join(lines[max_lines - 1 :]), f, limit)]
    return lines


def _words(text: str) -> list[str]:
    """中文逐字换行，英文按单词换行；标点跟在前一个字后面。"""
    out: list[str] = []
    for ch in text:
        glue = out and (ch in "，。、；：！？）」》%,.:;!?)" or (ch.isascii() and ch != " " and out[-1][-1].isascii() and out[-1][-1] != " "))
        if glue:
            out[-1] += ch
        else:
            out.append(ch)
    return out


@lru_cache(maxsize=48)  # 大面板一张就有几 MB
def _mask(w: int, h: int, r: int) -> Image.Image:
    """边缘平滑的圆角矩形。"""
    r = min(r, w // 2, h // 2)
    mask = Image.new("L", (w, h), 255)
    if r > 0:
        q = Image.new("L", (r * 4, r * 4), 0)
        ImageDraw.Draw(q).ellipse((0, 0, r * 8 - 1, r * 8 - 1), fill=255)
        q = q.resize((r, r), Image.Resampling.BOX)
        for i, at in enumerate(((0, 0), (0, h - r), (w - r, h - r), (w - r, 0))):
            mask.paste(q.rotate(90 * i), at)
    return mask


@lru_cache(maxsize=8)
def _star(size: int) -> Image.Image:
    big = size * 4
    img = Image.new("L", (big, big), 0)
    pts = [(big / 2 + math.sin(i * math.pi / 5) * big * (0.49 if i % 2 == 0 else 0.22), big * 0.53 - math.cos(i * math.pi / 5) * big * (0.49 if i % 2 == 0 else 0.22)) for i in range(10)]
    ImageDraw.Draw(img).polygon(pts, fill=255)
    return img.resize((size, size), Image.Resampling.BOX)


@dataclass
class Assets:
    """画之前读好的图片。icons：{物品 ID: 图}；heads：{UUID: 头像}；who：标题里的玩家信息（见 hypixel.identity）。"""

    icons: dict[str, Image.Image] = field(default_factory=dict)
    heads: dict[str, Image.Image] = field(default_factory=dict)
    who: dict[str, Any] = field(default_factory=dict)


class Pen:
    def __init__(self, img: Image.Image, assets: Assets | None = None) -> None:
        self.img, self.d, self.assets = img, ImageDraw.Draw(img), assets or Assets()

    def text(self, x: int, y: int, text: str, f: Any, fill: Any = TEXT, *, right: bool = False, shadow: Any = None) -> int:
        """y 是文字行框的顶部；right=True 时 x 是右边界。返回文字宽度。"""
        w = f.length(text)
        x -= w if right else 0
        base = y + round(f.size * 0.98)
        if shadow:
            off = max(2, f.size // 14)
            f.draw(self.d, x + off, base + off, text, shadow)
        f.draw(self.d, x, base, text, fill)
        return w

    def box(self, x: int, y: int, w: int, h: int, r: int, fill: Any, edge: Any = None, line: int = 2) -> None:
        if w <= 0 or h <= 0:
            return
        if edge:
            self.img.paste(edge, (x, y), _mask(w, h, r))
            x, y, w, h, r = x + line, y + line, w - line * 2, h - line * 2, r - line
        self.img.paste(fill, (x, y), _mask(w, h, r))

    def pill(self, x: int, y: int, h: int, parts: Sequence[tuple[str, Any, Any]]) -> int:
        """圆角标签，可以分成几段：[(文字, 背景, 文字颜色)]。字号按标签高度决定。返回宽度。"""
        f, spots = _pill(tuple(t for t, _, _ in parts), h)
        total = sum(w for _, w in spots)
        layer = Image.new("RGB", (total, h), parts[0][1])
        d, cx, base = ImageDraw.Draw(layer), 0, (h + f.cap("".join(t for t, _, _ in parts))) // 2
        for (t, back, ink), (left, w) in zip(parts, spots):
            d.rectangle((cx, 0, cx + w, h), fill=back)
            f.draw(d, cx + left, base, t, ink)
            cx += w
        self.img.paste(layer, (x, y), _mask(total, h, round(h * 0.28)))
        return total

    def badge(self, right: int, y: int, text: str) -> None:
        """图标右上角的小标签，right 是右边界。"""
        w = sum(n for _, n in _pill((text,), 30)[1])
        self.box(right - w - 3, y - 3, w + 6, 36, 11, PANEL)
        self.pill(right - w, y, 30, [(text, PINK, INK)])

    def bar(self, x: int, y: int, w: int, pct: float | None, color: Any, h: int = 16) -> None:
        """像游戏经验条一样分格，格子数表示进度。"""
        self.box(x, y, w, h, h // 2, TRACK)
        fw = round(w * max(0.0, min(100.0, float(pct or 0))) / 100)
        if fw > 0:
            fill = Image.new("RGB", (w, h), color)
            d = ImageDraw.Draw(fill)
            d.rectangle((0, 0, w, h // 3), fill=mix(color, (255, 255, 255), 0.28))
            n = max(4, w // 58)
            for i in range(1, n):
                d.rectangle((round(w * i / n) - 1, 0, round(w * i / n) + 1, h), fill=mix(color, INK, 0.45))
            mask = _mask(w, h, h // 2).copy()
            mask.paste(0, (max(fw, 4), 0, w, h))
            self.img.paste(fill, (x, y), mask)

    def icon(self, x: int, y: int, size: int, item: str | None, label: str = "", color: Any = None, back: Any = TILE) -> None:
        """物品图标：稀有度颜色的边框。没有图时写名称的第一个字。"""
        self.box(x, y, size, size, size // 5, back, color or EDGE, 3)
        img = self.assets.icons.get(str(item or ""))
        if img is not None:
            room = size - max(10, size // 6)
            k = min(room / img.width, room / img.height)
            img = img.resize((max(1, round(img.width * k)), max(1, round(img.height * k))), Image.Resampling.LANCZOS if k < 1 else Image.Resampling.NEAREST)
            self.img.paste(img, (x + (size - img.width) // 2, y + (size - img.height) // 2), img)
            return
        ch = clean(label)[:1].upper()
        f = face(round(size * 0.46), "strong")
        f.draw(self.d, x + (size - f.length(ch)) / 2, y + size / 2 + f.size * 0.37, ch, color or MUTED)

    def picture(self, x: int, y: int, size: int, item: str | None, label: str = "", grey: bool = False) -> None:
        """只画图片，不画边框。grey：还没有获得，画成灰暗的样子。"""
        img = self.assets.icons.get(str(item or ""))
        if img is None:
            f, ch = face(round(size * 0.5), "strong"), clean(label)[:1].upper()
            f.draw(self.d, x + (size - f.length(ch)) / 2, y + size / 2 + f.size * 0.37, ch, MUTED)
            return
        k = min(size / img.width, size / img.height)
        img = img.resize((max(1, round(img.width * k)), max(1, round(img.height * k))), Image.Resampling.LANCZOS if k < 1 else Image.Resampling.NEAREST)
        alpha = img.getchannel("A")
        if grey:
            img, alpha = img.convert("L").convert("RGB"), alpha.point(lambda v: v * 2 // 5)
        self.img.paste(img.convert("RGB"), (x + (size - img.width) // 2, y + (size - img.height) // 2), alpha)

    def head(self, x: int, y: int, size: int, head: Image.Image | None, name: str = "") -> None:
        if head is None:
            self.icon(x, y, size, None, name)
            return
        head = head.resize((size, size), Image.Resampling.LANCZOS)
        self.img.paste(head, (x, y), head)

    def stars(self, x: int, y: int, count: int, size: int = 26) -> int:
        """地牢星星：金色 1 到 5 星；大师星用红色从左边开始盖上去。返回宽度。"""
        shown, master = min(5, count), max(0, min(5, count - 5))
        for i in range(shown):
            self.img.paste(RED if i < master else GOLD, (x + i * (size + 2), y), _star(size))
        return shown * (size + 2)


# ---------- 内容块 ----------
@dataclass
class Hero:
    """整张卡片最重要的一个数字。"""

    label: str
    value: str
    sub: str = ""
    color: Any = GOLD

    def measure(self, w: int) -> int:
        return 40 + 104 + (42 if self.sub else 0)

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        p.text(x, y, fit(clean(self.label), face(S), w), face(S), MUTED)
        value, size = clean(self.value), 104
        while size > 48 and face(size, "display").length(value) > w:
            size -= 6
        p.text(x, y + 36 + (104 - size) // 2, value, face(size, "display"), self.color)
        if self.sub:
            p.text(x, y + 150, fit(clean(self.sub), face(S), w), face(S), MUTED)


@dataclass
class Stats:
    """数据格：[(名称, 数值)]，后面可以再加颜色和小字：(名称, 数值, 颜色, 小字)"""

    items: Sequence[tuple]
    cols: int = 4
    size: int = 46

    def _rows(self) -> list[tuple[Sequence[tuple], int]]:
        """[(这一行的格子, 高度)]，有小字的那一行才留小字的位置。"""
        rows = [self.items[i : i + self.cols] for i in range(0, len(self.items), self.cols)]
        return [(row, 44 + self.size + (44 if any(len(i) > 3 and i[3] for i in row) else 0) + 20) for row in rows]

    def measure(self, w: int) -> int:
        return sum(h for _, h in self._rows()) - 24

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        gap = 24 if self.cols < 6 else 8
        cw = (w - gap * (self.cols - 1)) // self.cols
        for row, h in self._rows():
            for i, item in enumerate(row):
                cx = x + i * (cw + gap)
                p.text(cx, y, fit(clean(item[0]), face(S), cw), face(S), MUTED)
                value = clean(item[1]) or "—"
                size = self.size if value.isascii() else round(self.size * 0.86)
                while size > 18 and face(size, "display").length(value) > cw:
                    size -= 4
                f = face(size, "display")
                p.text(cx, y + 38 + (self.size - size) // 2, fit(value, f, cw), f, (item[2] if len(item) > 2 else None) or TEXT)
                if len(item) > 3 and item[3]:
                    p.text(cx, y + 50 + self.size, fit(clean(item[3]), face(S), cw), face(S), MUTED)
            y += h


@dataclass
class Bars:
    """带进度条的列表：[{name, value, pct, color, note, icon, mark(名称后的小字)}]"""

    items: Sequence[dict[str, Any]]
    cols: int = 2
    note_lines: int = 1  # 说明最多几行

    def _h(self) -> int:
        return 118 + 46 * (self.note_lines - 1) if any(i.get("note") for i in self.items) else 84

    def measure(self, w: int) -> int:
        return math.ceil(len(self.items) / self.cols) * self._h() - 18

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        cw, gap = (w - 48 * (self.cols - 1)) // self.cols, self._h()
        has_icon, size = any("icon" in i for i in self.items), gap - 22 if gap < 100 else 84
        for i, it in enumerate(self.items):
            cx, cy = x + (i % self.cols) * (cw + 48), y + (i // self.cols) * gap
            room, color = cw, it.get("color") or XP
            if has_icon:
                p.icon(cx, cy, size, it.get("icon"), it.get("name") or "")
                cx, room = cx + size + 20, cw - size - 20
            value = clean(it.get("value"))
            vf = face(38 if value.isascii() else M, "display")
            vw = p.text(cx + room, cy - 2, value, vf, it.get("value_color") or it.get("color") or TEXT, right=True)
            nw = _two_tone(p, cx, cy, clean(it.get("name")), room - vw - 14)
            if it.get("mark"):
                p.text(cx + nw + 12, cy + 5, fit(clean(it["mark"]), face(S), max(0, room - vw - nw - 26)), face(S), GOLD)
            p.bar(cx, cy + 46, room, it.get("pct"), color)
            for n, ln in enumerate(wrap(clean(it.get("note")), face(S), room, self.note_lines)):
                p.text(cx, cy + 68 + n * 36, ln, face(S), MUTED)


def _two_tone(p: Pen, x: int, y: int, name: str, limit: int, size: int = M) -> int:
    """「农业 Farming」：中文正常显示，英文放不下时缩小，太小就省略。返回宽度。"""
    f, zh, en = face(size, "strong"), *name.partition(" ")[::2]
    if en and not zh.isascii() and en.isascii():
        w = p.text(x, y, fit(zh, f, limit), f)
        small = next((n for n in range(S, 19, -1) if w + 12 + face(n).length(en) <= limit), None)
        if small:
            w += 12 + p.text(x + w + 12, y + round((size - small) * 0.98), en, face(small), MUTED)
        return w
    return p.text(x, y, fit(name, f, limit), f)


@dataclass
class Rows:
    """列表：[{title, sub, value, color(标题), value_color, pct, icon, rarity, stars, tag(标题前的小标签), badge(图标右上角的小标签)}]。

    编号只在排名有意义时使用。只要有一项写了 icon，整个列表都会留出图标的位置。
    """

    items: Sequence[dict[str, Any]]
    numbered: bool = False
    compact: bool = False  # 半宽面板里名字较长时使用，几个列表并排时字号一致
    start: int = 1  # 编号从几开始
    cols: int = 1  # 2 时两个一排，左右同一行对齐

    def __post_init__(self) -> None:
        self._inline_tag: dict[int, bool] = {}

    def _tags_fit(self, w: int) -> bool:
        """标签放在标题前面会让名字换行时，整个列表都改放到小字里。"""
        if w not in self._inline_tag:
            f = face(30, "strong")
            self._inline_tag[w] = all(f.length(clean(i.get("title"))) + _tag_width(i["tag"]) + 12 <= self._room({**i, "tag": None}, w) for i in self.items if i.get("tag"))
        return self._inline_tag[w]

    def _room(self, it: dict[str, Any], w: int) -> int:
        left = (56 if self.numbered else 0) + (96 if any("icon" in i for i in self.items) else 0)
        value = clean(it.get("value"))
        return w - left - (face(38, "display").length(value) + 20 if value else 0) - (_tag_width(it["tag"]) + 12 if it.get("tag") and self._tags_fit(w) else 0)

    def _sub(self, it: dict[str, Any], w: int) -> list[str]:
        """标题下面的小字，最多三行。"""
        icons, value = any("icon" in i for i in self.items), clean(it.get("value"))
        room = w - (56 if self.numbered else 0) - (96 if icons else 0) - (face(38, "display").length(value) + 20 if icons and value else 0)
        room -= min(5, int(it["stars"])) * 28 + 12 if it.get("stars") else 0
        text = "，".join(x for x in (it["tag"] if it.get("tag") and not self._tags_fit(w) else "", it.get("sub")) if x)
        return [ln for part in text.split("\n") for ln in wrap(clean(part), face(S), room, 4)] or ([""] if it.get("stars") else [])

    def _layout(self, it: dict[str, Any], w: int) -> tuple[Any, list[str], int, int]:
        """返回 (标题字体, 标题各行, 每行高度, 总高度)。"""
        f, step = face(M, "strong"), 44
        if self.compact or any(f.length(clean(i.get("title"))) > self._room(i, w) for i in self.items):  # 同一个列表用同一个字号
            f, step = face(30, "strong"), 38
        lines = wrap(clean(it.get("title")), f, self._room(it, w), 3) or [""]
        h = len(lines) * step + 36 * len(self._sub(it, w)) + (30 if it.get("pct") is not None else 0)
        return f, lines, step, max(h, 76 if any("icon" in i for i in self.items) else 0)

    def _lines(self, w: int) -> tuple[list[Sequence[dict[str, Any]]], int]:
        """返回 (每一排的内容, 每项宽度)。"""
        return [self.items[i : i + self.cols] for i in range(0, len(self.items), self.cols)], (w - 56 * (self.cols - 1)) // self.cols

    def measure(self, w: int) -> int:
        rows, cw = self._lines(w)
        return sum(max(self._layout(i, cw)[3] for i in row) + 22 for row in rows) - 22

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        rows, cw = self._lines(w)
        for r, row in enumerate(rows):
            h = max(self._layout(i, cw)[3] for i in row)
            for c, it in enumerate(row):
                self._draw(p, x + c * (cw + 56), y, cw, h, self.start + r * self.cols + c, it)
            y += h + 22

    def _draw(self, p: Pen, x: int, y: int, w: int, h: int, n: int, it: dict[str, Any]) -> None:
        icons = any("icon" in i for i in self.items)
        f, lines, step, _ = self._layout(it, w)
        subs = self._sub(it, w)
        if it.get("tag") and not self._tags_fit(w):
            it = {**it, "tag": None}
        cx, body = x, len(lines) * step + 36 * len(subs) + (30 if it.get("pct") is not None else 0)
        if self.numbered:
            p.text(cx, y + (h - 44) // 2 if icons else y, str(n), face(38, "display"), MUTED)
            cx += 56
        if icons:
            p.icon(cx, y + (h - 76) // 2, 76, it.get("icon"), it.get("title") or "", RARITY.get(it.get("rarity") or ""))
            if it.get("badge"):
                p.badge(cx + 86, y + (h - 76) // 2 - 10, it["badge"])
            cx += 96
        value, ty = clean(it.get("value")), y + (h - body) // 2
        if value:
            p.text(x + w, y + (h - 46) // 2 if icons and it.get("pct") is None else ty - 2, value, face(30 if self.compact and not icons else 38 if value.isascii() else M, "display"), it.get("value_color") or TEXT, right=True)
        tx = cx
        if it.get("tag"):
            tx += p.pill(cx, ty + (step - 36) // 2, 36, [(clean(it["tag"]), TRACK, TEXT)]) + 12
        for i, ln in enumerate(lines):
            p.text(tx, ty + i * step + (step - f.size) // 3 - 2, ln, f, it.get("color") or RARITY.get(it.get("rarity") or "", TEXT))
        ty += len(lines) * step
        sw = p.stars(cx, ty + 4, int(it["stars"])) + 12 if it.get("stars") else 0
        for i, ln in enumerate(subs):
            p.text(cx + sw, ty - 1 + i * 36, ln, face(S), MUTED)
        if it.get("pct") is not None:
            p.bar(cx, y + (h + body) // 2 - 20, w - (cx - x), it["pct"], it.get("bar_color") or it.get("value_color") or XP)


def _pill(texts: tuple[str, ...], h: int) -> tuple[Any, list[tuple[int, int]]]:
    """标签的字体，和每一段的 (文字起点, 宽度)。每套字体同一字号的实际高度不同，所以由标签高度反推字号，让字高固定占 55%。每一段左右留白相同。"""
    probe = 800
    f = face(round(probe * h * 0.55 / face(probe, "strong").cap("".join(texts))), "strong")
    pad, spots = round(h * (0.34 if len(texts) == 1 else 0.28)), []
    for t in texts:
        a, b = f.ink(t)  # 按笔画留白，不算字体自带的空隙，左右才会一样宽
        spots.append((pad - a, b - a + 2 * pad))
    return f, spots


def _tag_width(tag: str) -> int:
    return sum(w for _, w in _pill((clean(tag),), 36)[1])


@dataclass
class Table:
    """表格：columns=[(表头, 比例, 对齐 l/r)]，rows 每行是文字、(文字, 颜色)，或几段不同颜色的文字 [(文字, 颜色)]。"""

    columns: Sequence[tuple[str, float, str]]
    rows: Sequence[Sequence[Any]]

    def measure(self, w: int) -> int:
        return 50 + len(self.rows) * 56 - 10

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        total = sum(c[1] for c in self.columns)
        edges, cx = [], float(x)
        for _, ratio, align in self.columns:
            cw = w * ratio / total
            edges.append((int(cx), int(cw), align))
            cx += cw
        for (ex, cw, align), (head, _, _) in zip(edges, self.columns):
            p.text(ex + (cw if align == "r" else 0), y, head, face(S), MUTED, right=align == "r")
        y += 50
        for row in self.rows:
            p.d.rectangle((x, y - 8, x + w - 1, y - 7), fill=LINE)
            for (ex, cw, align), cell in zip(edges, row):
                if isinstance(cell, list):  # 称号 + ID：放不下时缩小字，不截断
                    f = next((f for f in (face(n, "strong") for n in (M, 30, 26, 22)) if sum(f.length(t) for t, _ in cell) <= cw - 10), face(20, "strong"))
                    for text, color in cell:
                        ex += p.text(ex, y + (M - f.size) // 2, text, f, color)
                    continue
                text, color = cell if isinstance(cell, tuple) else (cell, TEXT)
                text = clean(text) or "—"
                f = face(M, "strong") if align == "l" else face(36 if text.isascii() else M, "display")
                p.text(ex + (cw if align == "r" else 0), y, fit(text, f, cw - 10), f, MUTED if text == "—" else color or TEXT, right=align == "r")
            y += 56


@dataclass
class Roster:
    """成员名单，两栏：[{no, me, name(几段不同颜色的文字), value, sub}]，sub 可以另外指定 sub_color。名字放不下时缩小字，不截断。"""

    items: Sequence[dict[str, Any]]
    ROW = 88

    def measure(self, w: int) -> int:
        return math.ceil(len(self.items) / 2) * self.ROW - 14

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        cw, left = (w - 56) // 2, 66
        for i, it in enumerate(self.items):
            ex, ey = x + i % 2 * (cw + 56), y + i // 2 * self.ROW
            if i > 1:
                p.d.rectangle((ex, ey - 9, ex + cw - 1, ey - 8), fill=LINE)
            p.text(ex, ey + 4, str(it["no"]), face(S), GOLD if it["me"] else MUTED)
            vw = p.text(ex + cw, ey, it["value"], face(M, "display"), it["value_color"], right=True)
            room, tx = cw - left - vw - 16, ex + left
            f = next((f for f in (face(n, "strong") for n in (M, 30, 27, 24)) if sum(f.length(t) for t, _ in it["name"]) <= room), face(21, "strong"))
            for text, color in it["name"]:
                tx += p.text(tx, ey + (M - f.size) // 2, text, f, color)
            p.text(ex + left, ey + 42, it["sub"], face(24), it.get("sub_color", MUTED))


@dataclass
class Chart:
    """走势图：横轴是时间，纵轴有刻度，标出最高和最低以及发生的时间。

    times：每个点的时间（毫秒，从旧到新）；lines：[(名称, 数值, 颜色)]，每条线的长度都和 times 相同。
    fmt(数值, 小数位数)；zero：纵轴从 0 开始。前两条线之间会涂上淡色，只有一条线时涂在线的下面。
    bars：(名称, 时间, 数值, 颜色)，画在下面、时间对齐的柱子，例如成交量。
    """

    times: Sequence[int]
    lines: Sequence[tuple[str, Sequence[float], Any]]
    fmt: Any
    height: int = 500
    zero: bool = False
    marks: bool = True
    bars: tuple[str, Sequence[int], Sequence[float], Any] | None = None

    BARS = 130  # 柱子的高度

    def measure(self, w: int) -> int:
        return 66 + self.height + (self.BARS + 80 if self.bars else 0) + 48

    def _dates(self, x: int, w: int) -> list[tuple[int, str]]:
        """横轴的 [(位置, 文字)]。2 到 10 天的画在每天 0 点，其他平均分。"""
        first, span = self.times[0], max(1, self.times[-1] - self.times[0])
        days = span / 86_400_000
        if 2 < days <= 10:
            zero = first - (first + int(zone().utcoffset(None).total_seconds() * 1000)) % 86_400_000
            at = [zero + 86_400_000 * i for i in range(1, 12) if zero + 86_400_000 * i <= first + span]
        else:
            count = 5 if days > 330 else 7
            at = [first + span * i / (count - 1) for i in range(count)]
        style = "%H:%M" if days <= 1.1 else "%m-%d %H:%M" if days <= 2 else "%m-%d" if days <= 330 else "%Y-%m-%d"
        return [(x + round(w * (t - first) / span), fmt_time(from_ms(t), style)) for t in at]

    def _ticks(self) -> list[float]:
        """纵轴的刻度，取整齐的数字。"""
        every = [v for _, values, _ in self.lines for v in values]
        lo, hi = (0 if self.zero else min(every)), max(every)
        room = (hi - lo) * (0.0 if self.zero else 0.12) or abs(hi) * 0.02 or 1
        lo, hi = (0 if self.zero else lo - room if lo < 0 else max(0, lo - room)), hi + room
        most = 7.5 if self.height >= 400 else 4.5
        unit = 10 ** math.floor(math.log10((hi - lo) / 10))
        step = next(unit * k for k in (1, 2, 2.5, 5, 10, 20) if (hi - lo) / (unit * k) <= most)
        first, last = math.floor(lo / step), math.ceil(hi / step)
        if self.marks and first > 0 and min(every) - first * step < (last - first) * step * 0.14:
            first -= 1  # 留出写「最低」的位置
        return [i * step for i in range(first, last + 1)]

    def _labels(self, ticks: list[float]) -> list[str]:
        """小数位数刚好够用：21.5M 不会写成 22M，也不会写成 21.500M。"""
        number = lambda text: float(re.sub(r"[^\d.-]", "", text) or 0)  # noqa: E731
        for digits in range(4):
            labels = [self.fmt(v, digits) if v else "0" for v in ticks]
            if all(abs(number(s) - number(self.fmt(v, 5))) < 1e-4 for s, v in zip(labels, ticks)):
                break
        return labels

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        small, cx = face(S), x
        for name, values, color in self.lines:
            p.box(cx, y + 10, 22, 22, 7, color)
            cx += 32 + p.text(cx + 32, y, name, small, TEXT) + 12
            cx += p.text(cx, y, self.fmt(values[-1], 2), small, color) + 40
        y += 66
        ticks, h = self._ticks(), self.height
        labels, lo, hi = self._labels(ticks), ticks[0], ticks[-1]
        left = max(small.length(s) for s in labels) + 18
        for v, text in zip(ticks, labels):
            gy = y + round(h * (1 - (v - lo) / (hi - lo)))
            p.d.line((x + left, gy, x + w, gy), fill=LINE, width=2)
            p.text(x + left - 18, gy - 20, text, small, MUTED, right=True)
        x, w = x + left, w - left
        first, span = self.times[0], max(1, self.times[-1] - self.times[0])
        dates, bottom = self._dates(x, w), y + h
        for gx, _ in dates:
            p.d.line((gx, y, gx, y + h), fill=GRID, width=2)
        if self.bars:
            bottom = self._draw_bars(p, x, y + h + 80, w, left, dates)
        for gx, text in dates:
            p.text(min(max(gx - small.length(text) // 2, x), x + w - small.length(text)), bottom + 12, text, small, MUTED)
        placed = [[(w * (at - first) / span, h * (1 - (v - lo) / (hi - lo))) for at, v in zip(self.times, values)] for _, values, _ in self.lines]
        shade = Image.new("L", (w, h), 0)
        base = h * (1 - (max(lo, 0) - lo) / (hi - lo))  # 有负数时涂到 0 的位置
        other = placed[1][::-1] if len(placed) > 1 else [(w, base), (0, base)]
        if len(self.times) > 1 and not (self.zero and len(placed) > 1):
            ImageDraw.Draw(shade).polygon([*placed[0], *other], fill=38)
            p.img.paste(self.lines[0][2], (x, y), shade)
        for (_, _, color), pts in zip(self.lines, placed):
            line = Image.new("L", (w * 2, h * 2 + 20), 0)
            ImageDraw.Draw(line).line([(a * 2, b * 2 + 10) for a, b in pts], fill=255, width=9 if len(pts) < 200 else 7, joint="curve")
            p.img.paste(color, (x, y - 5), line.resize((w, h + 10), Image.Resampling.BOX))
        if not self.marks:
            return
        f, spots = face(M, "display"), [(v, i, n) for n, (_, values, _) in enumerate(self.lines[:2]) for i, v in enumerate(values)]
        for (value, i, n), above in ((max(spots), True), (min(spots), False)):
            px, py = placed[n][i]
            at = fmt_time(from_ms(self.times[i]), "%H:%M" if span <= 95_000_000 else "%m-%d %H:%M" if span <= 900_000_000 else "%m-%d" if span <= 28_500_000_000 else "%Y-%m-%d")
            text = f"{'最高' if above else '最低'} {self.fmt(value, 2)}"
            tail = face(S).length(at) + 14
            p.box(x + round(px) - 9, y + round(py) - 9, 18, 18, 9, TEXT)
            tx = x + int(min(max(px - (f.length(text) + tail) / 2, 4), w - f.length(text) - tail))
            ty = y + int(max(0, py - 56) if above else min(h - 46, py + 12))
            tw = p.text(tx, ty, text, f, TEXT, shadow=BG)
            p.text(tx + tw + 14, ty + 5, at, face(S), MUTED, shadow=BG)

    def _draw_bars(self, p: Pen, x: int, y: int, w: int, left: int, dates: list[tuple[int, str]]) -> int:
        """画柱子，返回底部的位置。"""
        name, times, values, color = self.bars  # type: ignore[misc]
        small, h, top = face(S), self.BARS, max(values) or 1
        p.box(x - left, y - 44, 22, 22, 7, color)
        p.text(x - left + 32, y - 54, name, small, TEXT)
        p.text(x - 18, y - 12, self.fmt(top, 0), small, MUTED, right=True)
        for gy in (y, y + h):
            p.d.line((x, gy, x + w, gy), fill=LINE, width=2)
        for gx, _ in dates:
            p.d.line((gx, y, gx, y + h), fill=GRID, width=2)
        first, span = self.times[0], max(1, self.times[-1] - self.times[0])
        step = min((b - a for a, b in zip(times, times[1:]) if b > a), default=span)
        bw = max(3, min(40, round(w * step / span) - 3))
        for at, v in zip(times, values):
            bh, bx = max(2, round(h * v / top)) if v else 0, x + round(w * (at - first) / span) - bw // 2
            a, b = max(bx, x), min(bx + bw, x + w)
            p.box(a, y + h - bh, b - a, bh, min(4, max(0, b - a) // 2, bh // 2), color)
        return y + h


@dataclass
class Grid:
    """每格两行数字的表格，适合「买入 / 卖出」成对的数据。

    columns：[(表头, 比例)]，第一栏固定是图标和名称；rows：[{icon, title, label(没有图标时取第一个字), cells: [(上, 下)] 或 [(上, 下, 颜色)]，下面是 None 时只有一行；rarity}]
    """

    columns: Sequence[tuple[str, float]]
    items: Sequence[dict[str, Any]]

    ROW = 96

    def measure(self, w: int) -> int:
        return 50 + len(self.items) * self.ROW - 16

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        total = sum(c[1] for c in self.columns)
        rights, cx = [], float(x)
        for _, ratio in self.columns:
            cx += w * ratio / total
            rights.append(int(cx))
        p.text(x, y, self.columns[0][0], face(S), MUTED)
        for (head, _), right in zip(self.columns[1:], rights[1:]):
            p.text(right, y, head, face(S), MUTED, right=True)
        y += 50
        f, room, size = face(28, "strong"), rights[0] - x - 80, 32
        while size > 20 and any(face(size, "display").length(clean(t)) > right - left - 20 for it in self.items for left, right, cell in zip(rights, rights[1:], it["cells"]) for t in cell[:2] if t is not None):
            size -= 1  # 整张表用同一个字号，上下对齐才好比较
        for it in self.items:
            p.d.rectangle((x, y - 9, x + w - 1, y - 8), fill=LINE)
            p.icon(x, y + 6, 62, it.get("icon"), it.get("label") or it.get("title") or "", RARITY.get(it.get("rarity") or ""))
            lines = wrap(clean(it.get("title")), f, room, 2)
            for i, ln in enumerate(lines):
                p.text(x + 78, y + (22 if len(lines) == 1 else 4) + i * 36, ln, f, RARITY.get(it.get("rarity") or "", TEXT))
            for right, cell in zip(rights[1:], it["cells"]):
                color = cell[2] if len(cell) > 2 else None
                for i, text in enumerate(cell[:2] if cell[1] is not None else cell[:1]):
                    p.text(right, y + (1 if cell[1] is not None else 20) + i * 39 + (32 - size) // 2, clean(text), face(size, "display"), color or (TEXT if i == 0 else mix(TEXT, MUTED, 0.75)), right=True)
            y += self.ROW


@dataclass
class Note:
    text: str
    color: Any = MUTED
    size: int = S
    max_lines: int = 6

    def _lines(self, w: int) -> list[str]:
        return [ln for part in str(self.text).split("\n") for ln in wrap(clean(part), face(self.size), w, self.max_lines)]

    def measure(self, w: int) -> int:
        return len(self._lines(w)) * round(self.size * 1.5) - round(self.size * 0.2)

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        for ln in self._lines(w):
            p.text(x, y, ln, face(self.size), self.color)
            y += round(self.size * 1.5)


@dataclass
class Terms:
    """名称 + 说明：[(名称, 说明)]"""

    items: Sequence[tuple[str, str]]

    def _parts(self) -> list[tuple[str, Note]]:
        return [(name, Note(text)) for name, text in self.items]

    def measure(self, w: int) -> int:
        return sum(50 + note.measure(w) + 26 for _, note in self._parts()) - 26

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        for name, note in self._parts():
            p.text(x, y, fit(clean(name), face(M, "strong"), w), face(M, "strong"), GOLD)
            note.draw(p, x, y + 50, w)
            y += 50 + note.measure(w) + 26


@dataclass
class Pairs:
    """左右两栏：[(左边, 右边)]，左边按最长的一项对齐。"""

    items: Sequence[tuple[str, str]]

    def _left(self, w: int) -> int:
        return min(w // 2, max(300 if w > 700 else 0, *(face(M, "strong").length(clean(a)) + 32 for a, _ in self.items)))

    def _lines(self, w: int) -> list[list[str]]:
        return [wrap(clean(b), face(S), w - self._left(w), 2) or [""] for _, b in self.items]

    def measure(self, w: int) -> int:
        return sum(len(ln) * 42 + 14 for ln in self._lines(w)) - 14

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        left = self._left(w)
        for (name, _), lines in zip(self.items, self._lines(w)):
            p.text(x, y, fit(clean(name), face(M, "strong"), left - 16), face(M, "strong"), GOLD)
            for i, ln in enumerate(lines):
                p.text(x + left, y + 5 + i * 42, ln, face(S), TEXT)
            y += len(lines) * 42 + 14


@dataclass
class Chips:
    """小标签：[(名称, 数值)] 或 [(名称, 数值, 颜色)]，一行放不下时换行。"""

    items: Sequence[tuple]

    def _place(self, w: int) -> tuple[list[tuple[int, int, int]], int]:
        out, x, y = [], 0, 0
        for it in self.items:
            cw = min(w, face(S).length(clean(it[0])) + 12 + face(M, "display").length(clean(it[1])) + 44)
            if x and x + cw > w:
                x, y = 0, y + 70
            out.append((x, y, cw))
            x += cw + 14
        return out, y + 56

    def measure(self, w: int) -> int:
        return self._place(w)[1] if self.items else 0

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        for it, (cx, cy, cw) in zip(self.items, self._place(w)[0]):
            p.box(x + cx, y + cy, cw, 56, 16, TILE)
            nw = p.text(x + cx + 22, y + cy + 12, clean(it[0]), face(S), MUTED)
            p.text(x + cx + 34 + nw, y + cy + 8, clean(it[1]), face(M, "display"), (it[2] if len(it) > 2 else None) or TEXT)


@dataclass
class Meter:
    """一条进度，上面是大数字，下面左右各一句说明。"""

    value: str
    unit: str
    pct: float | None
    left: str = ""
    right: str = ""
    color: Any = XP

    def measure(self, w: int) -> int:
        return 60 + 22 + (42 if self.left or self.right else 0)

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        f = face(50, "display")
        p.text(x, y - 6, clean(self.value), f)
        p.text(x + w, y + 14, clean(self.unit), face(S), MUTED, right=True)
        p.bar(x, y + 62, w, self.pct, self.color)
        p.text(x, y + 88, clean(self.left), face(S), MUTED)
        p.text(x + w, y + 88, clean(self.right), face(S), MUTED, right=True)


@dataclass
class Level:
    """最重要的一个等级：大图标、大数字、粗进度条。"""

    name: str
    value: str
    pct: float | None
    left: str = ""
    right: str = ""
    icon: str | None = None
    color: Any = XP
    rarity: str = ""  # 写了时，图标的背景和名称用这个品质的颜色

    def measure(self, w: int) -> int:
        return 168

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        tone = RARITY.get(self.rarity)
        p.icon(x, y, 168, self.icon, self.name, tone, mix(TILE, tone, 0.4) if tone else TILE)
        x, w = x + 196, w - 196
        value = clean(self.value)
        vw = p.text(x + w, y - 12, value, face(88, "display"), self.color, right=True)
        if tone:
            p.text(x, y + 16, fit(clean(self.name), face(50, "strong"), w - vw - 20), face(50, "strong"), tone)
        else:
            _two_tone(p, x, y + 16, clean(self.name), w - vw - 20, 50)
        p.bar(x, y + 88, w, self.pct, self.color, 32)
        right = clean(self.right)
        rw = p.text(x + w, y + 132, right, face(S), MUTED, right=True) if right else 0
        p.text(x, y + 132, fit(clean(self.left), face(S), w - rw - 20), face(S), MUTED)


@dataclass
class Icons:
    """一排图标：[{icon, name, rarity}]，下面不写名字。"""

    items: Sequence[dict[str, Any]]
    size: int = 104

    def _cols(self, w: int) -> int:
        most = max(1, (w + 18) // (self.size + 18))
        return math.ceil(len(self.items) / math.ceil(len(self.items) / most)) if self.items else most  # 每排个数相近

    def measure(self, w: int) -> int:
        return math.ceil(len(self.items) / self._cols(w)) * (self.size + 18) - 18

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        cols = self._cols(w)
        for i, it in enumerate(self.items):
            p.icon(x + i % cols * (self.size + 18), y + i // cols * (self.size + 18), self.size, it.get("icon"), it.get("name") or "", RARITY.get(it.get("rarity") or ""))


@dataclass
class Members:
    """玩家列表：头像 + [称号] ID + 数字。[{uuid, name, rank, emblem(徽章, 颜色), seen(ID 后面的小字, 颜色), value, sub, pct, pct_text}]"""

    items: Sequence[dict[str, Any]]

    def _h(self, it: dict[str, Any]) -> int:
        return 156 if it.get("pct") is None else 172  # 不需要占比的列表不留进度条的位置

    def measure(self, w: int) -> int:
        return sum(map(self._h, self.items)) - 24

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        for it in self.items:
            p.head(x, y + 4, 128, p.assets.heads.get(str(it.get("uuid") or "")), it.get("name") or "")
            cx = x + 158
            vw = p.text(x + w, y - 4, clean(it.get("value")), face(54, "display"), GOLD, right=True)
            size, parts = 42, rank_parts(it.get("rank"), clean(it.get("name"))) + ([(f" {it['emblem'][0]}", it["emblem"][1])] if it.get("emblem") else [])
            while size > 26 and sum(face(size, "strong").length(t) for t, _ in parts) > w - 158 - vw - 24:
                size -= 2
            for text, color in parts:
                cx += p.text(cx, y + 2, text, face(size, "strong"), color)
            seen, color = it.get("seen") or ("", MUTED)
            if seen and cx + 16 + face(S).length(seen) > x + w - vw - 20:
                seen = seen.rpartition(" ")[0].rpartition(" ")[2] + " " + seen.rpartition(" ")[2] if seen.count(" ") > 1 else ""  # 放不下时只留日期和时间
            if seen:
                p.text(cx + 16, y + 2 + round(size * 0.98) - round(S * 0.98), fit(seen, face(S), max(0, x + w - vw - 20 - cx - 16)), face(S), color)
            p.text(x + 158, y + 54, fit(clean(it.get("sub")), face(S), w - 158), face(S), MUTED)
            if it.get("pct") is not None:
                pw = p.text(x + w, y + 92, clean(it.get("pct_text")), face(36, "display"), TEXT, right=True)
                p.bar(x + 158, y + 106, w - 158 - pw - 20, it.get("pct"), GOLD)
            y += self._h(it)


def rank_parts(rank: dict[str, Any] | None, name: str) -> list[tuple[str, Any]]:
    """和 Hypixel 聊天栏一样的写法：[MVP++] Steve，ID 跟随称号颜色。"""
    if not rank:
        return [(name, mc_color("gray"))]
    main = legible(mc_color(rank.get("color")))
    middle = [(rank["text"], legible(mc_color(rank.get("text_color") or rank.get("color"))))]
    if rank.get("plus"):
        middle.append((rank["plus"], legible(mc_color(rank.get("plus_color")))))
    return [("[", main), *middle, ("] ", main), (name, main)]


@dataclass
class Picture:
    """像素画，按整数倍放大后居中。"""

    image: Image.Image
    scale: int = 16

    def measure(self, w: int) -> int:
        return self.image.height * self.scale

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        big = self.image.convert("RGBA").resize((self.image.width * self.scale, self.image.height * self.scale), Image.Resampling.NEAREST)
        p.img.paste(big, (x + (w - big.width) // 2, y), big)


@dataclass
class Capes:
    """一排披风：[{name, image(10×16 格的贴图，没有时留空), active 正在用}]"""

    items: Sequence[dict[str, Any]]

    TILE_W, TILE_H = 192, 292

    def _cols(self, w: int) -> int:
        return (w + 20) // (self.TILE_W + 20)

    def measure(self, w: int) -> int:
        return math.ceil(len(self.items) / self._cols(w)) * (self.TILE_H + 20) - 20

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        cols = self._cols(w)
        for i, it in enumerate(self.items):
            cx, cy = x + i % cols * (self.TILE_W + 20), y + i // cols * (self.TILE_H + 20)
            p.box(cx, cy, self.TILE_W, self.TILE_H, 16, TILE, GOLD if it.get("active") else None)
            image = it.get("image")
            if image is not None:
                big = image.resize((110, 176), Image.Resampling.NEAREST if image.width <= 110 else Image.Resampling.LANCZOS)
                p.img.paste(big, (cx + (self.TILE_W - 110) // 2, cy + 18), big)
            else:
                p.box(cx + (self.TILE_W - 110) // 2, cy + 18, 110, 176, 8, TRACK)
            size, words = 24, clean(it["name"]).split()
            while size > 16 and any(face(size, "strong").length(word) > self.TILE_W - 4 for word in words):
                size -= 1
            f = face(size, "strong")
            for n, ln in enumerate(wrap(clean(it["name"]), f, self.TILE_W - 4)[:3]):
                p.text(cx + (self.TILE_W - f.length(ln)) // 2, cy + 204 + n * 28, ln, f, GOLD if it.get("active") else TEXT)


@dataclass
class Tiles:
    """说明格子，两个一排：[(名称, 说明)]。最后剩一个时占满一排。"""

    items: Sequence[tuple[str, str]]
    color: Any = GOLD

    def _rows(self, w: int) -> list[tuple[list[tuple[str, Note]], int, int]]:
        """[(这一排的内容, 每格宽度, 高度)]"""
        out = []
        for i in range(0, len(self.items), 2):
            row = [(name, Note(text)) for name, text in self.items[i : i + 2]]
            cw = (w - 20 * (len(row) - 1)) // len(row)
            out.append((row, cw, 24 + 50 + max(n.measure(cw - 52) for _, n in row) + 24))
        return out

    def measure(self, w: int) -> int:
        return sum(h + 20 for _, _, h in self._rows(w)) - 20

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        for row, cw, h in self._rows(w):
            for i, (name, note) in enumerate(row):
                cx = x + i * (cw + 20)
                p.box(cx, y, cw, h, 18, TILE)
                p.text(cx + 26, y + 20, fit(clean(name), face(M, "strong"), cw - 52), face(M, "strong"), self.color)
                note.draw(p, cx + 26, y + 74, cw - 52)
            y += h + 20


@dataclass
class Facts:
    """资料格子：[(名称, 内容)] 或 [(名称, 内容, 颜色)]，两个一排；放不下的内容单独占一排。"""

    items: Sequence[tuple]
    row_h: int = 116

    def _size(self, it: tuple, room: int) -> int:
        """放得下的字号，放不下时是 0。"""
        return next((s for s in range(M + 4, S - 1, -2) if face(s, "strong").length(clean(it[1])) <= room), 0)

    def _rows(self, w: int) -> list[list[tuple]]:
        half, rows = (w - 20) // 2 - 48, []
        for it in self.items:
            wide = self._size(it, half) < S
            if not wide and rows and len(rows[-1]) == 1 and self._size(rows[-1][0], half) >= S:
                rows[-1].append(it)
            else:
                rows.append([it])
        return rows

    def measure(self, w: int) -> int:
        return sum(self._height(row, w) + 20 for row in self._rows(w)) - 20

    def _height(self, row: list[tuple], w: int) -> int:
        """整排也放不下的内容（像素字体的 UUID）分成两行。"""
        return self.row_h + (0 if len(row) > 1 or self._size(row[0], w - 48) else 38)

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        for row in self._rows(w):
            cw = (w - 20 * (len(row) - 1)) // len(row)
            h = self._height(row, w)
            for i, it in enumerate(row):
                cx, value = x + i * (cw + 20), clean(it[1])
                p.box(cx, y, cw, h, 18, TILE)
                p.text(cx + 24, y + self.row_h // 2 - 42, fit(clean(it[0]), face(S), cw - 48), face(S), MUTED)
                f = face(self._size(it, cw - 48) or S, "strong")
                for n, ln in enumerate(wrap(value, f, cw - 48, 2)):
                    p.text(cx + 24, y + self.row_h // 2 + 2 + n * 38, ln, f, (it[2] if len(it) > 2 else None) or TEXT)
            y += h + 20


@dataclass
class Timeline:
    """时间轴：points=[(位置 0 到 100, 名称, 时间)]，pct 是现在的位置。"""

    points: Sequence[tuple[float, str, str]]
    pct: float
    color: Any = GOLD

    def measure(self, w: int) -> int:
        return 118

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        p.bar(x, y + 12, w, self.pct, self.color)
        ends = [x, x]  # 名称和时间各自写到哪里，两个点太近时后一个往右移
        for at, name, when in self.points:
            px, passed = x + round((w - 36) * at / 100), at <= self.pct
            p.box(px, y + 2, 36, 36, 18, PANEL)
            p.box(px + 5, y + 7, 26, 26, 13, self.color if passed else TRACK)
            for i, (text, f, color) in enumerate(((name, face(S), MUTED), (when, face(32, "display"), TEXT))):
                left = min(max(px + 18 - f.length(text) // 2, ends[i]), x + w - f.length(text))
                ends[i] = left + p.text(left, y + 46 + i * 38, text, f, color) + 28


@dataclass
class Person:
    """一个人物：头像、名字和一行说明，右边可以写一个数字。icon 是 MAYOR_名字；没有头像时写名字的第一个字。"""

    icon: str
    name: str
    sub: str = ""
    value: str = ""
    label: str = ""  # 数字上面的小字
    color: Any = TEXT
    size: int = 128

    def measure(self, w: int) -> int:
        return self.size

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        p.head(x, y, self.size, p.assets.icons.get(self.icon), self.name if self.icon else "?")
        left, mid, right = x + self.size + 28, y + self.size // 2, x + w
        if self.value:
            f = face(50, "display")
            right -= max(f.length(clean(self.value)), face(S).length(clean(self.label))) + 24
            p.text(x + w, mid - 48, clean(self.label), face(S), MUTED, right=True)
            p.text(x + w, mid - 10, clean(self.value), f, GOLD, right=True)
        p.text(left, mid - 54, fit(clean(self.name), face(46, "strong"), right - left), face(46, "strong"), self.color)
        p.text(left, mid + 10, fit(clean(self.sub), face(S), right - left), face(S), MUTED)


@dataclass
class Candidates:
    """选举票数：[{icon, name, votes, pct, pct_text, sub, color}]"""

    items: Sequence[dict[str, Any]]

    def measure(self, w: int) -> int:
        return len(self.items) * 146 - 30

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        for it in self.items:
            p.head(x, y, 112, p.assets.icons.get(it["icon"]), it["name"])
            left, room = x + 140, w - 140
            pw = p.text(x + w, y - 8, clean(it["pct_text"]), face(46, "display"), it["color"], right=True)
            nw = p.text(left, y - 2, fit(clean(it["name"]), face(38, "strong"), room // 2), face(38, "strong"), it["color"])
            p.text(left + nw + 18, y + 7, fit(clean(it["votes"]), face(S), room - nw - pw - 40), face(S), MUTED)
            p.bar(left, y + 54, room, it["pct"], it["color"])
            p.text(left, y + 78, fit(clean(it["sub"]), face(S), room), face(S), MUTED)
            y += 146


def _lore_line(line: str) -> list[tuple[str, Any, bool]]:
    """「§6§lLEGENDARY」→ [(文字, 颜色, 是否加粗)]"""
    codes, out, color, bold = list(load("game")["colors"]), [], mc_color("gray"), False
    for i, part in enumerate(re.split(r"§(.)", line)):
        if i % 2:
            code = part.lower()
            if code in "0123456789abcdef":
                color, bold = mc_color(codes[int(code, 16)]), False
                color = mix(color, TEXT, 0.35) if _light(color) < 115 else color  # 深色在深底上看不清
            elif code == "r":
                color, bold = mc_color("gray"), False
            elif code == "l":
                bold = True
        elif text := "".join(ch for ch in part if ch == " " or clean(ch)):
            out.append((text, color, bold))
    return out


@dataclass
class Lore:
    """游戏里的物品说明，保留颜色。太长的一行会缩小。"""

    text: str
    STEP = 42

    def measure(self, w: int) -> int:
        return sum(self.STEP if line.strip() else self.STEP // 2 for line in self.text.split("\n")) - 6

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        for line in self.text.split("\n"):
            if not line.strip():
                y += self.STEP // 2
                continue
            parts, size = _lore_line(line), 30
            while size > 20 and sum(face(size, "strong" if b else "text").length(t) for t, _, b in parts) > w:
                size -= 2
            cx = x
            for text, color, bold in parts:
                cx += p.text(cx, y, text, face(size, "strong" if bold else "text"), color)
            y += self.STEP


def _word_face(text: str, size: int, room: int) -> Any:
    """格子很窄时，让最长的一个词也放得下，不会从中间断开。"""
    return next((f for s in range(size, 15, -1) if max((f := face(s, "strong")).length(w) for w in text.split() or [""]) <= room), face(16, "strong"))


@dataclass
class Tree:
    """天赋树：[{name, x, y, level, max, selected, core, ability}]，7 栏，上下左右相邻的连起来。"""

    items: Sequence[dict[str, Any]]
    COLS, CELL = 7, 172

    def _top(self) -> int:
        return min(i["y"] for i in self.items)

    def measure(self, w: int) -> int:
        return (max(i["y"] for i in self.items) - self._top() + 1) * self.CELL - 20

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        step, top = w // self.COLS, self._top()
        bw, bh = step - 20, self.CELL - 20
        x += (w - step * self.COLS + 20) // 2
        spots = {(i["x"], i["y"]): (x + i["x"] * step, y + (i["y"] - top) * self.CELL, i) for i in self.items}
        for (cx, cy), (bx, by, it) in spots.items():
            for nx, ny in ((cx + 1, cy), (cx, cy + 1)):
                if (nx, ny) in spots:
                    other = spots[nx, ny]
                    color = XP if it["level"] and other[2]["level"] else LINE
                    if nx > cx:
                        p.d.rectangle((bx + bw - 2, by + bh // 2 - 4, other[0] + 2, by + bh // 2 + 3), fill=color)
                    else:
                        p.d.rectangle((bx + bw // 2 - 4, by + bh - 2, bx + bw // 2 + 3, other[1] + 2), fill=color)
        for bx, by, it in spots.values():
            maxed = it["level"] >= it["max"]
            color = AQUA if it.get("selected") else GOLD if maxed else XP if it["level"] else LINE
            p.box(bx, by, bw, bh, 16, mix(TILE, color, 0.16) if it["level"] else PANEL, color, 4 if it["level"] else 2)
            count = "已解锁" if maxed and it["max"] == 1 else f"{it['level']}/{it['max']}" if it["level"] else "未解锁"
            f = face(26 if count.isascii() else 24, "display" if count.isascii() else "strong")
            p.text(bx + (bw - f.length(count)) // 2, by + 12, count, f, color if it["level"] else MUTED)
            nf = _word_face(clean(it["name"]), 22, bw - 14)
            lines = wrap(clean(it["name"]), nf, bw - 14, 3)
            for i, ln in enumerate(lines):
                p.text(bx + (bw - nf.length(ln)) // 2, by + 50 + (90 - len(lines) * 28) // 2 + i * 28, ln, nf, TEXT if it["level"] else MUTED)


@dataclass
class Month:
    """一个月的日历：[{day, time, state(today、past), names, tops(右上角的活动图标), icons, crops}]，一排 7 天。

    tops、icons 是 [(图标, 没有图标时写的字)]；crops 是竞赛作物 [{name, icon, hot}]，有的时候代替 icons，hot 的加金色边框。
    """

    items: Sequence[dict[str, Any]]
    COLS, CELL = 7, 178

    def measure(self, w: int) -> int:
        return math.ceil(len(self.items) / self.COLS) * self.CELL - 12

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        bw, bh = (w - 12 * (self.COLS - 1)) // self.COLS, self.CELL - 12
        for n, it in enumerate(self.items):
            bx, by = x + n % self.COLS * (bw + 12), y + n // self.COLS * self.CELL
            today, past = it.get("state") == "today", it.get("state") == "past"
            p.box(bx, by, bw, bh, 14, mix(PANEL, TILE, 0.35) if past else TILE, GOLD if today else GOLD if it.get("names") and not past else EDGE, 5 if today else 2)
            p.text(bx + 14, by + 8, str(it["day"]), face(40, "display"), GOLD if today else MUTED if past else TEXT)
            tops = it.get("tops", ())[:2]
            if today and not tops:
                p.text(bx + bw - 14, by + 16, "今天", face(24, "strong"), GOLD, right=True)
            for i, (icon, label) in enumerate(tops):
                p.icon(bx + bw - 54 - i * 48, by + 8, 44, icon, label)
            p.text(bx + 14, by + 56, it["time"], face(26), MUTED)
            step = (bw - 16) // 3
            for i, crop in enumerate(it["crops"][:3]):
                cx = bx + 8 + i * step + (step - 48) // 2
                if crop["hot"]:
                    p.box(cx - 3, by + 97, 54, 58, 10, mix(TILE, GOLD, 0.18), GOLD, 3)
                p.icon(cx, by + 101, 48, crop["icon"], crop["name"])
            for i, (icon, label) in enumerate(() if it["crops"] else it.get("icons", ())):
                p.icon(bx + 12 + i * 54, by + 100, 50, icon, label)


@dataclass
class Contests:
    """农业竞赛：[{index, start, sub, ongoing, crops: [{name, icon, hot}]}]，hot 的作物加金色边框。"""

    items: Sequence[dict[str, Any]]
    ROW = 112

    def measure(self, w: int) -> int:
        return len(self.items) * self.ROW - 16

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        left, tile = 486, (w - 486 - 2 * 12) // 3
        for n, it in enumerate(self.items):
            if n:
                p.d.line((x, y - 9, x + w, y - 9), fill=LINE, width=2)
            p.text(x, y + 22, str(it["index"]), face(34, "display"), MUTED)
            p.text(x + 64, y + 6, it["start"], face(36, "display"), XP if it.get("ongoing") else TEXT)
            p.text(x + 64, y + 54, fit(clean(it["sub"]), face(S), left - 80), face(S), XP if it.get("ongoing") else MUTED)
            for i, c in enumerate(it["crops"]):
                cx = x + left + i * (tile + 12)
                p.box(cx, y + 4, tile, 84, 16, mix(TILE, GOLD, 0.18) if c.get("hot") else TILE, GOLD if c.get("hot") else None, 4)
                p.icon(cx + 10, y + 14, 64, c["icon"], c["name"])
                f = _word_face(clean(c["name"]), 26, tile - 94)
                lines = wrap(clean(c["name"]), f, tile - 94, 2)
                for k, ln in enumerate(lines):
                    p.text(cx + 84, y + 46 - len(lines) * 16 + k * 32 - 1, ln, f, GOLD if c.get("hot") else TEXT)
            if not it["crops"]:
                p.text(x + left, y + 28, "作物未公布", face(S), MUTED)
            y += self.ROW


TIER_COLORS = {"bronze": (205, 127, 78), "silver": (190, 200, 216), "gold": GOLD, "platinum": (120, 214, 196), "diamond": (92, 220, 246)}


@dataclass
class Trophies:
    """奖杯，三个一排：[{name, icon, rarity, tier(最高品质，没有时为空), total, cells: [(文字, 品质, 是否获得)]}]，背景用最高品质的颜色。"""

    items: Sequence[dict[str, Any]]
    COLS, H = 3, 216

    def measure(self, w: int) -> int:
        return math.ceil(len(self.items) / self.COLS) * (self.H + 18) - 18

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        cw = (w - 18 * (self.COLS - 1)) // self.COLS
        for i, it in enumerate(self.items):
            cx, cy = x + i % self.COLS * (cw + 18), y + i // self.COLS * (self.H + 18)
            color = TIER_COLORS.get(it["tier"])
            p.box(cx, cy, cw, self.H, 20, mix(PANEL, color, 0.34) if color else mix(PANEL, BG, 0.45), color or EDGE, 4 if color else 2)
            p.box(cx + 18, cy + 18, 112, 112, 18, mix(PANEL, color, 0.12) if color else BG)
            p.picture(cx + 28, cy + 28, 92, it.get("icon"), it["name"], grey=not color)
            room = cw - 112 - 54
            f = _word_face(clean(it["name"]), 32, room)
            lines = wrap(clean(it["name"]), f, room, 2)
            top = cy + (22 if len(lines) == 2 else 38)
            for n, ln in enumerate(lines):
                p.text(cx + 148, top + n * 36, ln, f, mix(RARITY.get(it.get("rarity") or "", TEXT), TEXT, 0.3) if color else MUTED)
            p.text(cx + 148, top + len(lines) * 36 + 4, clean(it["note"]), face(S), TEXT if color else MUTED)
            step = (cw - 36) // len(it["cells"])
            for n, (text, tier, have) in enumerate(it["cells"]):
                bx, tint = cx + 18 + n * step, TIER_COLORS[tier]
                p.box(bx, cy + 150, step - 8, 48, 12, mix(PANEL, BG, 0.55), tint if have else None, 2)
                small = next((g for g in (face(k, "display") for k in range(28, 15, -1)) if g.length(text) <= step - 18), face(16, "display"))
                p.text(bx + (step - 8 - small.length(text)) // 2, cy + 174 - round(small.size * 0.62), text, small, tint if have else mix(MUTED, PANEL, 0.45))


@dataclass
class Slots:
    """紧凑的小格子，四个一排：[{name, sub, icon, state(True 完成、False 未完成、None 未知)}]。"""

    items: Sequence[dict[str, Any]]
    cols: int = 4
    H = 82

    def measure(self, w: int) -> int:
        return math.ceil(len(self.items) / self.cols) * (self.H + 12) - 12

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        cw = (w - 12 * (self.cols - 1)) // self.cols
        for i, it in enumerate(self.items):
            cx, cy = x + i % self.cols * (cw + 12), y + i // self.cols * (self.H + 12)
            color = {True: XP, False: RED}.get(it["state"], MUTED)
            p.box(cx, cy, cw, self.H, 14, mix(TILE, color, 0.12))
            p.box(cx, cy + 14, 6, self.H - 28, 3, color)
            p.picture(cx + 16, cy + 11, 60, it.get("icon"), it["name"], grey=it["state"] is False)
            room = cw - 98
            f = next((g for g in (face(n, "strong") for n in range(28, 17, -1)) if g.length(clean(it["name"])) <= room), face(18, "strong"))
            tint = TEXT if it["state"] else MUTED
            if f.length(clean(it["name"])) > room:  # 太长的名字写成两行，不截断
                small = face(21, "strong")
                for n, ln in enumerate(wrap(clean(it["name"]), small, room, 2)):
                    p.text(cx + 88, cy + 3 + n * 24, ln, small, tint)
                p.text(cx + 88, cy + 54, fit(clean(it["sub"]), face(18), room), face(18), MUTED)
                continue
            p.text(cx + 88, cy + 24 - f.size // 2, clean(it["name"]), f, tint)
            g = next((g for g in (face(n) for n in range(24, 17, -1)) if g.length(clean(it["sub"])) <= room), face(18))
            p.text(cx + 88, cy + 57 - g.size // 2, fit(clean(it["sub"]), g, room), g, MUTED)


@dataclass
class Year:
    """一年的进度：四季各一种颜色，每一季分成 Early、中间、Late 三格，白线是现在。"""

    title: str
    pct: float
    left: str = ""
    right: str = ""
    SEASONS = (("春 Spring", (122, 214, 108)), ("夏 Summer", (255, 206, 74)), ("秋 Autumn", (240, 132, 62)), ("冬 Winter", (124, 200, 250)))
    GAP, WIDE = 6, 16  # 同一季的格子之间、两季之间

    def measure(self, w: int) -> int:
        return 212

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        value = f"{self.pct:.0f}%"
        vw = p.text(x + w, y - 6, value, face(60, "display"), TEXT, right=True)
        title = clean(self.title)
        f = next((g for g in (face(n, "strong") for n in range(44, 27, -2)) if g.length(title) <= w - vw - 24), face(28, "strong"))
        p.text(x, y + 28 - f.size // 2 - 4, title, f)
        cell, at = (w - 3 * self.WIDE - 8 * self.GAP) / 12, self.pct / 100 * 12
        now = x
        for i in range(12):
            name, color = self.SEASONS[i // 3]
            cx, done = x + i * (cell + self.GAP) + i // 3 * (self.WIDE - self.GAP), max(0.0, min(1.0, at - i))
            left, width = round(cx), round(cell)
            p.box(left, y + 80, width, 40, 10, mix(TRACK, color, 0.3))
            if done:
                fill = Image.new("RGB", (width, 40), color)
                ImageDraw.Draw(fill).rectangle((0, 0, width, 13), fill=mix(color, (255, 255, 255), 0.28))
                mask = _mask(width, 40, 10).copy()
                mask.paste(0, (round(width * done), 0, width, 40))
                p.img.paste(fill, (left, y + 80), mask)
                now = left + round(width * done)
            if i % 3 == 0:
                p.text(left + 2, y + 128, name, face(S, "strong"), color)
        p.box(min(now, x + w - 4) - 4, y + 72, 8, 56, 4, TEXT)
        right = clean(self.right)
        rw = p.text(x + w, y + 174, right, face(S), MUTED, right=True)
        p.text(x, y + 174, fit(clean(self.left), face(S), w - rw - 20), face(S), MUTED)


@dataclass
class Bag:
    """照游戏里的格子排列的物品，一排 9 格：[{icon, name, rarity, count} 或 None(空格子)]。每格一个小圆角矩形，边框是稀有度的颜色。"""

    items: Sequence[dict[str, Any] | None]
    COLS, GAP = 9, 12

    def _size(self, w: int) -> int:
        return (w - self.GAP * (self.COLS - 1)) // self.COLS

    def measure(self, w: int) -> int:
        return math.ceil(len(self.items) / self.COLS) * (self._size(w) + self.GAP) - self.GAP

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        s = self._size(w)
        for i, it in enumerate(self.items):
            cx, cy = x + i % self.COLS * (s + self.GAP), y + i // self.COLS * (s + self.GAP)
            if it is None:
                p.box(cx, cy, s, s, 20, mix(PANEL, BG, 0.5), EDGE, 2)
                continue
            color = RARITY.get(it["rarity"], MUTED)
            p.box(cx, cy, s, s, 20, mix(TILE, color, 0.14), color, 4)
            p.picture(cx + 18, cy + 18, s - 36, it["icon"], it["name"])
            if it["count"] > 1:
                p.text(cx + s - 12, cy + s - 46, str(it["count"]), face(38, "display"), TEXT, right=True, shadow=INK)


@dataclass
class Worn:
    """穿在身上的物品，每件一个圆角矩形，由上往下：[{icon, name, rarity, stars, slot(没有穿时写的部位)}]。"""

    items: Sequence[dict[str, Any]]
    H = 134

    def measure(self, w: int) -> int:
        return len(self.items) * (self.H + 14) - 14

    def draw(self, p: Pen, x: int, y: int, w: int) -> None:
        for it in self.items:
            color = RARITY.get(it.get("rarity") or "")
            p.box(x, y, w, self.H, 22, mix(TILE, color, 0.1) if color else mix(PANEL, BG, 0.5), color or EDGE, 4 if color else 2)
            if not it.get("icon"):
                p.text(x + 28, y + self.H // 2 - 20, f"{it['slot']}：无", face(M), MUTED)
                y += self.H + 14
                continue
            p.picture(x + 18, y + 20, 84, it["icon"], it["name"])
            room, name = w - 142, clean(it["name"])
            f = _word_face(name, 34, room)
            lines, stars = wrap(name, f, room, 2), int(it.get("stars") or 0)
            top = y + (self.H - len(lines) * 38 - (32 if stars else 0)) // 2 - 2
            for n, ln in enumerate(lines):
                p.text(x + 122, top + n * 38, ln, f, color or TEXT)
            if stars:
                p.stars(x + 122, top + len(lines) * 38 + 6, stars)
            y += self.H + 14


def _glyphs() -> dict[str, tuple[str, int, int]]:
    """Hypixel 资源包的小图示：字 → (图集, 第几栏, 第几行)。"""
    return {ch: (name, x, y) for name, rows in load("glyphs")["sheets"].items() for y, row in enumerate(rows) for x, ch in enumerate(row) if ch != "\0"}


def _codes(line: str) -> list[tuple[str, Any, str]]:
    """一行带 § 代码的文字 → [(文字, 颜色, 样式)]，规则和游戏里相同：换颜色时样式取消。"""
    names, out, color, style = list(load("game")["colors"]), [], mc_color("white"), ""
    for i, part in enumerate(re.split(r"§(.)", line)):
        if i % 2 == 0:
            out += [(part, color, style)] if part else []
        elif (code := part.lower()) in "0123456789abcdef":
            color, style = mc_color(names[int(code, 16)]), ""
        elif code == "r":
            color, style = mc_color("white"), ""
        elif code in "klmno":
            style += code
    return out


@dataclass
class Tooltip:
    """游戏里鼠标指在物品上的说明框：lines 是名称和说明原文（带 § 代码）。边框用 Hypixel 资源包的贴图，按稀有度不同；没有下载到时画相同颜色的线。"""

    lines: list[str]
    rarity: str = ""
    note: str = ""  # 框的下面
    K, EDGE = 4, 24  # 游戏里的一个像素画成几个；贴图四角不拉伸的大小
    STYLES = {"divine": "SUPREME", "ultimate": "VERY_SPECIAL"}

    def _frame(self) -> str:
        return f"TOOLTIP_{self.STYLES.get(self.rarity, self.rarity.upper() or 'COMMON')}"

    def needs(self) -> set[str]:
        text, glyphs = "".join(self.lines), _glyphs()
        return {self._frame(), *(f"GLYPHS_{glyphs[ch][0]}" for ch in set(text) if ch in glyphs)}

    def _line(self, d: ImageDraw.ImageDraw | None, img: Image.Image | None, assets: Assets, x: int, y: int, line: str) -> int:
        """画一行，返回宽度；d 是空的时只量宽度。"""
        k, f, glyphs, start = self.K, face(36), _glyphs(), x
        for text, color, style in _codes(line):
            begin, bold = x, k if "l" in style else 0
            for n, ch in enumerate(text):
                sheet = assets.icons.get(f"GLYPHS_{glyphs[ch][0]}") if ch in glyphs else None
                if sheet is not None:
                    _, cx, cy = glyphs[ch]
                    one = sheet.crop((cx * 7, cy * 7, cx * 7 + 7, cy * 7 + 7))
                    wide = (one.getchannel("A").getbbox() or (0, 0, 3, 0))[2]
                    if img is not None:
                        mask = one.getchannel("A").resize((7 * k, 7 * k), Image.Resampling.NEAREST)
                        tint = ImageChops.multiply(one.convert("RGB"), Image.new("RGB", (7, 7), color)).resize(mask.size, Image.Resampling.NEAREST)
                        img.paste(mix((0, 0, 0), color, 0.25), (x + k, y + k), mask)
                        img.paste(tint, (x, y), mask)
                    x += (wide + 1) * k + bold
                    continue
                if "k" in style and ch != " ":  # 游戏里会一直变的乱码
                    same = [c for c in "ABCDEFGHJKLMNOPQRSTUVWXYZ0123456789#$%&?" if f.length(c) == f.length(ch)]
                    ch = same[(n * 7 + 29) % len(same)] if same else ch
                if d is not None and ch != " ":
                    for off, ink in ((k, mix((0, 0, 0), color, 0.25)), (0, color)):
                        for more in {0, bold}:
                            if "o" in style:
                                _slanted(img, f, ch, x + off + more, y + off + 7 * k, ink)
                            else:
                                f.draw(d, x + off + more, y + off + 7 * k, ch, ink)
                x += f.length(ch) + (bold if f.length(ch) else 0)
            if d is not None:
                for code, at in (("m", 3), ("n", 8)):
                    if code in style:
                        d.rectangle((begin, y + at * k, x - 1, y + (at + 1) * k - 1), fill=color)
        return x - start

    def image(self, assets: Assets, asked: str) -> Image.Image:
        k, small = self.K, face(S)
        foot = [clean(t) for t in (self.note, asked) if t]
        with theme.using("minecraft"):
            text_w = max([40 * k, *(self._line(None, None, assets, 0, 0, ln) for ln in self.lines)])
            w, h = text_w + 24 * k, (len(self.lines) * 10 + (2 if len(self.lines) > 1 else 0) + 22) * k
            full = max(w, *(small.length(t) + 48 for t in foot))
            img = Image.new("RGB", (full, h + len(foot) * 40 + 16), BG)
            left = (full - w) // 2
            self._back(img, assets.icons.get(self._frame()), left, w, h)
            d, y = ImageDraw.Draw(img), 12 * k
            for i, ln in enumerate(self.lines):
                self._line(d, img, assets, left + 12 * k, y, ln)
                y += (12 if i == 0 else 10) * k
        p = Pen(img, assets)
        for i, t in enumerate(foot):
            p.text((full - small.length(t)) // 2, h + i * 40, t, small, MUTED)
        return img

    def _back(self, img: Image.Image, frame: Image.Image | None, x: int, w: int, h: int) -> None:
        k, b = self.K, self.EDGE
        if frame is None:
            color = RARITY.get(self.rarity, RARITY["common"])
            d = ImageDraw.Draw(img)
            d.rectangle((x + 4 * k, 4 * k, x + w - 4 * k - 1, h - 4 * k - 1), fill=(13, 29, 43))
            d.rectangle((x + 5 * k, 5 * k, x + w - 5 * k - 1, h - 5 * k - 1), outline=color, width=k)
            return
        side = min(b * k, w // 2, h // 2)  # 很矮的框放不下整个角落时，只取角落外侧的部分
        cut, size = side // k, frame.width
        spans = lambda total: ((0, cut, 0, side), (b, size - b, side, total - side), (size - cut, size, total - side, total))  # noqa: E731
        for sx0, sx1, dx0, dx1 in spans(w):
            for sy0, sy1, dy0, dy1 in spans(h):
                if dx1 > dx0 and dy1 > dy0:
                    part = frame.crop((sx0, sy0, sx1, sy1)).resize((dx1 - dx0, dy1 - dy0), Image.Resampling.NEAREST)
                    img.paste(part, (x + dx0, dy0), part)


def _slanted(img: Image.Image, f: Any, ch: str, x: int, base: int, ink: Any) -> None:
    """斜体字：上面往右、下面往左。"""
    size = f.size
    mask = Image.new("L", (size * 2, size * 2))
    f.draw(ImageDraw.Draw(mask), size // 2, round(size * 1.3), ch, 255)
    mask = mask.transform(mask.size, Image.Transform.AFFINE, (1, 0.25, -0.25 * size * 0.9, 0, 1, 0))
    img.paste(ink, (x - size // 2, base - round(size * 1.3)), mask)


@dataclass
class Section:
    """一个面板。half=True 时占半边宽度，自动排进较短的一栏。"""

    title: str
    blocks: Sequence[Any]
    aside: str = ""  # 标题右边的小字
    note: str = ""  # 紧跟在标题后面的小字
    value: str = ""  # 标题右边的大数字
    value_color: Any = GOLD
    icon: str | None = None
    half: bool = False


@dataclass
class Card:
    title: str  # 卡片讲的是什么，例如「总资产」
    sub: str = ""
    sections: Sequence[Section] = field(default_factory=list)
    footer: str = ""  # 可以用换行分成几行
    corner: str = ""  # 标题栏右下角的小字，玩家卡片用来写存档名
    player: str = ""  # 玩家的真实 ID；写了就会显示头像、等级、称号和在线状态
    uuid: str | None = None
    level: int | None = None  # SkyBlock 等级
    emblem: tuple[str, Any] | None = None  # 玩家在 ID 后面的徽章：(符号, 颜色)
    icon: str | None = None  # 物品卡片：标题旁边的图标
    rarity: str = ""  # 物品卡片：标题用稀有度的颜色
    caption: str = ""  # 市长卡片：icon 写 MAYOR_名字，画成大头像，标题下面再写这一行
    scene: str = "island"  # 标题的背景，见 scenes.py：island 空岛（SkyBlock）、minecraft、castle（Hypixel），小游戏用它的 key
    status: bool = True  # 玩家卡片：标题里显示 Hypixel 称号和在线状态
    tag: tuple[str, Any] | None = None  # 标题后面另一种颜色的文字：(文字, 颜色)，公会标签用
    tooltip: Tooltip | None = None  # 写了就只画这个物品说明框，没有标题栏


# ---------- 标题区 ----------
SKY, RIBBON = 214, 64
HEADER = SKY + RIBBON


def _status_text(who: dict[str, Any]) -> str:
    if who.get("status") == "online":
        names = load("game")
        game = names["games"].get(str(who.get("game") or ""), str(who.get("game") or "").replace("_", " ").title())
        area = names["areas"].get(str(who.get("mode") or ""), str(who.get("mode") or "").replace("_", " ").title()) if game == "SkyBlock" else ""
        return "在线，" + " ".join(x for x in (game, area) if x) if game else "在线"
    if who.get("status") == "offline" and who.get("last_logout"):
        return f"离线，{fmt_time(from_ms(who['last_logout']))} 下线"
    return STATUS.get(who.get("status") or "unknown", STATUS["unknown"])[1]


def _plus_colors(rank: dict[str, Any]) -> tuple[Any, Any]:
    """称号右半边：背景就是加号的颜色，加号再调亮或调暗到看得清。"""
    back = mc_color(rank.get("plus_color"))
    return back, mix(back, INK, 0.78) if _light(back) > 105 else mix(back, (255, 255, 255), 0.82)


def _header_h(card: Card) -> int:
    """标题栏的高度：没有状态和说明要写时，不留下面那一条。"""
    return HEADER if card.sub or card.corner or (card.player and card.status) else SKY


def _header(p: Pen, card: Card) -> None:
    with theme.using(theme.HEADER):
        _draw_header(p, card)


def _draw_header(p: Pen, card: Card) -> None:
    who, name = p.assets.who, clean(card.player)
    back = Image.new("RGB", (W, SKY))
    scenes.draw(back, name or clean(card.title), card.scene)
    p.img.paste(back, (0, 0))
    if _header_h(card) == HEADER:
        p.d.rectangle((0, SKY, W, HEADER), fill=PANEL)
    p.d.rectangle((0, SKY, W, SKY + 2), fill=EDGE)
    x, room, white, dark = PAD, W - PAD - 290, (255, 255, 255), (18, 18, 40)
    left = clean(card.sub)
    if name:
        head = p.assets.heads.get(str(card.uuid or ""))
        p.head(x, 34, 148, head, name)
        if card.status:
            dot = STATUS.get(who.get("status") or "unknown", STATUS["unknown"])[0]
            p.box(x + 148 - 30, 34 + 148 - 30, 46, 46, 23, INK)
            p.box(x + 148 - 23, 34 + 148 - 23, 32, 32, 16, dot)
        x += 148 + 40
        cx, y, h = x, 46, 64
        if card.level is not None:
            back = mc_color(level_color(card.level))
            cx += p.pill(cx, y, h, [(str(card.level), back, INK if _light(back) > 130 else white)]) + 14
        rank = who.get("rank") if card.status else None
        if rank:
            back = mc_color(rank.get("back") or rank.get("color"))  # back：标签的底色和 ID 的颜色不同时才写
            parts = [(rank["text"], back, mc_color(rank["text_color"]) if rank.get("text_color") else INK if _light(back) > 130 else white)]
            if rank.get("plus"):
                parts.append((rank["plus"], *_plus_colors(rank)))
            cx += p.pill(cx, y, h, parts) + 20
        size, badge = 62, f" {card.emblem[0]}" if card.emblem else ""
        while size > 34 and face(size, "strong").length(name + badge) > room - cx:
            size -= 2
        f = face(size, "strong")  # ID 和左边的标签按同一条中线对齐
        ty = y + (h + f.cap("H")) // 2 - round(f.size * 0.98)
        cx += p.text(cx, ty, fit(name, f, room - cx - f.length(badge)), f, white, shadow=dark)
        if card.emblem:
            p.text(cx + f.length("n") // 2, ty, card.emblem[0], f, card.emblem[1], shadow=dark)
        p.text(x, 126, fit(clean(card.title), face(44, "strong"), room - x), face(44, "strong"), white, shadow=dark)
        left = "，".join(t for t in (_status_text(who) if card.status else "", left) if t)
    elif card.caption:  # 和玩家卡片同样的位置
        p.head(x, 34, 148, p.assets.icons.get(str(card.icon or "")), card.title)
        x += 148 + 40
        p.text(x, 42, fit(clean(card.title), face(62, "strong"), room - x), face(62, "strong"), white, shadow=dark)
        p.text(x, 126, fit(clean(card.caption), face(44, "strong"), room - x), face(44, "strong"), white, shadow=dark)
    else:
        if card.icon:
            p.icon(x, 40, 136, card.icon, card.title, RARITY.get(card.rarity))
            x += 166
        title, size, tag = clean(card.title), 66, clean(card.tag[0]) if card.tag else ""
        whole = f"{title} {tag}" if tag else title
        while size > 40 and face(size, "strong").length(whole) > room - x:
            size -= 2
        lines = wrap(title, face(size, "strong"), room - x, 2)
        if tag and (len(lines) > 1 or face(size, "strong").length(whole) > room - x):  # 放不下时标签自己一行
            lines = [fit(title, face(size, "strong"), room - x), ""]
        y = SKY // 2 - len(lines) * round(size * 1.2) // 2
        for ln in lines:
            if card.rarity in RARITY:  # 白天的天空是蓝色的，蓝色的字要描边才看得清
                for dx, dy in ((-3, 0), (3, 0), (0, -3), (0, 3), (-2, -2), (2, -2), (-2, 2), (2, 2)):
                    p.text(x + dx, y + dy, ln, face(size, "strong"), dark)
            end = x + (p.text(x, y, ln, face(size, "strong"), RARITY.get(card.rarity, white), shadow=dark) if ln else 0)
            if tag and ln is lines[-1]:
                p.text(end + (face(size, "strong").length(" ") if ln else 0), y, tag, face(size, "strong"), card.tag[1], shadow=dark)
            y += round(size * 1.2)
    corner = clean(card.corner)
    cw = p.text(W - PAD, SKY + 16, corner, face(S), TEXT, right=True) if corner else 0
    p.text(PAD, SKY + 16, fit(left, face(S), W - PAD * 2 - cw - 30), face(S), MUTED)


@dataclass
class _Panel:
    sec: Section
    x: int
    y: int
    w: int
    h: int
    note_below: bool = False


def _note_fits(sec: Section, w: int) -> bool:
    """标题后面的小字能不能和标题写在同一行。"""
    if not sec.note:
        return True
    right = face(50, "display").length(clean(sec.value)) + 20 if sec.value else face(S).length(clean(sec.aside)) + 20 if sec.aside else 0
    return (78 if sec.icon is not None else 0) + face(L, "strong").length(clean(sec.title)) + 16 + face(S).length(clean(sec.note)) <= w - right


def _plan(card: Card) -> tuple[list[_Panel], int]:
    """排好每个面板的位置，返回 (面板, 内容底部)。"""
    y0 = _header_h(card) + GAP
    cols, last, out = [y0, y0], [None, None], []
    half = (W - PAD * 2 - GAP) // 2
    halves = [s for s in card.sections if s.half]
    note_below = not all(_note_fits(s, half - INSET * 2) for s in halves)  # 有一个放不下就全部另起一行，看起来才整齐

    def level() -> None:
        """两栏高度相差不多时补齐，让底边对齐。"""
        low, high = sorted((0, 1), key=lambda i: cols[i])
        if last[low] is not None and 0 < cols[high] - cols[low] <= 300:
            last[low].h += cols[high] - cols[low]
            cols[low] = cols[high]

    sizes = []
    for sec in card.sections:
        blocks = [b for b in sec.blocks if b is not None]
        w = half if sec.half else W - PAD * 2
        below = note_below and bool(sec.note) if sec.half else not _note_fits(sec, w - INSET * 2)
        h = INSET * 2 - 8 + (0 if not sec.title else 106 if below else 70) + sum(b.measure(w - INSET * 2) for b in blocks) + 28 * (len(blocks) - 1)
        sizes.append((w, h, below))
    sides = [s for wide, run in groupby(zip(card.sections, sizes), key=lambda x: not x[0].half) for s in ([0] * len(list(run)) if wide else _sides([size[1] for _, size in run]))]
    for sec, (w, h, below), c in zip(card.sections, sizes, sides):
        if sec.half:
            panel = _Panel(sec, PAD + c * (half + GAP), cols[c], w, h, below)
            cols[c] += h + GAP
            last[c] = panel
        else:
            level()
            panel = _Panel(sec, PAD, max(cols), w, h, below)
            cols = [panel.y + h + GAP] * 2
            last = [None, None]
        out.append(panel)
    level()
    return out, max(cols)


def _sides(heights: list[int]) -> list[int]:
    """连续的半宽面板各放在哪一栏。平常依次排进较短的一栏；两栏会差很多时，换成高度最接近的分法。"""
    cols, plain = [0, 0], []
    for h in heights:
        c = 0 if cols[0] <= cols[1] else 1
        cols[c] += h + GAP
        plain.append(c)
    if abs(cols[0] - cols[1]) <= 120 or len(heights) > 10:
        return plain
    total = sum(h + GAP for h in heights)
    return min(([0, *rest] for rest in product((0, 1), repeat=len(heights) - 1)), key=lambda s: abs(total - 2 * sum(h + GAP for h, c in zip(heights, s) if c)))


def _panel(p: Pen, at: _Panel) -> None:
    sec, inner = at.sec, at.w - INSET * 2
    p.box(at.x, at.y, at.w, at.h, 24, PANEL, EDGE)
    x, y = at.x + INSET, at.y + INSET - 4
    if sec.title:
        tx, right = x, x + inner
        if sec.value:
            right -= p.text(right, y - 4, clean(sec.value), face(50, "display"), sec.value_color, right=True) + 20
        elif sec.aside:
            right -= p.text(right, y + 9, clean(sec.aside), face(S), MUTED, right=True) + 20
        if sec.icon is not None:
            p.icon(tx, y - 8, 60, sec.icon, sec.title)
            tx += 78
        f = face(L, "strong")
        title = clean(sec.title)
        tx += p.text(tx, y, fit(title, f, right - tx), f) + 16
        if at.note_below:
            start = x + (78 if sec.icon is not None else 0)
            p.text(start, y + 52, fit(clean(sec.note), face(S), x + inner - start), face(S), MUTED)
            y += 36
        elif sec.note:
            p.text(tx, y + 11, clean(sec.note), face(S), MUTED)
        y += 70
    if len(sec.blocks) == 1 and isinstance(sec.blocks[0], Picture):  # 面板被拉高时图片放在中间
        y += max(0, at.y + at.h - INSET - y - sec.blocks[0].measure(inner)) // 2
    for block in sec.blocks:
        if block is not None:
            block.draw(p, x, y, inner)
            y += block.measure(inner) + 28


def needs(card: Card) -> tuple[set[str], set[str]]:
    """这张卡片用到的 (物品 ID, 玩家 UUID)。"""
    icons, heads = {card.icon} if card.icon else set(), {str(card.uuid)} if card.player and card.uuid else set()
    icons |= card.tooltip.needs() if card.tooltip else set()
    for sec in card.sections:
        icons |= {sec.icon} if sec.icon else set()
        for block in sec.blocks:
            icons |= {str(block.icon)} if getattr(block, "icon", None) else set()  # Level 的大图标
            for it in getattr(block, "items", ()):
                if isinstance(it, dict):
                    icons |= {str(it["icon"])} if it.get("icon") else set()
                    icons |= {str(i) for i, _ in (*it.get("tops", ()), *it.get("icons", ()))} | {str(c["icon"]) for c in it.get("crops", ())}
                    heads |= {str(it["uuid"])} if it.get("uuid") else set()
    return icons, heads


def _shrink(img: Image.Image, colors: int = 128) -> Image.Image:
    """减少颜色，图片大小约三分之一，比缩小或转 JPEG 更小也更清楚。

    面积小的颜色（例如只出现一次的粉色数字）会被自动减色并成灰色，所以先把纯色的文字颜色留下来，其余的再自动选。
    """
    keep: list[Any] = []
    for count, c in sorted(img.getcolors(1 << 24) or [], reverse=True):
        if count < 60 or len(keep) == colors // 2:
            break
        if all(sum((a - b) ** 2 for a, b in zip(c, k)) > 600 for k in keep):
            keep.append(c)
    auto = img.quantize(colors - len(keep), method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    palette = Image.new("P", (1, 1))
    palette.putpalette([v for c in keep for v in c] + (auto.getpalette() or [])[: (colors - len(keep)) * 3])
    return img.quantize(palette=palette, dither=Image.Dither.NONE)


def render(card: Card, assets: Assets | None = None, compress: bool = False) -> bytes:
    asked = f"查询时间 {now_local():%Y-%m-%d %H:%M:%S}（{zone_name()}）"
    if card.tooltip:
        return _png(card.tooltip.image(assets or Assets(), asked), compress)
    panels, y = _plan(card)
    foot = [ln for part in (*card.footer.split("\n"), asked) for ln in wrap(clean(part), face(S), W - PAD * 2, 2)]
    img = Image.new("RGB", (W, y + len(foot) * 42 + 22), BG)
    p = Pen(img, assets)
    _header(p, card)
    for panel in panels:
        _panel(p, panel)
    for i, ln in enumerate(foot):
        p.text(PAD + 4, y + i * 42, ln, face(S), MUTED)
    return _png(img, compress)


def _png(img: Image.Image, compress: bool) -> bytes:
    buf = io.BytesIO()
    if compress:
        img = _shrink(img)
    img.save(buf, format="PNG", compress_level=8 if compress else 5)
    return buf.getvalue()

"""卡片字体。每套字体是 fonts/ 里的一个 JSON，后台「设置」可以选择。

新增一套字体：把字体文件和一个 JSON 放进 fonts/，不用改代码。JSON 的写法见 fonts/README.md。
三种用途：text 正文、strong 标题和名字、display 数字；每种都分成英文字体 en 和中文字体 cn，逐字选用。
"""

from __future__ import annotations

import json
import math
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import ImageDraw, ImageFont

_DIR = Path(__file__).parent / "fonts"
DEFAULT = "default"
HEADER = "minecraft"  # 标题栏固定用这套，和后台选的字体无关
SYMBOL = {"file": "CardSymbol.ttf", "grid": 16, "bold": 0}  # 每套字体都没有的特殊符号，例如 Hypixel 工作人员的 ዞ
_current: ContextVar[str] = ContextVar("card_font", default=DEFAULT)


@lru_cache(maxsize=1)
def themes() -> dict[str, dict[str, Any]]:
    """全部字体：{编号: 设置}，按 order 排列。读不了的 JSON 会忽略。"""
    found = {}
    for path in _DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if all((_DIR / spec["file"]).exists() for role in ("text", "strong", "display") for spec in data["roles"][role].values()):
                found[path.stem] = data
        except (ValueError, KeyError, OSError):
            continue
    return dict(sorted(found.items(), key=lambda kv: (kv[1].get("order", 99), kv[0])))


def choices() -> list[dict[str, str]]:
    return [{"value": k, "label": v["name"]} for k, v in themes().items()]


def use(name: str) -> None:
    """选择接下来使用的字体（只影响目前的任务）。没有这套字体时用默认的。"""
    _current.set(name if name in themes() else DEFAULT)


@contextmanager
def using(name: str) -> Iterator[None]:
    """暂时换一套字体，离开后恢复。"""
    before = _current.get()
    use(name)
    try:
        yield
    finally:
        _current.set(before)


@lru_cache(maxsize=128)
def _load(file: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(_DIR / file), size=size)


@lru_cache(maxsize=16)
def _blank(file: str) -> bytes:
    return bytes(_load(file, 20).getmask("\uffff"))


@lru_cache(maxsize=16384)
def _has(file: str, ch: str) -> bool:
    return ch == " " or bytes(_load(file, 20).getmask(ch)) != _blank(file)


class Face:
    """一个用途的一个字号。文字按字符分给英文或中文字体，并统一对齐基线。"""

    def __init__(self, roles: dict[str, Any], size: int) -> None:
        self.size = size
        self._parts = {}
        for lang in ("en", "cn", "symbol"):
            spec = SYMBOL if lang == "symbol" else roles.get(lang) or roles["cn"]
            px, grid = size * spec.get("scale", 1.0), spec.get("grid")
            if grid:  # 点阵字体要用整数倍，否则笔画粗细不一
                px = max(1, round(px / grid)) * grid
            dot = px / grid if grid else 0
            self._parts[lang] = (_load(spec["file"], round(px)), spec["file"], round(dot * spec.get("bold", 0)))
        # 排版时同一段文字要量好几次（换行、对齐、画），记住结果
        self.runs = lru_cache(maxsize=512)(self._runs)
        self.length = lru_cache(maxsize=512)(self._length)
        self.clean = lru_cache(maxsize=512)(self._clean)

    def _lang(self, ch: str) -> str | None:
        """0x2000 以前是英文、数字和西文符号，优先用英文字体。"""
        order = ("en", "cn") if ord(ch) < 0x2000 else ("cn", "en")
        return next((lang for lang in (*order, "symbol") if _has(self._parts[lang][1], ch)), None)

    def _runs(self, text: str) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for ch in text:
            lang = out[-1][0] if ch == " " and out else self._lang(ch)
            if lang is None:
                continue
            if out and out[-1][0] == lang:
                out[-1] = (lang, out[-1][1] + ch)
            else:
                out.append((lang, ch))
        return out

    def _length(self, text: str) -> int:
        return math.ceil(sum(self._parts[lang][0].getlength(part) for lang, part in self.runs(text)))

    def _clean(self, text: str) -> str:
        return " ".join("".join(ch for ch in text if ch.isspace() or not unicodedata.combining(ch) and self._lang(ch)).split())

    def cap(self, text: str = "H") -> int:
        """文字高出基线多少。要和旁边的东西垂直居中时，基线 = 中线 + cap / 2。"""
        return max((-self._parts[lang][0].getbbox({"cn": "国", "symbol": "ዞ"}.get(lang, "H"), anchor="ls")[1] for lang, _ in self.runs(text)), default=self.size)

    def ink(self, text: str) -> tuple[int, int]:
        """笔画的左右边界，不含字体在两边留的空隙。"""
        x, left, right = 0.0, None, 0.0
        for lang, part in self.runs(text):
            font, _, bold = self._parts[lang]
            mask, (off, _) = font.getmask2(part, anchor="ls")
            box = mask.getbbox()
            if box:
                left = x + off + box[0] if left is None else left
                right = x + off + box[2] + bold
            x += font.getlength(part)
        return round(left or 0), math.ceil(right)

    def draw(self, d: ImageDraw.ImageDraw, x: float, base: float, text: str, fill: Any) -> None:
        for lang, part in self.runs(text):
            font, _, bold = self._parts[lang]
            for off in range(bold + 1):
                d.text((round(x) + off, base), part, font=font, fill=fill, anchor="ls")
            x += font.getlength(part)


@lru_cache(maxsize=256)
def _face(theme: str, role: str, size: int) -> Face:
    return Face(themes()[theme]["roles"][role], size)


def face(size: int, role: str = "text") -> Face:
    return _face(_current.get(), role, size)


def clean(value: Any) -> str:
    """去掉表情和字体里没有的字符，避免画成方块。"""
    return face(28, "strong").clean(str("" if value is None else value))

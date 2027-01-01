"""后台预览用的假玩家：头像和称号都是编的，不会联网查真实玩家。"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from PIL import Image

from app.renderer import skin
from app.renderer.engine import Assets, Card, needs

WHO = {"rank": {"text": "MVP", "plus": "++", "color": "gold", "plus_color": "dark_green"}, "status": "online", "game": "SKYBLOCK", "mode": "dynamic", "last_logout": None}
_FACE = ["33333333", "33333333", "31111113", "11111111", "12511521", "11144111", "11666611", "11111111"]
_HAT = ["77777777", "77777777", "77777777", "7.7..7.7", "7......7", "7......7", "........", "........"]
_COLORS = {"1": (240, 200, 170), "2": (250, 250, 250), "3": (92, 62, 44), "4": (222, 172, 144), "5": (56, 88, 150), "6": (196, 112, 104), "7": (64, 150, 130)}


@lru_cache(maxsize=4)
def _head(tint: int) -> Image.Image:
    tex = Image.new("RGBA", (64, 64))
    shift = [(64, 150, 130), (176, 84, 120), (92, 100, 190), (200, 140, 60)][tint]
    for at, rows in ((8, _FACE), (40, _HAT)):
        for y, row in enumerate(rows):
            for x, c in enumerate(row):
                if c != ".":
                    base = shift if c == "7" else _COLORS[c]
                    k = 1 - ((x * 7 + y * 3) % 4) * 0.05
                    tex.putpixel((at + x, 8 + y), (*(int(v * k) for v in base), 255))
    return skin.face(tex)


@lru_cache(maxsize=1)
def _skin() -> Image.Image:
    """一张编出来的皮肤：绿帽子、白上衣、蓝裤子。"""
    tex = Image.new("RGBA", (64, 64))
    for box, color in (((0, 0, 32, 16), (92, 62, 44)), ((16, 16, 40, 32), (232, 226, 210)), ((40, 16, 56, 32), (232, 226, 210)), ((32, 48, 48, 64), (232, 226, 210)), ((0, 16, 16, 32), (58, 78, 128)), ((16, 48, 32, 64), (58, 78, 128))):
        tex.paste((*color, 255), box)
    for x in (40, 32):
        tex.paste((240, 200, 170, 255), (x, 29 if x == 40 else 61, x + 16, 32 if x == 40 else 64))
    for y, row in enumerate(_FACE):
        for x, c in enumerate(row):
            tex.putpixel((8 + x, 8 + y), (*_COLORS[c], 255))
    tex.paste((64, 150, 130, 255), (32, 0, 64, 11))
    return tex


@lru_cache(maxsize=1)
def _capes() -> list[Image.Image]:
    out = []
    for color, mark in (((150, 40, 60), (240, 190, 90)), ((70, 120, 60), (200, 230, 140)), ((230, 150, 180), (255, 235, 240)), ((50, 60, 130), (180, 200, 255)), ((60, 60, 70), (230, 120, 60))):
        tex = Image.new("RGBA", (64, 32), (*color, 255))
        tex.paste((*mark, 255), (4, 5, 8, 12))
        out.append(tex)
    return out


def context(key: str, ctx: dict[str, Any]) -> dict[str, Any]:
    """补上不能写进示例数据的图片：皮肤模型和披风。"""
    if key not in ("mc.result", "hypixel.result"):
        return ctx
    figure = [skin.model(_skin(), False, _capes()[0], back, 520 if key == "mc.result" else 640) for back in ((False, True) if key == "mc.result" else (False,))]
    both = Image.new("RGBA", (figure[0].width * len(figure), figure[0].height))
    for i, one in enumerate(figure):
        both.paste(one, (one.width * i, 0))
    capes = [{**c, "image": skin.cape_face(_capes()[i % 5])} for i, c in enumerate(ctx.get("capes") or [])]
    return {**ctx, "figure": both, **({"capes": capes} if capes else {})}


def prepare(card: Card, icons: dict[str, Image.Image]) -> tuple[Card, Assets]:
    card.uuid = card.uuid or ("sample" if card.player else None)
    heads = {u: _head(i % 4) for i, u in enumerate(sorted(needs(card)[1]))}
    mayors = {i: _head(n % 4) for n, i in enumerate(sorted(needs(card)[0])) if i.startswith("MAYOR_") and i not in icons}
    return card, Assets(icons={**mayors, **icons}, heads=heads, who=WHO)

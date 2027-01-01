"""玩家皮肤：卡片标题的头像、/mc 和 /hyp 的立体模型、披风，以及 /skin 发送的原图。

皮肤图片来自 Mojang。读不到时返回 None，卡片照常发送，只是没有头像。
"""

from __future__ import annotations

import asyncio
import io
import math
from typing import Any

import structlog
from PIL import Image

from app.core.cache import AsyncTTLCache
from app.core.http_client import APIClient, http_manager
from app.services.minecraft import player as mc_player

logger = structlog.get_logger("renderer.skin")

_textures = APIClient(name="mojang_textures", base_url="https://textures.minecraft.net", rate=5.0, burst=5, timeout=6.0, max_retries=1)
_optifine = APIClient(name="optifine", base_url="http://s.optifine.net", rate=3.0, burst=3, timeout=8.0, max_retries=1)  # 官方只提供 http
_capes: AsyncTTLCache[bytes] = AsyncTTLCache(maxsize=128, default_ttl=24 * 3600)
_cache: AsyncTTLCache[dict[str, Any]] = AsyncTTLCache(maxsize=256, default_ttl=6 * 3600)
_HEAD_WAIT = 4.0  # 头像只是装饰，不能让查询等太久


async def load(uuid: str) -> tuple[Image.Image, bool] | None:
    """返回 (皮肤贴图, 是否纤细手臂)；玩家使用默认皮肤时返回 None。"""
    key = uuid.replace("-", "").lower()
    hit = await _cache.get(key)
    if hit is None or hit.get("failed"):
        skin = ((await mc_player.get_skin_info(key)).get("textures") or {}).get("SKIN") or {}
        url = str(skin.get("url") or "").replace("http://", "https://")
        data = b""
        if url.startswith("https://textures.minecraft.net/"):
            data = (await _textures.request(http_manager.client, "GET", url, expect_status={200})).content
        hit = {"data": data, "slim": (skin.get("metadata") or {}).get("model") == "slim"}
        await _cache.set(key, hit)
    if not hit["data"]:
        return None
    return Image.open(io.BytesIO(hit["data"])).convert("RGBA"), hit["slim"]


def _outer(skin: Image.Image, x: int, y: int, w: int, h: int) -> Image.Image | None:
    """第二层皮肤。没有画、或者整片是同一种颜色（很老的皮肤会涂满黑色）时返回 None。"""
    if y + h > skin.height:
        return None
    layer = skin.crop((x, y, x + w, y + h))
    alpha = layer.getextrema()[3]
    if alpha[1] == 0 or (alpha[0] == 255 and len(layer.getcolors() or [0, 0]) == 1):
        return None
    return layer


def face(skin: Image.Image, size: int = 512) -> Image.Image:
    """头像：第二层皮肤像在游戏里一样比脸大一圈，罩在外面。"""
    layer = _outer(skin, 40, 8, 8, 8)
    base = skin.crop((8, 8, 16, 16)).convert("RGB").convert("RGBA")
    if layer is None:
        return base.resize((size, size), Image.Resampling.NEAREST)
    out = Image.new("RGBA", (size, size))
    inner = round(size * 0.875)
    out.paste(base.resize((inner, inner), Image.Resampling.NEAREST), ((size - inner) // 2, round((size - inner) * 0.62)))
    out.alpha_composite(layer.resize((size, size), Image.Resampling.NEAREST))
    return out


def cube(skin: Image.Image, size: int) -> Image.Image:
    """斜着看的立体头，和游戏物品栏里的头颅一样：右边是脸，左边是侧面，上面是头顶。"""
    k, unit = 4, size * 4 / 100  # 放大 4 倍画，最后缩小，边缘才平滑
    out = Image.new("RGBA", (size * k, size * k))

    def side(layer_x: int, tx: int, ty: int, at: tuple[float, float], right: tuple[float, float], down: tuple[float, float], light: float, grow: float) -> None:
        part = skin.crop((layer_x + tx, ty, layer_x + tx + 8, ty + 8))
        if layer_x and part.getextrema()[3][1] == 0:
            return
        alpha = part.getchannel("A") if layer_x else Image.new("L", (8, 8), 255)
        part = Image.merge("RGBA", (*part.convert("RGB").point(lambda v: int(v * light)).split(), alpha))
        (cx, cy), g = (50.0, 50.0), grow
        ox, oy = ((cx + (at[0] - cx) * g) * unit, (cy + (at[1] - cy) * g) * unit)
        ux, uy, vx, vy = (v * g * unit / 8 for v in (*right, *down))
        det = ux * vy - uy * vx
        a, b, c, d = vy / det, -vx / det, -uy / det, ux / det
        data = (a, b, -(a * ox + b * oy), c, d, -(c * ox + d * oy))
        out.alpha_composite(part.transform(out.size, Image.Transform.AFFINE, data, Image.Resampling.NEAREST))

    solid = _outer(skin, 32, 8, 32, 8) is not None or _outer(skin, 40, 0, 8, 8) is not None
    for layer_x, grow in ((0, 1.0), (32, 1.09)) if solid else ((0, 1.0),):
        side(layer_x, 0, 8, (9, 27), (41, 20.5), (0, 47), 0.72, grow)
        side(layer_x, 8, 8, (50, 47.5), (41, -20.5), (0, 47), 0.88, grow)
        side(layer_x, 8, 0, (9, 27), (41, -20.5), (41, 20.5), 1.0, grow)
    return out.resize((size, size), Image.Resampling.LANCZOS)


async def item_head(texture: str, size: int, flat: bool = False) -> Image.Image:
    """用头像贴图画出物品（宠物、属性碎片等）的图标。flat：画成正面的头像，和玩家头像一样有两层。"""
    url = f"https://textures.minecraft.net/texture/{texture}"
    data = (await _textures.request(http_manager.client, "GET", url, expect_status={200})).content
    return await asyncio.to_thread(lambda: (face if flat else cube)(Image.open(io.BytesIO(data)).convert("RGBA"), size))


_YAW, _PITCH = math.radians(24), math.radians(14)  # 模型稍微转过来、从上往下看一点


def _boxes(skin: Image.Image, slim: bool) -> list[tuple[Any, ...]]:
    """身体各部分：(左右、上下、前后的范围, 贴图位置, 第二层的位置, 第二层大多少, 是否左右镜像)。"""
    aw, old = (3 if slim else 4), skin.height < 64  # 64×32 的旧皮肤没有左手左脚，用右边镜像，也只有头有第二层
    return [
        ((-4, 4), (24, 32), (-4, 4), (0, 0), (32, 0), 0.5, False),
        ((-4, 4), (12, 24), (-2, 2), (16, 16), (16, 32), 0.25, False),
        ((-4 - aw, -4), (12, 24), (-2, 2), (40, 16), (40, 32), 0.25, False),
        ((4, 4 + aw), (12, 24), (-2, 2), (40, 16) if old else (32, 48), (48, 48), 0.25, old),
        ((-4, 0), (0, 12), (-2, 2), (0, 16), (0, 32), 0.25, False),
        ((0, 4), (0, 12), (-2, 2), (0, 16) if old else (16, 48), (0, 48), 0.25, old),
    ]


def model(skin: Image.Image, slim: bool, cape: Image.Image | None = None, back: bool = False, height: int = 520) -> Image.Image:
    """立体的玩家模型。back=True 时从背后看，可以看到披风。"""
    k = 3  # 放大 3 倍画，最后缩小，边缘才平滑
    unit, yaw = height * k / 38, _YAW + (math.pi if back else 0)
    out = Image.new("RGBA", (round(21 * unit), height * k))
    sy, cy, sp, cp = math.sin(yaw), math.cos(yaw), math.sin(_PITCH), math.cos(_PITCH)

    def place(x: float, y: float, z: float) -> tuple[float, float, float]:
        """空间位置 → (画面横坐标, 纵坐标, 离镜头多近)"""
        side, near = x * cy + z * sy, z * cy - x * sy
        up = (y - 16) * cp - near * sp
        return out.width / 2 + side * unit, out.height / 2 - up * unit, near * cp + (y - 16) * sp

    def paint(tex: Image.Image, at: tuple, right: tuple, down: tuple, light: float) -> None:
        (ox, oy, od), (rx, ry, rd), (dx, dy, dd) = (place(*p) for p in (at, right, down))
        ux, uy, vx, vy = rx - ox, ry - oy, dx - ox, dy - oy
        if (det := ux * vy - uy * vx) <= 1:  # 背对镜头的面
            return
        left, top = math.floor(min(ox, rx, dx, rx + vx)), math.floor(min(oy, ry, dy, ry + vy))
        size = math.ceil(max(ox, rx, dx, rx + vx)) - left, math.ceil(max(oy, ry, dy, ry + vy)) - top
        ox, oy, w, h = ox - left, oy - top, tex.width, tex.height
        data = (vy * w / det, -vx * w / det, (vx * oy - vy * ox) * w / det, -uy * h / det, ux * h / det, (uy * ox - ux * oy) * h / det)
        tex = Image.merge("RGBA", (*tex.convert("RGB").point(lambda v: int(v * light)).split(), tex.getchannel("A")))
        part = tex.transform(size, Image.Transform.AFFINE, data, Image.Resampling.NEAREST)
        out.alpha_composite(part, (max(0, left), max(0, top)), (max(0, -left), max(0, -top)))

    def cuboid(tex: Image.Image, uv: tuple[int, int], xs: tuple, ys: tuple, zs: tuple, grow: float, solid: bool, mirror: bool) -> None:
        w, h, d, (u, v) = xs[1] - xs[0], ys[1] - ys[0], zs[1] - zs[0], uv
        (x0, x1), (y0, y1), (z0, z1) = ((a - grow, b + grow) for a, b in (xs, ys, zs))

        def cut(x: int, y: int, cw: int, ch: int) -> Image.Image:
            piece = tex.crop((x, y, x + cw, y + ch)).convert("RGBA")
            if solid:
                piece.putalpha(255)
            return piece.transpose(Image.Transpose.FLIP_LEFT_RIGHT) if mirror else piece

        near, far = (u + d + w, u) if mirror else (u, u + d + w)
        paint(cut(near, v + d, d, h), (x0, y1, z0), (x0, y1, z1), (x0, y0, z0), 0.78)
        paint(cut(far, v + d, d, h), (x1, y1, z1), (x1, y1, z0), (x1, y0, z1), 0.78)
        paint(cut(u + d, v, w, d), (x0, y1, z0), (x1, y1, z0), (x0, y1, z1), 1.0)
        paint(cut(u + d, v + d, w, h), (x0, y1, z1), (x1, y1, z1), (x0, y0, z1), 0.94)
        paint(cut(u + 2 * d + w, v + d, w, h), (x1, y1, z0), (x0, y1, z0), (x1, y0, z0), 0.94)

    def hang() -> None:
        """披风：挂在背后，下摆稍微离开身体。"""
        s = cape_scale(cape)
        for (u, v, w, h), at, right, down, light in (
            ((0, 1, 1, 16), (5, 24, -3), (5, 24, -2), (5, 8, -5), 0.7),
            ((11, 1, 1, 16), (-5, 24, -2), (-5, 24, -3), (-5, 8, -4), 0.7),
            ((12, 1, 10, 16), (-5, 24, -2), (5, 24, -2), (-5, 8, -4), 0.8),
            ((1, 0, 10, 1), (5, 24, -3), (-5, 24, -3), (5, 24, -2), 1.0),
            ((1, 1, 10, 16), (5, 24, -3), (-5, 24, -3), (5, 8, -5), 0.94),
        ):
            paint(cape.crop((round(u * s), round(v * s), round((u + w) * s), round((v + h) * s))), at, right, down, light)

    def body(box: tuple) -> None:
        xs, ys, zs, uv, over, grow, mirror = box
        cuboid(skin, uv, xs, ys, zs, 0, True, mirror)
        w, h, d = xs[1] - xs[0], ys[1] - ys[0], zs[1] - zs[0]
        if (skin.height >= 64 or over == (32, 0)) and _outer(skin, over[0] + d, over[1] + d, w, h) is not None:
            cuboid(skin, over, xs, ys, zs, grow, False, False)

    parts = [(place(*(sum(r) / 2 for r in box[:3]))[2], lambda box=box: body(box)) for box in _boxes(skin, slim)]
    if cape is not None:
        parts.append((place(0, 16, -4)[2], hang))
    for _, go in sorted(parts, key=lambda p: p[0]):  # 由远到近
        go()
    return out.resize((round(out.width / k), height), Image.Resampling.LANCZOS)


def cape_scale(cape: Image.Image) -> float:
    """披风贴图一格是几个像素。官方的是 64×32 的倍数，OptiFine 也有 46×22 的倍数。"""
    return cape.width / (46 if cape.width % 46 == 0 and cape.height % 22 == 0 else 64)


def cape_face(cape: Image.Image) -> Image.Image:
    """披风露在外面的那一面，10×16 格。"""
    s = cape_scale(cape)
    return cape.crop((round(s), round(s), round(11 * s), round(17 * s))).convert("RGBA")


def _open(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    if max(img.size) > 2048:
        raise ValueError("披风图片太大")
    return img.convert("RGBA")


async def cape_image(url: str) -> Image.Image | None:
    """官方披风的贴图，读不到时返回 None。"""
    url = url.replace("http://", "https://")
    if not url.startswith("https://textures.minecraft.net/"):
        return None
    try:
        data = await _capes.get(url)
        if data is None:
            data = (await _textures.request(http_manager.client, "GET", url, expect_status={200})).content
            await _capes.set(url, data)
        return _open(data)
    except Exception as e:  # noqa: BLE001
        logger.info("cape_unavailable", url=url, error=repr(e))
        return None


async def optifine_cape(name: str) -> tuple[Image.Image | None, bool]:
    """OptiFine 披风，返回 (贴图, 有没有查成功)。没有披风时是 (None, True)。"""
    try:
        resp = await _optifine.request(http_manager.client, "GET", f"{_optifine.base_url}/capes/{name}.png", expect_status={200, 404})
        return (_open(resp.content) if resp.status_code == 200 else None), True
    except Exception as e:  # noqa: BLE001
        logger.info("optifine_unavailable", name=name, error=repr(e))
        return None, False


async def pose(front: Image.Image | None, slim: bool = False, cape: Image.Image | None = None, back: bool = False, height: int = 520) -> Image.Image | None:
    """正面的模型，back=True 时旁边再加一个背面。front 是皮肤贴图。"""
    if front is None:
        return None

    def both() -> Image.Image:
        a = model(front, slim, cape, False, height)
        if not back:
            return a
        b = model(front, slim, cape, True, height)
        out = Image.new("RGBA", (a.width + b.width, height))
        out.paste(a)
        out.paste(b, (a.width, 0))
        return out

    return await asyncio.to_thread(both)


async def raw(uuid: str) -> bytes | None:
    """皮肤原图文件；玩家使用默认皮肤时返回 None。"""
    await load(uuid)
    hit = await _cache.get(uuid.replace("-", "").lower())
    return (hit or {}).get("data") or None


async def head(uuid: str | None) -> Image.Image | None:
    if not uuid:
        return None
    key = uuid.replace("-", "").lower()
    if (await _cache.get(key) or {}).get("failed"):  # 刚刚才读不到，标题先不等它
        return None
    try:
        loaded = await asyncio.wait_for(load(uuid), _HEAD_WAIT)
        return face(loaded[0]) if loaded else None
    except Exception as e:  # noqa: BLE001
        logger.info("head_unavailable", uuid=uuid, error=repr(e))
        await _cache.set(key, {"failed": True}, ttl=300.0)
        return None

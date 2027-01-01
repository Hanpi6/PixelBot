"""卡片需要的图片：物品图标、玩家头像，以及标题里的称号和在线状态。

物品图标依次找：
1. 自己的资源包（pack.py，后台「卡片外观」上传）。
2. FurfSky Reborn，它没有的用 Hypixel 官方资源包；有自己的资源包时跳过 FurfSky，直接用官方的。两种都由 SkyCrypt 按物品 ID 提供，
   保存在 data/icons/furfsky/ 和 data/icons/hypixel/。第一次查到时最多等 _WAIT_PACKS 秒，等不到先用下面的图，下次就有了。
   SkyCrypt 认不出 Hyperion、Terminator、钻头等几种的 FurfSky 贴图，给的是官方的。
3. SkyCofl，按物品 ID 取图，新物品会自动有，保存在 data/icons/。没有的写法见 _names。
4. Mojang 的头像贴图，编号在 app/gamedata/icon_heads.json（宠物、属性碎片、符文），也保存在 data/icons/。市长（MAYOR_名字）和联系人（NPC_名字）只用这一种，画成正面。
5. 物品说明框的边框（TOOLTIP_稀有度）和说明里的小图示（GLYPHS_图集，见 app/gamedata/glyphs.json）：Hypixel 官方资源包，由 SkyCrypt 提供单张。
下载过的不会再下载（ID 里的冒号写成 -）。常用的在机器人启动后先下载好（preload）。
都有时间限制：读不到的图用文字方块代替，卡片照常发送；没下载完的会在后台继续，下次就有了。
"""

from __future__ import annotations

import asyncio
import io
import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import structlog
from PIL import Image

from app.core.cache import TTLCache
from app.core.config.settings import settings
from app.core.http_client import APIClient, http_manager
from app.gamedata import load as gamedata
from app.renderer import pack, skin
from app.renderer.engine import Assets, Card, needs
from app.services.hypixel import identity

logger = structlog.get_logger("renderer.assets")

_BASE = "https://sky.coflnet.com/static/icon/"
_api = APIClient(name="item_icons", base_url=_BASE, rate=25.0, burst=30, timeout=10.0, max_retries=0)
_packs = APIClient(name="item_textures", base_url="https://api.shiiyu.moe/", rate=10.0, burst=10, timeout=15.0, max_retries=0)
_DIR = Path("data/icons")
_NO_TEXTURE = ("PET_", "SHARD_", "ENCHANTMENT_", "RUNE_", "MAYOR_", "NPC_", "TOOLTIP_", "GLYPHS_")  # 资源包没有按编号提供这几类
_WAIT = 5.0
_WAIT_PACKS = 3.0
_WAIT_MANY = 9.0  # 物品栏一次要几十张没下载过的图，来源同时回应会变慢
_SIZE = 96
_FACE_SIZE = 256  # 市长头像
_memory: TTLCache[Image.Image] = TTLCache(maxsize=512, default_ttl=6 * 3600)
_missing: TTLCache[bool] = TTLCache(maxsize=2048, default_ttl=12 * 3600)  # 没有图的物品，过一阵再试
_jobs: dict[str, asyncio.Task[None]] = {}
_styled: TTLCache[Image.Image] = TTLCache(maxsize=512, default_ttl=6 * 3600)  # 资源包的图
_plain: TTLCache[bool] = TTLCache(maxsize=4096, default_ttl=24 * 3600)  # 资源包没有的物品，过一天再试
_upgrades: dict[str, asyncio.Task[None]] = {}
_upgrade_gate = asyncio.Semaphore(6)
_packs_down_until = 0.0  # SkyCrypt 没有回应时先不等它
_paused_until = 0.0
_failures = 0  # 连续连不上的次数


def _path(item: str, folder: str = "") -> Path | None:
    name = item.upper().replace(":", "-")
    return _DIR / folder / f"{name}.png" if re.fullmatch(r"[A-Z0-9_\-]{1,80}", name) else None


def _read(path: Path) -> Image.Image | None:
    try:
        with Image.open(path) as img:
            return img.convert("RGBA")
    except (OSError, ValueError):
        return None


def _decode(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    if max(img.size) > 1024:
        raise ValueError("图标太大")
    img = img.convert("RGBA")
    if max(img.size) > _SIZE:
        img.thumbnail((_SIZE, _SIZE), Image.Resampling.LANCZOS)
    return img


def _save(img: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    img.save(temp, format="PNG")
    temp.replace(path)


def _names(item: str) -> list[str]:
    """SkyCofl 上可能的写法，依次尝试。"""
    name = item.upper()
    if rune := re.fullmatch(r"(RUNE_.+)_\d", name):  # 存档里的符文多写了等级
        return [rune[1], name]
    if name.startswith("STARRED_"):
        return [name, name.removeprefix("STARRED_")]
    if ":" in name:  # INK_SACK:3 这类要保留冒号；没有时用同一种物品的基本样子
        return [name, name.partition(":")[0]]
    return [name]


async def _cofl(name: str) -> Image.Image | None:
    resp = await _api.request(http_manager.client, "GET", _BASE + name, expect_status={200, 400, 404})
    if resp.status_code != 200 or not resp.content or len(resp.content) > 2_000_000:
        return None
    try:
        return await asyncio.to_thread(_decode, resp.content)
    except (OSError, ValueError, SyntaxError):  # 返回的不是图片
        return None


async def _gui(path: str) -> Image.Image | None:
    """Hypixel 官方资源包里的一张界面贴图，保持原来的大小。"""
    url = f"{_packs.base_url.rstrip('/')}/assets/resourcepacks/Hypixel_Pack/assets/hypixel_skyblock/textures/gui/{path}.png"
    resp = await _packs.request(http_manager.client, "GET", url, expect_status={200, 404})
    if resp.status_code != 200 or len(resp.content) > 200_000:
        return None
    return await asyncio.to_thread(lambda: Image.open(io.BytesIO(resp.content)).convert("RGBA"))


async def _interface(item: str) -> Image.Image | None:
    kind, _, name = item.lower().partition("_")
    if kind == "glyphs":
        return await _gui(name)
    back, frame = await asyncio.gather(_gui(f"sprites/tooltip/{name}_background"), _gui(f"sprites/tooltip/{name}_frame"))
    return Image.alpha_composite(back, frame) if back and frame and back.size == frame.size else None


async def _find(item: str) -> tuple[Image.Image | None, bool]:
    """返回 (图标, 是不是这个物品自己的图)。两个来源都连不上时抛出错误。"""
    names, error = _names(item), None
    if item.startswith(("TOOLTIP_", "GLYPHS_")):
        return await _interface(item), True
    if item.upper().startswith("RIFT_TROPHY_"):  # Timecharm 是附魔过的原版方块，只有 SkyCrypt 按编号提供
        return await _texture(item), True
    if item.upper().startswith(("MAYOR_", "NPC_")):
        texture = gamedata("icon_heads").get(item.upper())
        return (await skin.item_head(texture, _FACE_SIZE, flat=True), True) if texture else (None, False)
    try:
        for name in names:
            if (img := await _cofl(name)) is not None:
                return img, True
    except Exception as e:  # noqa: BLE001
        error = e
    heads = gamedata("icon_heads")
    if texture := next((heads[n] for n in names if n in heads), None):
        return await skin.item_head(texture, _SIZE), True
    if error is not None:
        raise error
    return (await _cofl("ATTRIBUTE_SHARD") if item.upper().startswith("SHARD_") else None), False


async def _download(item: str, path: Path) -> None:
    global _paused_until, _failures
    try:
        img, own = await _find(item)
        _failures = 0
        if img is None:
            _missing.set(item, True)
            return
        _memory.set(item, img)
        if own:
            await asyncio.to_thread(_save, img, path)
    except Exception as e:  # noqa: BLE001
        logger.info("icon_unavailable", item=item, error=repr(e))
        _missing.set(item, True, ttl=120.0)
        _failures += 1
        if _failures >= 3:  # 网站连不上时先停一分钟，不拖慢查询；偶尔一张超时不影响其他图标
            _failures, _paused_until = 0, time.monotonic() + 60
    finally:
        _jobs.pop(item, None)


def _style() -> str:
    """自己的资源包没有的物品用哪一种。"""
    return "hypixel" if pack.active() else "furfsky"


async def _texture(item: str) -> Image.Image | None:
    """SkyCrypt 按资源包的顺序找图：先问是哪一张，再下载。"""
    enabled = "HYPIXEL_PACK" if _style() == "hypixel" else "FSR,HYPIXEL_PACK"
    resp = await _packs.request(http_manager.client, "GET", f"{_packs.base_url.rstrip('/')}/api/item/{item.upper()}/resolve", params={"enabledPacks": enabled}, expect_status={200, 400, 404})
    found = resp.json() if resp.status_code == 200 else {}
    url = str(found.get("texture") or "")
    if not found.get("texture_pack") or not url.startswith(_packs.base_url):  # 没有写资源包的是随便配的原版图，例如把护符画成纸
        return None
    img = await _packs.request(http_manager.client, "GET", url, expect_status={200, 404})
    return await asyncio.to_thread(_decode, img.content) if img.status_code == 200 and 0 < len(img.content) <= 2_000_000 else None


async def _upgrade(item: str, folder: str, path: Path) -> None:
    key = f"{folder}/{item}"
    try:
        async with _upgrade_gate:
            img = await _texture(item)
        if img is None:
            _plain.set(key, True)
            return
        await asyncio.to_thread(_save, img, path)
        _styled.set(key, img)
    except Exception as e:  # noqa: BLE001
        logger.info("texture_unavailable", item=item, error=repr(e))
        _plain.set(key, True, ttl=600.0)
    finally:
        _upgrades.pop(key, None)


async def _from_packs(items: set[str]) -> dict[str, Image.Image]:
    """已经有的资源包贴图；还没有的放到后台下载，只等一小会儿。"""
    global _styled, _packs_down_until
    if await asyncio.to_thread(pack.refresh):  # 换过资源包，旧的图不能再用
        _styled = TTLCache(maxsize=512, default_ttl=6 * 3600)
    out: dict[str, Image.Image] = {}
    folder = _style()
    waiting: dict[str, asyncio.Task[None]] = {}
    for item in items:
        bare = item.upper().removeprefix("STARRED_")  # 带星的和原来的同一张图，而 SkyCrypt 用带星的编号找不到 FurfSky 的
        key, path = f"{folder}/{bare}", _path(bare, folder)
        img = _styled.get(key)
        if img is None and pack.active():
            img = await asyncio.to_thread(pack.image, item)
        if img is None and path is not None and path.exists():
            img = _read(path)
        if img is not None:
            _styled.set(key, img)
            out[item] = img
        elif path is not None and settings.card_item_icons and ":" not in item and not item.upper().startswith(_NO_TEXTURE) and not _plain.get(key) and len(_upgrades) < 200:
            if key not in _upgrades:
                _upgrades[key] = asyncio.create_task(_upgrade(bare, folder, path))
            waiting[item] = _upgrades[key]
    if waiting and time.monotonic() >= _packs_down_until:
        done, _ = await asyncio.wait(set(waiting.values()), timeout=_WAIT_PACKS)
        if not done:
            _packs_down_until = time.monotonic() + 600
        out |= {i: img for i in waiting if (img := _styled.get(f"{folder}/{i.upper().removeprefix('STARRED_')}")) is not None}
    return out


def common() -> list[str]:
    """最常用到的图标：资料文件里写的，加上全部宠物、市长和作物。"""

    def walk(node: Any) -> Iterator[str]:
        if isinstance(node, dict):
            if isinstance(node.get("icon"), str):
                yield node["icon"]
            node = list(node.values())
        if isinstance(node, list):
            for i in node:
                yield from walk(i)

    fixed = [i for name in ("skills", "slayers", "dungeons", "sbxp", "events", "hypixel_games") for i in walk(gamedata(name))]
    ids = gamedata("sbxp_tables")["crop_ids"]
    crops = [*ids, *(c for c in gamedata("sbxp_tables")["crop_milestones"] if c not in ids.values())]
    heads = [i for i in gamedata("icon_heads") if i.startswith(("PET_", "MAYOR_", "NPC_"))]
    more = gamedata("extras")
    trophies = [f"{i[0].upper()}_{tier}" for i in (*more["trophy_fish"]["list"], *more["trophy_frogs"]["list"]) for tier in ("BRONZE", "SILVER", "GOLD", "DIAMOND")]
    chips = [f"{i[0].upper()}_GARDEN_CHIP" for i in more["chips"]["list"]]
    gems = [f"{i.upper()}_CRYSTAL" for i in (*more["crystals"]["nucleus"], *more["crystals"]["others"])]
    mining = [*(i[2] for i in more["corpses"]["list"]), *(i[1] for i in more["fossils"]["list"]), *(f"SHARD_{i[0]}" for i in more["safari"]["critters"]), *(f"RIFT_TROPHY_{i[0].upper()}" for i in more["rift"]["timecharms"])]
    screen = [*(f"GLYPHS_{i}" for i in gamedata("glyphs")["sheets"]), *(f"TOOLTIP_{i}" for i in ("COMMON", "UNCOMMON", "RARE", "EPIC", "LEGENDARY", "MYTHIC", "SUPREME", "SPECIAL", "VERY_SPECIAL"))]
    return list(dict.fromkeys([*fixed, *gamedata("game")["game_icons"].values(), *screen, *crops, *heads, *trophies, *chips, *gems, *mining]))


def styled() -> int:
    """已经下载的资源包贴图数量，给后台显示。"""
    return len(list((_DIR / _style()).glob("*.png")))


def status() -> tuple[int, int]:
    """(已经下载的图标数量, 常用的还差几个)，给后台显示。"""
    missing = sum(1 for i in common() if (path := _path(i)) is None or not path.exists())
    return len({p.name for p in _DIR.rglob("*.png")}), missing


async def preload(gap: float = 0.2) -> None:
    """慢慢下载还没有的常用图标，这样第一次查询就有图。下载过的不会再下载。"""
    if not settings.card_item_icons:
        return
    for item in common():
        await _from_packs({item})  # 还没有的会排队下载
        if _upgrades:
            await asyncio.wait(list(_upgrades.values()), timeout=30)
        path = _path(item)
        if path is None or path.exists():
            continue
        if (wait := _paused_until - time.monotonic()) > 0:
            await asyncio.sleep(wait)
        await _download(item, path)
        await asyncio.sleep(gap)


async def icons(items: set[str]) -> dict[str, Image.Image]:
    out = await _from_packs(items)
    waiting = []
    for item in items - set(out):
        path = _path(item)
        img = _memory.get(item)
        if img is None and path is not None and path.exists():
            img = _read(path)
            if img is not None:
                _memory.set(item, img)
        if img is not None:
            out[item] = img
        elif path is not None and settings.card_item_icons and not _missing.get(item) and time.monotonic() >= _paused_until:
            _jobs.setdefault(item, asyncio.create_task(_download(item, path)))
            waiting.append(item)
    if waiting:
        await asyncio.wait([_jobs[i] for i in waiting if i in _jobs], timeout=_WAIT if len(waiting) <= 10 else _WAIT_MANY)
        out.update({i: img for i in waiting if (img := _memory.get(i)) is not None})
    return out


async def _heads(uuids: set[str]) -> dict[str, Image.Image]:
    order = list(uuids)
    images = await asyncio.gather(*(skin.head(u) for u in order))
    return {u: img for u, img in zip(order, images) if img is not None}


async def _who(card: Card) -> dict:
    return await identity.load_identity(card.uuid) if card.player and card.status else {}


async def load(card: Card) -> Assets:
    items, uuids = needs(card)
    got_icons, heads, who = await asyncio.gather(icons(items), _heads(uuids), _who(card))
    return Assets(icons=got_icons, heads=heads, who=who)

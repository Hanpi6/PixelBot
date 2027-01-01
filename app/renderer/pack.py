"""自己的资源包：data/resourcepack/ 里的 zip 或文件夹，按物品 ID 取图。

后台「卡片外观」上传的会存成 data/resourcepack/pack.zip；也可以直接把 zip 或解压后的文件夹放进去，可以放几个，按名字排，前面的优先。
认得两种写法：
1. 图片的文件名就是物品 ID（大小写都可以），放在 item 或 cit 文件夹里，例如 assets/…/textures/item/hyperion.png
2. CIT 的 .properties 里写了 ExtraAttributes.id 或 custom_data.id（多数 SkyBlock 资源包用这种）
1.21.4 以后只用模型文件指定的还认不出。只读取图片，不解压、不执行里面的任何东西。
"""

from __future__ import annotations

import io
import posixpath
import re
import threading
import time
import zipfile
from pathlib import Path

import structlog
from PIL import Image

logger = structlog.get_logger("renderer.pack")

DIR = Path("data/resourcepack")
UPLOADED = "pack.zip"
MAX_BYTES = 150 * 1024 * 1024
_MAX_FILES, _MAX_IMAGE, _MAX_TEXT = 100_000, 4 * 1024 * 1024, 64 * 1024
_ID = re.compile(r"[A-Z0-9_\-]{2,80}")
_PLACE = re.compile(r"(^|/)(items?|cit)/", re.I)
_RULE = re.compile(r"^\s*(?:nbt\.|components\.)?[\w.:~\\-]*(?:ExtraAttributes|custom_data)\.id\s*=\s*(.+?)\s*$", re.M | re.I)
_TEXTURE = re.compile(r"^\s*(?:texture|texture\.layer0)\s*=\s*(.+?)\s*$", re.M | re.I)

_lock = threading.Lock()
_index: dict[str, tuple[Path, str]] = {}
_stamp: tuple | None = None
_checked = 0.0


class _Folder:
    """让文件夹和 zip 用同样的方法读取。"""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def names(self) -> list[tuple[str, int]]:
        return [(p.relative_to(self.root).as_posix(), p.stat().st_size) for p in self.root.rglob("*") if p.is_file() and not p.is_symlink()]

    def read(self, name: str) -> bytes:
        path = (self.root / name).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError(name)
        return path.read_bytes()

    def close(self) -> None:
        pass


class _Zip:
    def __init__(self, path: Path) -> None:
        self.zip = zipfile.ZipFile(path)

    def names(self) -> list[tuple[str, int]]:
        return [(i.filename, i.file_size) for i in self.zip.infolist() if not i.is_dir()]

    def read(self, name: str) -> bytes:
        return self.zip.read(name)

    def close(self) -> None:
        self.zip.close()


def _open(path: Path) -> _Folder | _Zip:
    return _Folder(path) if path.is_dir() else _Zip(path)


def _ids(rule: str) -> list[str]:
    """properties 里的 id：直接写，或者 regex:^(A|B)$ 这种简单的列举。"""
    text = re.sub(r"^i?(regex|pattern):", "", rule.strip().strip('"'))
    return [w for w in (p.strip("^$() ").upper().replace(":", "-") for p in text.split("|")) if _ID.fullmatch(w)]


def scan(path: Path) -> dict[str, str]:
    """一个资源包里的 {物品 ID: 图片位置}。文件坏了时抛出 ValueError。"""
    try:
        box = _open(path)
    except (OSError, zipfile.BadZipFile) as e:
        raise ValueError("这不是正常的 zip 文件") from e
    try:
        files = {n: size for n, size in box.names() if n.lower().endswith(".properties") or (n.lower().endswith(".png") and size <= _MAX_IMAGE)}  # 太大的图片不用解压就排除
        if len(files) > _MAX_FILES:
            raise ValueError("资源包里的文件太多")
        found: dict[str, str] = {}
        for name in sorted(files):
            stem = posixpath.basename(name).rsplit(".", 1)[0].upper()
            if name.lower().endswith(".png") and _PLACE.search(name) and _ID.fullmatch(stem):
                found.setdefault(stem, name)
        exact: dict[str, str] = {}
        for name in sorted(files):
            if not name.lower().endswith(".properties") or files[name] > _MAX_TEXT:
                continue
            text = box.read(name).decode("utf-8", "replace")
            ids = [i for m in _RULE.finditer(text) for i in _ids(m[1])]
            if not ids:
                continue
            image = m[1] if (m := _TEXTURE.search(text)) else posixpath.basename(name).rsplit(".", 1)[0]
            target = posixpath.normpath(posixpath.join(posixpath.dirname(name), image.removeprefix("./")))
            target = target if target.lower().endswith(".png") else f"{target}.png"
            if target in files:
                for i in ids:
                    exact.setdefault(i, target)
        return {**found, **exact}
    except (OSError, RuntimeError, zipfile.BadZipFile, NotImplementedError) as e:  # 加密或损坏
        raise ValueError("资源包读不了，可能损坏或加了密码") from e
    finally:
        box.close()


def _sources() -> list[Path]:
    if not DIR.is_dir():
        return []
    return sorted(p for p in DIR.iterdir() if not p.name.startswith(".") and (p.is_dir() or p.suffix.lower() == ".zip"))


def refresh() -> bool:
    """资源包有没有换过；换过就重新读目录。最多每 30 秒检查一次。"""
    global _index, _stamp, _checked
    with _lock:
        if _stamp is not None and time.monotonic() - _checked < 30:
            return False
        _checked = time.monotonic()
        try:
            sources = _sources()
            stamp = tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in sources)
        except OSError:
            return False
        if stamp == _stamp:
            return False
        index: dict[str, tuple[Path, str]] = {}
        for path in sources:
            try:
                for item, name in scan(path).items():
                    index.setdefault(item, (path, name))
            except ValueError as e:
                logger.warning("resource_pack_unreadable", pack=path.name, error=str(e))
        changed, _index, _stamp = _stamp is not None or bool(index), index, stamp
        return changed


def forget() -> None:
    """下一次一定重新检查（上传或删除之后）。"""
    global _checked
    _checked = -1e9


def active() -> bool:
    return bool(_index)


def info() -> dict[str, object]:
    refresh()
    return {"names": [p.name for p in _sources()], "items": len(_index)}


def image(item: str) -> Image.Image | None:
    """自己的资源包里这个物品的图；动画只取第一格。"""
    at = _index.get(item.upper().replace(":", "-"))
    if at is None:
        return None
    path, name = at
    try:
        box = _open(path)
        try:
            data = box.read(name)
        finally:
            box.close()
        if len(data) > _MAX_IMAGE:
            return None
        img = Image.open(io.BytesIO(data))
        if max(img.size) > 8192 or img.width > 1024:
            return None
        img = img.convert("RGBA")
    except (OSError, ValueError, KeyError, RuntimeError, SyntaxError, zipfile.BadZipFile) as e:
        logger.info("resource_pack_image_failed", item=item, error=repr(e))
        return None
    return img.crop((0, 0, img.width, img.width)) if img.height > img.width and img.height % img.width == 0 else img


# ============ 后台上传 ============
# 网站和 Nginx 都只收 1 MB 以内的内容，所以网页把文件切成小段，依次送上来


def upload(part: int, data: bytes) -> int:
    """收下一段，返回目前的大小。part 从 0 开始。"""
    DIR.mkdir(parents=True, exist_ok=True)
    temp = DIR / ".upload"
    if part and not temp.exists():
        raise ValueError("上传中断了，请重新上传")
    with temp.open("ab" if part else "wb") as fh:
        fh.write(data)
        size = fh.tell()
    if size > MAX_BYTES:
        temp.unlink(missing_ok=True)
        raise ValueError(f"资源包不能超过 {MAX_BYTES // 1024 // 1024} MB")
    return size


def finish(size: int) -> int:
    """全部收完：检查能不能用，再换上。返回认得几个物品。"""
    temp = DIR / ".upload"
    try:
        if not temp.exists() or temp.stat().st_size != size:
            raise ValueError("上传不完整，请重新上传")
        found = scan(temp)
        if not found:
            raise ValueError("这个资源包里没有找到 SkyBlock 物品的图")
        temp.replace(DIR / UPLOADED)
    finally:
        temp.unlink(missing_ok=True)
    forget()
    return len(found)


def remove() -> bool:
    """删除后台上传的资源包；自己放进文件夹的不动。"""
    path = DIR / UPLOADED
    existed = path.exists()
    path.unlink(missing_ok=True)
    forget()
    return existed

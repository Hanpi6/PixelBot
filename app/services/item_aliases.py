"""物品别名：查价格时，管理员设定的叫法当作正式的物品名，例如「juice」当作「Sludge Juice」。

一个物品可以有多个别名。用 /alias 或后台「物品别名」页修改，保存在设置 item_aliases，每行一个「物品名=别名1、别名2」。
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

from app.core.config.settings import settings

MAX_ALIASES, MAX_LENGTH = 500, 30


def clean(text: str) -> str:
    """不分大小写，连续的空格当作一个。"""
    return " ".join(text.lower().split())


def split(text: str) -> list[str]:
    """用顿号或逗号分开的别名，重复的只留一个。"""
    return list(dict.fromkeys(a for part in re.split("[、,，]", text) if (a := clean(part))))


def parse(text: Any) -> dict[str, list[str]]:
    """{物品名: [别名]}。写错时抛出 ValueError。"""
    items: dict[str, list[str]] = {}
    owner: dict[str, str] = {}
    for line in str(text or "").replace("＝", "=").splitlines():
        if not line.strip():
            continue
        name, _, rest = line.partition("=")
        name, aliases = " ".join(name.split()), split(rest)
        if not name or not aliases or "=" in rest:
            raise ValueError(f"「{line.strip()}」要写成「物品名=别名1、别名2」")
        for alias in aliases:
            if len(alias) > MAX_LENGTH:
                raise ValueError(f"别名最长 {MAX_LENGTH} 个字")
            if owner.setdefault(alias, name) != name:
                raise ValueError(f"「{alias}」已经是 {owner[alias]} 的别名")
        items[name] = list(dict.fromkeys([*items.get(name, []), *aliases]))
    if len(owner) > MAX_ALIASES:
        raise ValueError(f"最多 {MAX_ALIASES} 个别名")
    return items


def dump(items: dict[str, list[str]]) -> str:
    return "\n".join(f"{name}={'、'.join(aliases)}" for name, aliases in items.items() if aliases)


@lru_cache(maxsize=2)
def _names(text: str) -> dict[str, str]:
    try:
        return {alias: name for name, aliases in parse(text).items() for alias in aliases}
    except ValueError:  # 保存时检查过，这里只防数据库被手动改坏
        return {}


def real(query: str) -> str:
    """别名换成物品名，不是别名时原样返回。"""
    return _names(settings.item_aliases).get(clean(query), query)

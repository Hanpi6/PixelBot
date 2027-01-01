"""名称替换：管理员在后台「名称」页把「地牢」改成「地宫」，机器人的回复就改用新名称。

全部名称的清单在 app/services/names.py。原来和新的写成一样，表示这个名称固定不变
（例如改了「地牢」以后，仍然想保留「地牢大厅」）。

卡片在 cards.build 里替换，文字回复在 output_system 里替换；数据、指令名和玩家 ID 不受影响。
玩家用新名称查询时（例如 /exp 地宫），用 original() 换回程序认识的名称。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import fields, is_dataclass
from functools import lru_cache
from typing import Any

from app.core.config.settings import settings

MAX_WORDS, MAX_LENGTH = 500, 30
# 这些不是给人看的名称，或者是玩家自己的名字
_SKIP = {"icon", "uuid", "player", "rank", "rarity", "color", "value_color", "bar_color", "key", "tooltip"}


def parse(text: Any) -> dict[str, str]:
    """每行一个「原来的名称=新名称」。写错时抛出 ValueError。"""
    words: dict[str, str] = {}
    for line in str(text or "").replace("＝", "=").splitlines():
        if not line.strip():
            continue
        old, sep, new = (part.strip() for part in line.partition("="))
        if not sep or not old or not new:
            raise ValueError(f"「{line.strip()}」要写成「原来的名称=新名称」")
        if "=" in new:
            raise ValueError(f"「{line.strip()}」里只能有一个等号")
        if max(len(old), len(new)) > MAX_LENGTH:
            raise ValueError(f"名称最长 {MAX_LENGTH} 个字")
        if old in words and words[old] != new:
            raise ValueError(f"「{old}」写了两次")
        words[old] = new
    if len(words) > MAX_WORDS:
        raise ValueError(f"最多 {MAX_WORDS} 个")
    if both := next((new for old, new in words.items() if old != new and words.get(new, new) != new), None):
        raise ValueError(f"「{both}」自己也改了名称，不能再当作别的词的新名称")
    return words


def tidy(words: dict[str, str]) -> dict[str, str]:
    """去掉没有作用的「固定不变」。"""
    return {old: new for old, new in words.items() if old != new or without(words, old) != old}


def without(words: dict[str, str], name: str) -> str:
    """不算 name 自己的设置时，这个名称会显示成什么。"""
    return _replacer({k: v for k, v in words.items() if k != name})(name)


def current() -> dict[str, str]:
    try:
        return parse(settings.card_words)
    except ValueError:
        return {}


# 玩家名先用这两个字符包起来，替换时跳过，换完再去掉
_OPEN, _CLOSE = "\ue0f0", "\ue0f1"
_PEOPLE = {"player", "players", "seller", "master", "replaced", "others"}  # 这些变量里的名字都是玩家
_NAMED = ("bind.", "mc.", "skin.", "skycrypt.", "player.", "watch.", "qqadmin.bind_item")  # 这些回复里的 name、next 是玩家


def keep(name: str) -> str:
    """标记玩家名，替换时保持原样。"""
    return f"{_OPEN}{name}{_CLOSE}" if name and settings.card_words else name


def protect(key: str, ctx: dict[str, Any]) -> dict[str, Any]:
    """把文字模板变量里的玩家名标记起来。key 是模板的名称。"""

    def mark(node: Any, person: bool) -> Any:
        if isinstance(node, str):
            return keep(node) if person else node
        if isinstance(node, dict):
            who = person or "uuid" in node or "title_text" in node
            return {k: mark(v, k in _PEOPLE or (who and k == "name")) for k, v in node.items()}
        if isinstance(node, (list, tuple)):
            return [{k: mark(v, k == "name") for k, v in x.items()} if person and isinstance(x, dict) else mark(x, person) for x in node]
        return node

    if not settings.card_words:
        return ctx
    named = {"name", "next", "history"} if key.startswith(_NAMED) else set()
    return {k: mark(v, k in _PEOPLE or k in named) for k, v in ctx.items()}


def _word(text: str) -> str:
    """英文和数字要整个词一样才替换，避免改到别的单词里面。"""
    left = r"(?<![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", text) else ""
    right = r"(?![A-Za-z0-9_])" if re.search(r"[A-Za-z0-9_]$", text) else ""
    return left + re.escape(text) + right


def _replacer(words: dict[str, str]) -> Callable[[str], str]:
    if not words:
        return lambda text: text
    # 改成英文原名时，「农业 Farming」变成「Farming」，不会写两次
    words = {**{f"{old} {new}": new for old, new in words.items()}, **words}
    # 新名称也放进去：已经换好的不会再换一次（例如 农业=农业技能）
    known = sorted({*words, *words.values()}, key=len, reverse=True)
    pattern = re.compile(f"{_OPEN}[^{_CLOSE}]*{_CLOSE}|/[A-Za-z0-9_]+|" + "|".join(map(_word, known)))  # 「/dungeon」这样的指令保持原样
    return lambda text: pattern.sub(lambda m: words.get(m[0], m[0]), text)


@lru_cache(maxsize=4)
def _both(text: str) -> tuple[Callable[[str], str], Callable[[str], str]]:
    try:
        words = parse(text)
    except ValueError:  # 保存时检查过，这里只防数据库被手动改坏
        words = {}
    back: dict[str, str] = {}
    for old, new in words.items():
        back.setdefault(new, old)
    return _replacer(words), _replacer(back)


def swap(text: str) -> str:
    """keep 标记过的玩家名保持原样。"""
    return _both(settings.card_words)[0](text).replace(_OPEN, "").replace(_CLOSE, "") if settings.card_words else text


def original(text: str) -> str:
    """把新名称换回原来的名称。"""
    return _both(settings.card_words)[1](text)


def swap_all(node: Any) -> Any:
    """替换一张卡片里所有的文字，返回同样结构的内容。"""
    return walk(node, swap, _SKIP, people=False) if settings.card_words else node


def walk(node: Any, change: Callable[[str], str], skip: set[str], *, people: bool = True) -> Any:
    """对 node 里的每一段文字执行 change，skip 里的栏位除外。people=False 时不动玩家的名字。"""
    if isinstance(node, str):
        return change(node)
    if isinstance(node, dict):
        return {k: v if k in skip or (not people and k == "name" and "uuid" in node) else walk(v, change, skip, people=people) for k, v in node.items()}
    if isinstance(node, list):
        return [walk(v, change, skip, people=people) for v in node]
    if isinstance(node, tuple):
        return tuple(walk(v, change, skip, people=people) for v in node)
    if is_dataclass(node) and not isinstance(node, type):
        for f in fields(node):
            if f.name not in skip:
                setattr(node, f.name, walk(getattr(node, f.name), change, skip, people=people))
    return node

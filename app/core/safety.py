"""敏感内容审查：机器人发出任何内容之前的最后一步，把命中的部分换成 *，只留首尾一个字。

- 文字消息和推送：app/bot/handlers/safety.py 在调用 QQ 接口前处理。
- 卡片：cards.build 画图之前处理，包括玩家 ID 和公会名。

清单在后台「敏感内容」页填写，保存在设置 sensitive_words，每行一个词。代码里没有默认清单，也不要加。
- 直接写：包含就算，不分大小写。繁体和简体要分别写。词里的空格可有可无。
- 开头加 =：英文要是完整的单词才算（=bad 不会影响 badge）。
- 只有数字的词：只在和字母、下划线连在一起时才算（Tank4321），避免把数量和价格当成敏感内容。
英文会一并识别 b_a_d、b4d 这类写法；英文和数字命中时屏蔽整个词，玩家 ID 不会只遮一半。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from app.core import wording
from app.core.config.settings import settings

MAX_WORDS, MAX_LENGTH = 5000, 40
# 程序用来认图标、背景、颜色和排版的内容，不会显示出来
_SKIP = {"icon", "uuid", "rarity", "color", "value_color", "bar_color", "key", "scene", "style"}
_ZERO = "\u200b\u200c\u200d\u2060\ufeff"  # 看不见的字符
_GAP = f"(?:§.|[_\\-.·*~{_ZERO}])?"  # 英文字母之间可能夹着的符号
_WIDE_GAP = f"[\\s_\\-.·*~|/{_ZERO}]{{0,2}}"  # 中文字之间
_LEET = {"a": "a4@", "e": "e3", "i": "i1!", "o": "o0", "s": "s5$", "t": "t7"}
_SQUASH = str.maketrans("", "", f" \t_-.·*~|/{_ZERO}")
_UNLEET = str.maketrans("4@31!05$7", "aaeiiosst")
_KEEP = re.compile(r"\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b|\b[0-9a-f]{32,}\b")  # UUID 和贴图编号
_WORD = re.compile(r"[A-Za-z0-9_]")


_HALF = {0xFF01 + i: chr(0x21 + i) for i in range(94)}  # 全角换成半角，字数不变


def _plain(text: str) -> str:
    text = text.translate(_HALF)
    return text.lower() if len(text.lower()) == len(text) else text


@dataclass(frozen=True)
class _Entry:
    needle: str  # 去掉空格和符号的写法，先用它快速判断有没有可能命中
    pattern: re.Pattern[str]
    latin: bool


def _entry(line: str) -> _Entry | None:
    whole, word = line.startswith("="), _plain(line.lstrip("=").strip())
    needle = word.translate(_SQUASH)
    if not needle:
        return None
    latin = needle.isascii()
    if latin and not needle.isdigit():
        body = _GAP.join(f"[{re.escape(_LEET[c])}]" if c in _LEET else re.escape(c) for c in needle)
        body = f"(?<![a-z]){body}(?![a-z])" if whole else body
        if " " in word:  # 写了空格的短语，单词之间允许有空格
            body = r"[\s_\-.]{0,2}".join(_GAP.join(f"[{re.escape(_LEET[c])}]" if c in _LEET else re.escape(c) for c in w.translate(_SQUASH)) for w in word.split())
            body = f"(?<![a-z]){body}(?![a-z])" if whole else body
    elif latin:
        body = f"(?<![0-9]){needle}(?![0-9])"
    else:
        body = _WIDE_GAP.join(map(re.escape, needle))
    return _Entry(needle, re.compile(body), latin)


@lru_cache(maxsize=4)
def _entries(raw: str) -> tuple[_Entry, ...]:
    return tuple(e for e in map(_entry, raw.splitlines()) if e)


def pack(raw: Any) -> str:
    """检查并整理后台传来的清单，一行一个词。写错时抛出 ValueError。"""
    words = list(dict.fromkeys(x.strip() for x in str(raw or "").splitlines() if x.strip()))
    for w in words:
        if len(w) > MAX_LENGTH:
            raise ValueError(f"「{w[:20]}…」太长，每个词最长 {MAX_LENGTH} 个字")
        if len(_plain(w.lstrip("=")).translate(_SQUASH)) < 2:
            raise ValueError(f"「{w}」太短，至少写 2 个字，否则会屏蔽大量正常内容")
    if len(words) > MAX_WORDS:
        raise ValueError(f"最多 {MAX_WORDS} 个词")
    return "\n".join(words)


# ---------- 审查 ----------
def _suspects(text: str) -> list[_Entry]:
    """可能命中的词。绝大多数内容在这里就结束，不用逐个比对。"""
    low = re.sub("§.", "", _plain(text)).translate(_SQUASH)
    low = low.replace("\n", "\0")
    leet = low.translate(_UNLEET)
    return [e for e in _entries(settings.sensitive_words) if e.needle in low or (e.latin and e.needle.translate(_UNLEET) in leet)]


def _stars(text: str) -> str:
    return "*" if len(text) < 2 else text[0] + "*" if len(text) == 2 else text[0] + "*" * (len(text) - 2) + text[-1]


def _mask(text: str, entries: list[_Entry]) -> str:
    low, keep = _plain(text), [m.span() for m in _KEEP.finditer(text)]
    spans: list[list[int]] = []
    for entry in entries:
        for m in entry.pattern.finditer(low):
            start, end = m.span()
            if entry.latin and not entry.needle.isdigit() and not re.search("[a-z]", m[0]):
                continue  # 只有数字，是数量或价格
            if _WORD.match(text[start]) and _WORD.match(text[end - 1]) and entry.latin:  # 英文和数字：屏蔽整个词
                while start > 0 and _WORD.match(text[start - 1]) and not (start > 1 and text[start - 2] == "§"):
                    start -= 1
                while end < len(text) and _WORD.match(text[end]):
                    end += 1
                if entry.needle.isdigit() and not re.search("[A-Za-z_]", text[start:end]):
                    continue
            if not any(a < end and start < b for a, b in keep):
                spans.append([start, end])
    if not spans:
        return text
    out, at = [], 0
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    for start, end in merged:
        out += [text[at:start], _stars(re.sub("§.", "", text[start:end]))]
        at = end
    return "".join(out) + text[at:]


def clean(text: str) -> str:
    if not settings.sensitive_enabled or not text:
        return text
    entries = _suspects(text)
    return _mask(text, entries) if entries else text


def clean_all(node: Any) -> Any:
    """审查一张卡片里的全部文字，返回同样结构的内容。"""
    if not settings.sensitive_enabled:
        return node
    texts: list[str] = []
    wording.walk(node, lambda t: texts.append(t) or t, _SKIP)
    entries = _suspects("\n".join(texts))
    return wording.walk(node, lambda t: _mask(t, entries), _SKIP) if entries else node

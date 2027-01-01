"""把外部接口给的值转成数字。读不到时 to_float 返回 None，to_int 返回 0。"""

from __future__ import annotations

from typing import Any


def to_float(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def to_int(v: Any) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0

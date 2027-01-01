"""时间工具：保存和计算统一使用「无时区 UTC」，和 SQLite 一致；显示时才换算到后台设置的时区。"""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache
from typing import Any

from app.core.config.settings import settings

# 可以选择的时区：{写法: 举例}。固定的时差，不跟着夏令时变，所以有夏令时的地方写明是冬令时
ZONES: dict[str, str] = {
    "UTC-12": "", "UTC-11": "中途岛", "UTC-10": "夏威夷", "UTC-9:30": "", "UTC-9": "阿拉斯加（冬令时）", "UTC-8": "洛杉矶、温哥华（冬令时）", "UTC-7": "丹佛（冬令时），洛杉矶（夏令时）",
    "UTC-6": "芝加哥（冬令时）", "UTC-5": "纽约、多伦多（冬令时）", "UTC-4": "纽约、多伦多（夏令时）", "UTC-3:30": "纽芬兰（冬令时）", "UTC-3": "圣保罗", "UTC-2": "", "UTC-1": "佛得角",
    "UTC+0": "伦敦（冬令时）", "UTC+1": "巴黎、柏林（冬令时），伦敦（夏令时）", "UTC+2": "巴黎、柏林（夏令时）", "UTC+3": "莫斯科", "UTC+3:30": "德黑兰", "UTC+4": "迪拜", "UTC+4:30": "喀布尔", "UTC+5": "卡拉奇",
    "UTC+5:30": "新德里", "UTC+5:45": "加德满都", "UTC+6": "达卡", "UTC+6:30": "仰光", "UTC+7": "曼谷、河内、雅加达", "UTC+8": "北京、香港、台北、新加坡", "UTC+8:45": "", "UTC+9": "东京、首尔",
    "UTC+9:30": "达尔文", "UTC+10": "悉尼、墨尔本（冬令时）", "UTC+10:30": "", "UTC+11": "悉尼、墨尔本（夏令时）", "UTC+12": "奥克兰（冬令时）", "UTC+12:45": "", "UTC+13": "奥克兰（夏令时）", "UTC+14": "",
}  # fmt: skip
DEFAULT_ZONE = "UTC+8"


def zone_name() -> str:
    """现在使用的时区，例如「UTC+8」。.env 写错时用默认的。"""
    return settings.bot_timezone if settings.bot_timezone in ZONES else DEFAULT_ZONE


@lru_cache(maxsize=64)
def _zone(name: str) -> timezone:
    sign, hours, minutes = re.fullmatch(r"UTC([+-])(\d+)(?::(\d+))?", name).groups()
    offset = timedelta(hours=int(hours), minutes=int(minutes or 0))
    return timezone(-offset if sign == "-" else offset)


def zone() -> timezone:
    return _zone(zone_name())


def to_local(dt: datetime) -> datetime:
    """任意 datetime → 后台设置的时区（aware 按其时区换算；naive 视为 UTC）。"""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(zone())


def now_local() -> datetime:
    """后台设置的时区的当前时间（aware）。"""
    return datetime.now(zone())


def now_ms() -> int:
    """当前 UTC Unix 毫秒（与时区无关）。"""
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def parse_dt(value: Any) -> datetime | None:
    """解析 ISO8601 时间串（保留原时区供 fmt_time 换算）；无法解析返回 None。"""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    s = str(value).strip()
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def utcnow() -> datetime:
    """当前 UTC 时间（naive，精确到秒以下）。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_ms(dt: datetime) -> int:
    """任意 datetime → Unix 毫秒（naive 视为 UTC）。"""
    return int((dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp() * 1000)


def from_ms(ms: int | float | None) -> datetime | None:
    """毫秒时间戳 → naive UTC datetime。"""
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(float(ms) / 1000.0, tz=timezone.utc).replace(tzinfo=None)
    except (ValueError, OSError, OverflowError):
        return None


def fmt_time(dt: datetime | None, fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    """任意 datetime → 后台设置的时区的文字。

    - aware（如 API 返回 +00:00 / -05:00 / +09:00）按它自己的时区换算
    - naive 视为 UTC（与 SQLite 存储口径一致）
    - 支持直接传入 ISO 字符串（含 Z / 偏移量）
    """
    if dt is None or dt == "":
        return "未知"
    if isinstance(dt, str):
        parsed = parse_dt(dt)
        if parsed is None:
            return str(dt)
        dt = parsed
    try:
        return to_local(dt).strftime(fmt)
    except Exception:  # noqa: BLE001
        return str(dt)


def fmt_published(dt: datetime | None, fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    """发布时间。来源只给日期时（保存成 UTC 0 点）没有时刻可以换算，只写原来的日期，否则换时区会差一天。"""
    if dt is not None and dt.tzinfo is None and dt.time() == time():
        return dt.strftime(fmt.split(" ")[0])
    return fmt_time(dt, fmt)

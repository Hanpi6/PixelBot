"""输出模板定义辅助结构。"""

from __future__ import annotations

from typing import Any


def V(name: str, desc: str, sample: Any) -> dict[str, Any]:
    return {"name": name, "desc": desc, "sample": sample}


def D(
    key: str,
    label: str,
    category: str,
    command: str,
    description: str,
    default: str,
    variables: list[dict[str, Any]] | None = None,
    extra_sample: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "category": category,
        "command": command,
        "description": description,
        "default": default,
        "variables": variables or [],
        "extra_sample": extra_sample or {},
    }

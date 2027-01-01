"""/help 的内容，跟随「指令管理」的修改同步更新。

- 不带参数或带分类名：指令列表（默认是图片，模板 help.result）
- 带指令名或关键词：这条指令的用法、参数说明和例子（文字，方便复制）
"""

from __future__ import annotations

from typing import Any

from app.services import output_system as out
from app.services.command_registry import CATEGORY_META, DEFAULT_COMMANDS, NOTATION, NOTATION_TIP, decorate_command

_BY_CATEGORY = {k.lower(): c["key"] for c in CATEGORY_META for k in (c["key"], c["label"])}


def notation_note(text: str) -> str:
    """只解释这段用法里真正出现的符号；没有符号时返回空。"""
    parts = [f"{n['symbol']} {n['meaning']}" for n in NOTATION if n["symbol"][0] in text]
    return f"{'，'.join(parts)}。{NOTATION_TIP}" if parts else ""


def _detail_text(cmd: dict[str, Any]) -> str:
    lines = [f"📖 /{cmd['name']}　{cmd.get('summary') or ''}".rstrip()]
    if cmd.get("aliases"):
        lines.append("别名：" + "、".join(f"/{a}" for a in cmd["aliases"]))
    if cmd.get("permission") in ("admin", "super"):
        lines.append(f"只有{cmd.get('permission_label') or '管理员'}可以使用")

    leaves = [n for n in cmd.get("sub_flat") or [] if not n.get("has_children")]
    lines += ["", "用法"]
    for n in leaves:
        lines.append(n["usage"])
        if n.get("desc"):
            lines.append(f"　{n['desc']}")
    if cmd.get("root_args") or not leaves:
        lines += (cmd.get("usages") or [])[:1]
        lines += [f"· {p['name']}（{'必填' if p['required'] else '可选'}）：{p['desc']}" for p in cmd.get("params") or []]
    note = notation_note("\n".join(cmd.get("usages") or []))
    if note:
        lines += ["", f"符号：{note}"]
    if cmd.get("rendered_examples"):
        lines += ["", "示例", *cmd["rendered_examples"][:6]]
    if cmd.get("details"):
        lines += ["", "说明", *(f"· {d}" for d in cmd["details"][:12])]
    return "\n".join(lines)


def _commands(commands: list[dict[str, Any]] | None, visible_keys: set[str] | None) -> list[dict[str, Any]]:
    source = commands if commands is not None else DEFAULT_COMMANDS
    kept = (c for c in source if c.get("enabled", True) and (visible_keys is None or c["key"] in visible_keys))
    return [c if "usages" in c else decorate_command(c) for c in kept]


def list_ctx(
    custom: list[dict[str, Any]] | None = None,
    *,
    category: str = "",
    commands: list[dict[str, Any]] | None = None,
    visible_keys: set[str] | None = None,
) -> dict[str, Any]:
    """指令列表的变量；category 是分类的内部名称，留空表示全部。"""
    cmds = _commands(commands, visible_keys)
    groups = []
    for meta in CATEGORY_META:
        if category and meta["key"] != category:
            continue
        if meta["key"] == "custom":
            rows = [{"name": str(c.get("trigger") or ""), "summary": c.get("description") or (f"等同于 {c.get('target')}" if c.get("kind") == "alias" else "自动回复")} for c in (custom or [])[:30]]
        else:
            rows = [{"name": f"/{c['name']}", "summary": c.get("summary") or ""} for c in cmds if c.get("category") == meta["key"]]
        if rows:
            groups.append({"title": meta["title"], "commands": rows})
    name = next((c["name"] for c in cmds if c["key"] == "help"), "help")
    return {"groups": groups, "help": f"/{name}", "example": next((c["name"] for c in cmds if c["key"] == "skill"), "sb")}


def _names(c: dict[str, Any]) -> list[str]:
    return [c["key"].lower(), str(c["name"]).lower(), *(str(a).lower() for a in c.get("aliases") or [])]


def resolve_category(text: str, commands: list[dict[str, Any]]) -> str | None:
    """分类的内部名称；和某条指令同名时（例如 monitor）以指令为准，返回 None。"""
    low = text.strip().lstrip("/／").lower()
    return None if any(low in _names(c) for c in commands) else _BY_CATEGORY.get(low)


def build_help(
    category: str | None = None,
    custom: list[dict[str, Any]] | None = None,
    *,
    commands: list[dict[str, Any]] | None = None,
    visible_keys: set[str] | None = None,
) -> str:
    """文字版 /help。category 可以是分类、指令名、别名或关键词。"""
    word = str(category or "").strip().lstrip("/／")
    low = word.lower()
    cmds = _commands(commands, visible_keys)
    key = resolve_category(low, cmds) if low else ""
    if key is None:
        exact = next((c for c in cmds if low in _names(c)), None)
        hits = [exact] if exact else [c for c in cmds if any(low in n for n in _names(c)) or low in str(c.get("summary") or "").lower()]
        if len(hits) == 1:
            return _detail_text(hits[0])
        if hits:
            return "\n".join([f"📖 与「{word}」有关的指令", "", *(f"/{c['name']}　{c['summary']}" for c in hits[:15]), "", f"查看用法：/help {hits[0]['name']}"])
        return f"未找到与「{word}」有关的指令。\n发送 /help 查看全部指令。"
    ctx = list_ctx(custom, category=key, commands=cmds, visible_keys=visible_keys)
    return out.render_default("help.result", **ctx).strip()

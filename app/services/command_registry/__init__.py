"""通用指令注册表：默认元数据 + 后台覆盖 + 动态路由 / 帮助 / 文档同步。

- 所有内置指令（含二、三级子指令）的名称、同义别名、子指令名称/别名、简介、说明、
  示例、启用状态、功能开关均可在 Web 后台「指令管理」修改并持久化到 command_configs。
- Bot 路由在指令命中前把用户输入按当前配置重写为静态处理器期望的 canonical 指令；
  被改名/移除的旧静态名称不会继续生效；修改后 Bot 约 2 秒缓存过期即生效。
- 使用说明文档与 /help 都从本注册表现场生成，保存后立即一致。
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

import structlog
from sqlalchemy import select

import app.database as db
from app.core.cache import AsyncTTLCache
from app.core.timeutil import utcnow
from app.database.models_ops import CommandConfig, CustomCommand
from app.gamedata import load
from app.services.command_registry.defaults_admin import COMMANDS as ADMIN_DEFAULTS
from app.services.command_registry.defaults_core import COMMANDS as CORE_DEFAULTS
from app.services.command_registry.defaults_core import UNLISTED as UNLISTED_RAW
from app.services.command_registry.defaults_market import COMMANDS as MARKET_DEFAULTS

logger = structlog.get_logger("command_registry")

TOKEN_RE = re.compile(r"^[\w\-]{1,32}$", re.UNICODE)
CATEGORY_META: list[dict[str, str]] = [
    {"key": "basic", "title": "基础", "label": "基础", "icon": "🔎"},
    {"key": "skyblock", "title": "SkyBlock", "label": "SkyBlock", "icon": "⛏"},
    {"key": "hypixel", "title": "Hypixel 查询", "label": "Hypixel 查询", "icon": "🎮"},
    {"key": "market", "title": "市场行情", "label": "市场行情", "icon": "💹"},
    {"key": "monitor", "title": "价格监控", "label": "价格监控", "icon": "📡"},
    {"key": "updates", "title": "更新与订阅", "label": "更新与订阅", "icon": "🔔"},
    {"key": "experimental", "title": "实验性功能", "label": "实验性功能", "icon": "🧪"},
    {"key": "admin", "title": "管理员", "label": "后台管理", "icon": "🛠"},
    {"key": "custom", "title": "自定义指令", "label": "自定义指令", "icon": "🧩"},
]
CATEGORY_LABELS = {c["key"]: c["label"] for c in CATEGORY_META}
# 用法里的符号。/help、网站指令列表和后台说明都用这一份解释
NOTATION: list[dict[str, str]] = [
    {"symbol": "< >", "meaning": "必填", "example": "/bazaar <物品名> 应发送 /bazaar Booster Cookie"},
    {"symbol": "[ ]", "meaning": "可选", "example": "/skill [玩家名] 可发送 /skill 或 /skill Steve"},
    {"symbol": "|", "meaning": "任选其一", "example": "<on|off> 填写 on 或 off"},
]
NOTATION_TIP = "以上符号仅用于说明，发送时无需输入。"
PERMISSION_LABELS = {
    "public": "公开",
    "group": "群主和管理员",
    "admin": "管理员",
    "super": "超级管理员",
    "owner": "所有人（只能管理自己的）",
}
DEFAULT_COMMANDS_RAW: list[dict] = [*CORE_DEFAULTS, *MARKET_DEFAULTS, *ADMIN_DEFAULTS]
_cache: AsyncTTLCache[list[dict[str, Any]]] = AsyncTTLCache(maxsize=2, default_ttl=2.0)


def _prep_node(node: dict[str, Any], parent_path: str = "") -> dict[str, Any]:
    key = str(node["key"])
    path = f"{parent_path}.{key}" if parent_path else key
    return {
        "key": key,
        "path": path,
        "dispatch": str(node.get("dispatch") or node["name"]),
        "name": str(node["name"]),
        "default_name": str(node["name"]),
        "aliases": list(node.get("aliases") or []),
        "default_aliases": list(node.get("aliases") or []),
        "args": str(node.get("args") or ""),
        "desc": str(node.get("desc") or ""),
        "default_desc": str(node.get("desc") or ""),
        "example_args": str(node.get("example_args") or ""),
        "default_example_args": str(node.get("example_args") or ""),
        "example_gap": str(node.get("example_gap") or ""),
        "gap": int(node.get("gap") or 0),
        "depth": path.count("."),
        "children": [_prep_node(c, path) for c in (node.get("children") or [])],
    }


def _params(cmd: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"name": n, "required": bool(req), "desc": desc} for n, req, desc in cmd.get("params") or []]


def _prep_command(cmd: dict[str, Any]) -> dict[str, Any]:
    name = str(cmd["name"])
    params = _params(cmd)
    return {
        "key": str(cmd["key"]),
        "category": str(cmd["category"]),
        "dispatch": str(cmd.get("dispatch") or name),
        "name": name,
        "default_name": name,
        "aliases": list(cmd.get("aliases") or []),
        "default_aliases": list(cmd.get("aliases") or []),
        "enabled": bool(cmd.get("enabled", True)),
        "default_enabled": bool(cmd.get("enabled", True)),
        "feature": str(cmd.get("feature") or ""),
        "default_feature": str(cmd.get("feature") or ""),
        "permission": str(cmd.get("permission") or "public"),
        "summary": str(cmd.get("summary") or ""),
        "default_summary": str(cmd.get("summary") or ""),
        "details": list(cmd.get("details") or []),
        "default_details": list(cmd.get("details") or []),
        "params": params,
        "root_args": " ".join(f"<{p['name']}>" if p["required"] else f"[{p['name']}]" for p in params) or str(cmd.get("root_args") or ""),
        "examples": list(cmd.get("examples") or []),
        "default_examples": list(cmd.get("examples") or []),
        "subcommands": [_prep_node(c) for c in (cmd.get("subcommands") or [])],
    }


DEFAULT_COMMANDS: list[dict[str, Any]] = [_prep_command(c) for c in DEFAULT_COMMANDS_RAW]
DEFAULT_MAP: dict[str, dict[str, Any]] = {c["key"]: c for c in DEFAULT_COMMANDS}
_STATIC_TOP_TOKENS: dict[str, str] = {}
for _d in DEFAULT_COMMANDS:
    for _t in [_d["default_name"], *_d["default_aliases"]]:
        _STATIC_TOP_TOKENS[str(_t).lower()] = _d["key"]


UNLISTED_COMMANDS: list[dict[str, Any]] = [_prep_command(c) for c in UNLISTED_RAW]
UNLISTED = frozenset(t for c in UNLISTED_COMMANDS for t in (c["key"], *c["default_aliases"]))  # 没有登记、后台也不列出的指令，不能被当成 /coop
QUIET = frozenset({"watch"})  # 目前不公开：照常登记，但 /help（超级管理员除外）和网站不列出
STATIC_TOKENS: frozenset[str] = frozenset(_STATIC_TOP_TOKENS)


def _token(raw: Any) -> str:
    s = str(raw or "").strip()
    while s[:1] in ("/", "／"):
        s = s[1:].strip()
    return s


def validate_token(raw: Any, *, field: str = "指令") -> str:
    s = _token(raw)
    if not s:
        raise ValueError(f"{field}不能为空")
    if not TOKEN_RE.fullmatch(s):
        raise ValueError(f"{field}「{s}」格式非法：1~32 位中英文/数字/下划线/连字符，不含空格和斜杠")
    return s


def normalize_aliases(raw: Any, *, field: str = "别名") -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = re.split(r"[,，;；\n]+", raw)
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        raise ValueError(f"{field}格式应为列表或逗号分隔文本")
    out: list[str] = []
    seen: set[str] = set()
    for it in items:
        tok = _token(it)
        if not tok:
            continue
        tok = validate_token(tok, field=field)
        low = tok.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append(tok)
    return out


def _normalize_str_list(raw: Any, *, field: str, max_items: int, max_len: int) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = raw.splitlines()
    elif isinstance(raw, (list, tuple)):
        items = [str(x) for x in raw]
    else:
        raise ValueError(f"{field}格式应为列表或文本")
    out: list[str] = []
    for it in items:
        s = str(it).strip()
        if not s:
            continue
        if len(s) > max_len:
            raise ValueError(f"{field}单条最长 {max_len} 字符")
        out.append(s)
        if len(out) > max_items:
            raise ValueError(f"{field}最多 {max_items} 条")
    return out


def _flatten_nodes(nodes: list[dict[str, Any]], prefix: str = "") -> list[tuple[str, dict[str, Any]]]:
    out: list[tuple[str, dict[str, Any]]] = []
    for n in nodes:
        path = f"{prefix}.{n['key']}" if prefix else n["key"]
        out.append((path, n))
        out.extend(_flatten_nodes(n.get("children") or [], path))
    return out


def _apply_override(cmd: dict[str, Any], ov: dict[str, Any]) -> None:
    for f in ("name", "aliases", "enabled", "feature", "summary", "details", "examples"):
        if f in ov and ov[f] is not None:
            cmd[f] = copy.deepcopy(ov[f])
    sub_ov = ov.get("subcommands") or {}
    if isinstance(sub_ov, dict):
        for path, node in _flatten_nodes(cmd.get("subcommands") or []):
            o = sub_ov.get(path)
            if not isinstance(o, dict):
                continue
            if o.get("name"):
                node["name"] = str(o["name"])
            if isinstance(o.get("aliases"), list):
                node["aliases"] = [str(x) for x in o["aliases"]]
            if "desc" in o and o["desc"] is not None:
                node["desc"] = str(o["desc"])
            if "example_args" in o and o["example_args"] is not None:
                node["example_args"] = str(o["example_args"])


def render_text(cmd: dict[str, Any], text: Any) -> str:
    return str(text or "").replace("{cmd}", "/" + str(cmd["name"]))


def _node_changed(node: dict[str, Any]) -> bool:
    return (
        node["name"] != node.get("default_name")
        or [x.lower() for x in (node.get("aliases") or [])]
        != [x.lower() for x in (node.get("default_aliases") or [])]
        or node.get("desc", "") != node.get("default_desc", "")
        or node.get("example_args", "") != node.get("default_example_args", "")
    )


def _cmd_changed(cmd: dict[str, Any]) -> bool:
    if (
        cmd["name"] != cmd.get("default_name")
        or [x.lower() for x in (cmd.get("aliases") or [])]
        != [x.lower() for x in (cmd.get("default_aliases") or [])]
        or bool(cmd.get("enabled", True)) != bool(cmd.get("default_enabled", True))
        or cmd.get("feature", "") != cmd.get("default_feature", "")
        or cmd.get("summary", "") != cmd.get("default_summary", "")
        or list(cmd.get("details") or []) != list(cmd.get("default_details") or [])
        or list(cmd.get("examples") or []) != list(cmd.get("default_examples") or [])
    ):
        return True
    return any(_node_changed(n) for _, n in _flatten_nodes(cmd.get("subcommands") or []))


def _decorate_node(
    node: dict[str, Any], cmd_name: str, prefix_names: list[str], prefix_ex: list[str]
) -> None:
    names = prefix_names + [node["name"]]
    ex = prefix_ex + [node["name"]]
    if node.get("gap"):
        gap_count = int(node["gap"])
        placeholders = [node.get("args") or "<参数>"] if node.get("args") else []
        while len(placeholders) < gap_count:
            placeholders.append("<参数>")
        fill = node.get("example_gap") or "参数"
        names = names + placeholders
        ex = ex + [fill] * gap_count
    node["path_names"] = names
    node["is_overridden"] = _node_changed(node)
    if node.get("children"):
        node["usage"] = "/" + cmd_name + " " + " ".join(names)
        node["example_line"] = ""
        for c in node["children"]:
            _decorate_node(c, cmd_name, names, ex)
    else:
        leaf_args = node.get("args") if not node.get("gap") else ""
        node["usage"] = ("/" + cmd_name + " " + " ".join(names + ([leaf_args] if leaf_args else []))).strip()
        node["example_line"] = (
            "/" + cmd_name + " " + " ".join(ex + ([node["example_args"]] if node.get("example_args") else []))
        ).strip()


def decorate_command(cmd: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(cmd)
    out["is_overridden"] = _cmd_changed(out)
    for node in out.get("subcommands") or []:
        _decorate_node(node, out["name"], [], [])
    flat: list[dict[str, Any]] = []
    for path, node in _flatten_nodes(out.get("subcommands") or []):
        flat.append(
            {
                "path": path,
                "depth": node.get("depth", path.count(".")),
                "key": node["key"],
                "name": node["name"],
                "default_name": node.get("default_name", ""),
                "aliases": list(node.get("aliases") or []),
                "default_aliases": list(node.get("default_aliases") or []),
                "args": node.get("args", ""),
                "desc": node.get("desc", ""),
                "default_desc": node.get("default_desc", ""),
                "example_args": node.get("example_args", ""),
                "default_example_args": node.get("default_example_args", ""),
                "usage": node.get("usage", ""),
                "example_line": node.get("example_line", ""),
                "is_overridden": bool(node.get("is_overridden")),
                "has_children": bool(node.get("children")),
            }
        )
    out["sub_flat"] = flat
    leaf_lines = [
        node["usage"]
        for _, node in _flatten_nodes(out.get("subcommands") or [])
        if not node.get("children") and node.get("usage")
    ]
    base = f"/{out['name']} {out.get('root_args') or ''}".strip()
    out["usages"] = [*([base] if out.get("root_args") or not leaf_lines else []), *leaf_lines]
    rendered_examples = [render_text(out, e) for e in out.get("examples") or []]
    if not rendered_examples and out.get("subcommands"):
        for _, node in _flatten_nodes(out.get("subcommands") or []):
            if not node.get("children") and node.get("example_line"):
                rendered_examples.append(node["example_line"])
                break
    out["rendered_examples"] = rendered_examples
    out["first_example"] = rendered_examples[0] if rendered_examples else out["usages"][0]
    out["examples"] = rendered_examples
    out["details"] = [render_text(out, d) for d in out.get("details") or []]
    out["default_details"] = [render_text(out, d) for d in out.get("default_details") or []]
    out["root_args"] = str(out.get("root_args") or "")
    out["category_label"] = CATEGORY_LABELS.get(out.get("category", ""), out.get("category", ""))
    out["permission_label"] = PERMISSION_LABELS.get(out.get("permission", ""), out.get("permission", ""))
    return out


async def _load_overrides() -> dict[str, dict[str, Any]]:
    async with db.async_session_factory() as session:
        rows = (await session.execute(select(CommandConfig))).scalars().all()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        try:
            data = json.loads(r.config_json or "{}")
        except ValueError:
            data = {}
        if isinstance(data, dict):
            out[r.key] = data
    return out


def _build_effective(overrides: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for default in DEFAULT_COMMANDS:
        cmd = copy.deepcopy(default)
        ov = overrides.get(cmd["key"])
        _apply_override(cmd, ov if isinstance(ov, dict) else {})
        result.append(cmd)
    return result


async def _get_effective(*, force: bool = False) -> list[dict[str, Any]]:
    """生效指令列表的共享只读对象（路由热路径用，避免每条消息深拷贝整张表）。"""
    if not force:
        cached = await _cache.get("effective")
        if isinstance(cached, list):
            return cached
    try:
        overrides = await _load_overrides()
    except Exception as e:  # noqa: BLE001
        logger.debug("command_overrides_load_failed", error=repr(e))
        overrides = {}
    data = _build_effective(overrides)
    await _cache.set("effective", data, ttl=2.0)
    return data


async def get_commands(*, force: bool = False) -> list[dict[str, Any]]:
    """获取生效指令列表的副本（短缓存 2 秒；写操作会清当前进程缓存）。"""
    return copy.deepcopy(await _get_effective(force=force))


async def invalidate_cache() -> None:
    await _cache.clear()


async def list_commands_decorated(*, fresh: bool = False) -> list[dict[str, Any]]:
    return [decorate_command(c) for c in await get_commands(force=fresh)]


async def get_command(key: str, *, fresh: bool = False) -> dict[str, Any] | None:
    for c in await get_commands(force=fresh):
        if c["key"] == key:
            return c
    return None


async def command_names(*keys: str) -> dict[str, str]:
    """指令现在的名字（后台可能改过），用于在回复里提示「发 /xxx 看详细」。"""
    names = {c["key"]: c["name"] for c in await _get_effective()}
    return {k: names.get(k, k) for k in keys}


async def allowed(key: str, event: Any) -> bool:
    """这个群有没有关闭这条指令所属的功能。后台可以给指令换一个开关。"""
    from app.services import permissions

    cmd = next((c for c in (*await _get_effective(), *UNLISTED_COMMANDS) if key in (c["key"], *c["aliases"])), None)
    return not (cmd and cmd["feature"]) or await permissions.feature_allowed(event, cmd["feature"])


def _check_top_conflicts(commands: list[dict[str, Any]], custom_triggers: set[str]) -> None:
    seen: dict[str, str] = {}
    for cmd in commands:
        local: set[str] = set()
        for tok in [cmd["name"], *cmd["aliases"]]:
            low = str(tok).lower()
            if low in local:
                raise ValueError(f"指令 /{cmd['name']} 的名称与别名重复：{tok}")
            local.add(low)
            if low in seen and seen[low] != cmd["key"]:
                other = next((x["name"] for x in commands if x["key"] == seen[low]), seen[low])
                raise ValueError(f"「{tok}」与指令 /{other} 的名称/别名冲突")
            seen[low] = cmd["key"]
    top_tokens = set(seen.keys())
    bad_custom = sorted(t for t in custom_triggers if t.lower() in top_tokens)
    if bad_custom:
        raise ValueError(
            "以下自定义指令触发词与内置指令名称/别名冲突，请先调整自定义指令：" + "、".join(bad_custom[:6])
        )


def _validate_sub_tree(
    default_nodes: list[dict[str, Any]],
    payload: Any,
    *,
    current: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    by_path: dict[str, dict[str, Any]] = {}
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict) and item.get("path"):
                by_path[str(item["path"])] = item
    elif isinstance(payload, dict):
        for path, item in payload.items():
            if isinstance(item, dict):
                by_path[str(path)] = item
    default_flat = dict(_flatten_nodes(default_nodes))
    current_flat = dict(_flatten_nodes(current))
    unknown = [p for p in by_path if p not in default_flat]
    if unknown:
        raise ValueError(f"未知子指令路径：{', '.join(unknown[:4])}")
    out: dict[str, dict[str, Any]] = {}

    def walk(nodes: list[dict[str, Any]], parent: str) -> None:
        sibling_names: dict[str, str] = {}
        for d in nodes:
            path = f"{parent}.{d['key']}" if parent else d["key"]
            cur = current_flat.get(path, d)
            defo = default_flat[path]
            p = by_path.get(path)
            if p is None:
                name = str(cur["name"])
                aliases = list(cur.get("aliases") or [])
                desc = str(cur.get("desc") or "")
                example_args = str(cur.get("example_args") or "")
            else:
                name = validate_token(p.get("name", cur["name"]), field=f"子指令「{d['name']}」名称")
                aliases = normalize_aliases(
                    p.get("aliases", cur.get("aliases") or []), field=f"子指令「{name}」别名"
                )
                desc = str(p.get("desc", cur.get("desc") or "") or "").strip()[:300]
                example_args = str(p.get("example_args", cur.get("example_args") or "") or "").strip()[:300]
            local: set[str] = set()
            for tok in [name, *aliases]:
                low = tok.lower()
                if low in local:
                    raise ValueError(f"子指令「{name}」的名称与别名重复：{tok}")
                local.add(low)
                if low in sibling_names:
                    raise ValueError(
                        f"子指令「{name}」的名称/别名「{tok}」与同级子指令「{sibling_names[low]}」冲突"
                    )
                sibling_names[low] = name
            node = {
                "name": name,
                "aliases": aliases,
                "desc": desc,
                "example_args": example_args,
            }
            # 对比默认值，相同项不必写入覆盖（减少无效数据）
            if (
                name != defo["default_name"]
                or [x.lower() for x in aliases] != [x.lower() for x in defo["default_aliases"]]
                or desc != defo["default_desc"]
                or example_args != defo["default_example_args"]
            ):
                out[path] = node
            if d.get("children"):
                walk(d["children"], path)

    walk(default_nodes, "")
    return out


async def save_command(key: str, payload: dict[str, Any], *, username: str = "web") -> dict[str, Any]:
    """保存单条指令覆盖配置（名称/别名/子指令/说明/示例/开关/功能）。"""
    if key not in DEFAULT_MAP:
        raise ValueError(f"未知指令：{key}")
    current_all = await get_commands(force=True)
    current = next(c for c in current_all if c["key"] == key)
    default = DEFAULT_MAP[key]
    feature = str(payload.get("feature", current.get("feature") or "") or "").strip()
    from app.services import permissions

    valid_features = {"", *(f["key"] for f in permissions.FEATURES)}
    if feature not in valid_features:
        raise ValueError(f"未知功能开关：{feature}（可用：{', '.join(sorted(valid_features - {''}))} 或空）")
    name = validate_token(payload.get("name", current["name"]), field="主指令名")
    aliases = normalize_aliases(
        payload.get("aliases", current.get("aliases") or []), field=f"指令 /{name} 的别名"
    )
    local = [name.lower(), *(a.lower() for a in aliases)]
    if len(set(local)) != len(local):
        raise ValueError("主指令名与别名不能重复")
    summary = str(payload.get("summary", current.get("summary") or "") or "").strip()
    if len(summary) > 400:
        raise ValueError("简介最长 400 字符")
    details = _normalize_str_list(
        payload.get("details", current.get("details") or []), field="详细说明", max_items=30, max_len=600
    )
    examples = _normalize_str_list(
        payload.get("examples", current.get("examples") or []), field="示例", max_items=20, max_len=250
    )
    enabled = bool(payload.get("enabled", current.get("enabled", True)))
    sub_overrides: dict[str, dict[str, Any]] = {}
    if "subcommands" in payload and payload.get("subcommands") is not None:
        sub_overrides = _validate_sub_tree(default["subcommands"], payload.get("subcommands"), current=current["subcommands"])
    else:
        # 未提交子指令时沿用当前覆盖
        current_flat = dict(_flatten_nodes(current.get("subcommands") or []))
        for path, node in _flatten_nodes(default["subcommands"]):
            cur = current_flat.get(path, node)
            if (
                cur["name"] != node["default_name"]
                or [x.lower() for x in (cur.get("aliases") or [])]
                != [x.lower() for x in node["default_aliases"]]
                or cur.get("desc", "") != node["default_desc"]
                or cur.get("example_args", "") != node["default_example_args"]
            ):
                sub_overrides[path] = {
                    "name": cur["name"],
                    "aliases": list(cur.get("aliases") or []),
                    "desc": cur.get("desc", ""),
                    "example_args": cur.get("example_args", ""),
                }
    # 与其它指令做名称/别名冲突检查
    candidate_cmds: list[dict[str, Any]] = []
    for c in current_all:
        c2 = copy.deepcopy(c)
        if c["key"] == key:
            c2["name"] = name
            c2["aliases"] = aliases
        candidate_cmds.append(c2)
    async with db.async_session_factory() as session:
        custom_rows = (await session.execute(select(CustomCommand.trigger, CustomCommand.is_enabled))).all()
    custom_triggers = {str(t) for t, enabled_flag in custom_rows if enabled_flag}
    _check_top_conflicts(candidate_cmds, custom_triggers)

    override = {
        "name": name,
        "aliases": aliases,
        "enabled": enabled,
        "feature": feature,
        "summary": summary,
        "details": details,
        "examples": examples,
        "subcommands": sub_overrides,
    }
    now = utcnow()
    async with db.async_session_factory() as session:
        row = await session.get(CommandConfig, key)
        if row is None:
            row = CommandConfig(key=key, config_json="{}", updated_by="", updated_at=now)
            session.add(row)
        row.config_json = json.dumps(override, ensure_ascii=False, separators=(",", ":"))
        row.updated_by = str(username or "web")[:64]
        row.updated_at = now
        await session.commit()
    await invalidate_cache()
    logger.info("command_config_saved", key=key, name=name, by=username)
    updated = await get_command(key, fresh=True)
    return decorate_command(updated or current)


async def reset_command(key: str, *, username: str = "web") -> dict[str, Any]:
    if key not in DEFAULT_MAP:
        raise ValueError(f"未知指令：{key}")
    async with db.async_session_factory() as session:
        row = await session.get(CommandConfig, key)
        if row is not None:
            await session.delete(row)
            await session.commit()
    await invalidate_cache()
    logger.info("command_config_reset", key=key, by=username)
    updated = await get_command(key, fresh=True)
    return decorate_command(updated or DEFAULT_MAP[key])


def _known_words(cmd: dict[str, Any], commands: list[dict[str, Any]]) -> set[str]:
    """可以直接接在指令后面的中文：子指令、「文字」、经验类别；/help 后面还可以接指令名和分类。"""
    words = {"文字", *(str(t).lower() for n in cmd["subcommands"] for t in (n["name"], *n["aliases"]))}
    if cmd["key"] == "exp":
        words |= {a for c in load("sbxp")["categories"] for a in (c["name"].lower(), *c["aliases"])}
    if cmd["key"] == "help":
        words |= {str(t).lower() for c in commands for t in (c["name"], *c["aliases"])} | {label.lower() for label in CATEGORY_LABELS.values()}
    return words


async def _route_glued(body: str, token: str, commands: list[dict[str, Any]]) -> dict[str, Any]:
    """处理指令和后面的字连在一起的情况，token 是第一个词。

    指令后面必须有空格，所以「/coopkick」不是 /coop 查询 kick，「/mc被ban了」也只是聊天。
    只有 /监控列表、/nw文字 这类后面刚好是认得的词，才补上空格。
    """
    static = max((t for t in _STATIC_TOP_TOKENS if token.startswith(t)), key=len, default=None)
    if static is None:
        return {"kind": "pass"}
    key = _STATIC_TOP_TOKENS[static]
    cmd = next((c for c in commands if c["key"] == key), None)
    if cmd is None or token[len(static) :].lower() not in _known_words(cmd, commands):
        return {"kind": "block", "reason": "chat", "command": key}
    spaced = f"/{static} {body[len(static) :]}"
    result = await route_text(spaced, commands)
    return {**result, "kind": "rewrite", "text": spaced} if result["kind"] == "pass" else result


async def route_text(text: str, commands: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """按当前配置解析输入文本：pass / rewrite / block。不是任何指令时是 pass，而且没有 command。"""
    raw = str(text or "").strip()
    if not raw:
        return {"kind": "pass"}
    body = raw[1:].lstrip() if raw[:1] in ("/", "／") else raw
    if not body:
        return {"kind": "pass"}
    tokens = body.split()
    if not tokens:
        return {"kind": "pass"}
    first_low = tokens[0].lower()
    if commands is None:
        commands = await _get_effective()
    top_map: dict[str, dict[str, Any]] = {}
    for c in commands:
        for tok in [c["name"], *(c.get("aliases") or [])]:
            top_map[str(tok).lower()] = c
    cmd = top_map.get(first_low)
    if cmd is None and first_low in UNLISTED:
        return {"kind": "pass", "command": first_low}
    if cmd is None:
        if first_low in _STATIC_TOP_TOKENS:
            return {"kind": "block", "reason": "removed_command", "command": _STATIC_TOP_TOKENS[first_low]}
        return await _route_glued(body, tokens[0], commands)
    if not cmd.get("enabled", True):
        return {"kind": "block", "reason": "disabled", "command": cmd["key"]}
    out_tokens = [cmd["dispatch"]]
    rest = tokens[1:]
    idx = 0
    nodes = cmd.get("subcommands") or []
    while nodes and idx < len(rest):
        tok = rest[idx].lower()
        eff: dict[str, dict[str, Any]] = {}
        defaults: dict[str, dict[str, Any]] = {}
        for n in nodes:
            for t in [n["name"], *(n.get("aliases") or [])]:
                eff[str(t).lower()] = n
            for t in [n.get("default_name", n["name"]), *(n.get("default_aliases") or [])]:
                defaults[str(t).lower()] = n
        node = eff.get(tok)
        if node is None:
            if tok in defaults:
                return {"kind": "block", "reason": "removed_subcommand", "command": cmd["key"]}
            break
        out_tokens.append(node["dispatch"])
        idx += 1
        gap = int(node.get("gap") or 0)
        for _ in range(gap):
            if idx < len(rest):
                out_tokens.append(rest[idx])
                idx += 1
        nodes = node.get("children") or []
    if raw[:1] == "/" and not raw[1:2].isspace() and out_tokens == tokens[: len(out_tokens)]:
        return {"kind": "pass", "command": cmd["key"]}
    # 只替换指令部分，参数原样保留（自定义回复等参数里的换行/连续空格不能被压缩）
    tail = body
    for _ in out_tokens:
        tail = tail.lstrip()
        tail = tail[len(tail.split(None, 1)[0]) :]
    new_text = "/" + " ".join(out_tokens) + tail
    return {"kind": "rewrite", "text": new_text, "command": cmd["key"]}


async def preview_route(text: str) -> dict[str, Any]:
    return await route_text(text, await get_commands(force=True))

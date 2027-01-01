"""通用输出模板系统（控制台可自定义所有指令输出文本，保存后 Bot 约 2 秒生效）。

设计：
- 每个输出点有唯一 key（如 ``sb.result``、``mayor.result``），默认模板定义在
  ``app/services/output_system/defaults_*.py``（纯 Jinja2 文本）。
- 后台「输出模板」页可逐个修改 / 预览 / 恢复默认；覆盖值写入 ``output_templates`` 表。
- 渲染使用 Jinja2 沙箱环境（SandboxedEnvironment）+ StrictUndefined，禁止访问下划线属性 /
  导入；过滤函数限制为安全集合。模板语法错误在保存前校验；运行期若模板异常自动回退默认模板并记日志。
- 输出使用 2 秒短缓存读取覆盖表；Web 保存后清本进程缓存，Bot 最多 2 秒后读取到新模板。
"""

from __future__ import annotations

import copy
import re
from contextvars import ContextVar
from functools import lru_cache
from typing import Any

import structlog
from jinja2 import StrictUndefined, TemplateSyntaxError, UndefinedError
from jinja2.sandbox import SandboxedEnvironment
from sqlalchemy import delete, select

import app.database as db
from app.core import wording
from app.core.cache import AsyncTTLCache
from app.core.timeutil import fmt_time, utcnow
from app.database.models_ops import OutputTemplate
from app.services.output_system.defaults_common import DEFS as COMMON_DEFS
from app.services.output_system.defaults_extra import DEFS as EXTRA_DEFS
from app.services.output_system.defaults_market import DEFS as MARKET_DEFS
from app.services.output_system.defaults_mayor import DEFS as MAYOR_DEFS
from app.services.output_system.defaults_requests import DEFS as REQUEST_DEFS
from app.services.output_system.defaults_skyblock import DEFS as SKYBLOCK_DEFS
from app.services.output_system.defaults_updates import DEFS as UPDATES_DEFS

logger = structlog.get_logger("output_system")

MAX_TEMPLATE_LEN = 12000

CATEGORY_META: list[dict[str, str]] = [
    {"key": "common", "label": "通用 / 基础查询", "icon": "🔎"},
    {"key": "hypixel", "label": "Hypixel 查询", "icon": "🎮"},
    {"key": "skyblock", "label": "SkyBlock / 资产", "icon": "⛏"},
    {"key": "market", "label": "市场行情 / 价格监控", "icon": "💹"},
    {"key": "updates", "label": "更新订阅 / 通知 / 后台", "icon": "🔔"},
    {"key": "mayor", "label": "市长与特殊市长", "icon": "🗳"},
]
CATEGORY_LABELS = {c["key"]: c["label"] for c in CATEGORY_META}


def _fmt_num(value: Any, digits: int = 2) -> str:
    from app.services.skyblock.format import fmt_num

    return fmt_num(value, int(digits))


def _plain(value: Any) -> str:
    """去掉 § 颜色代码，以及 Hypixel 资源包专用、文字里显示不出来的小图示。"""
    return re.sub(r"§.|[\ue000-\uf8ff] ?", "", str(value or ""))


def _comma(value: Any) -> str:
    try:
        return f"{int(float(value)):,}"
    except (TypeError, ValueError):
        return str(value)


def _pct(value: Any, digits: int = 1) -> str:
    try:
        return f"{float(value):.{int(digits)}f}%"
    except (TypeError, ValueError):
        return str(value)


def _clip(value: Any, limit: int = 100) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[: max(0, int(limit) - 1)].rstrip() + "…"


def _upper(value: Any) -> str:
    return str(value or "").upper()


def _lower(value: Any) -> str:
    return str(value or "").lower()


def _time(value: Any, fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    return fmt_time(value, fmt)


_MAX_LOOP = 200
_loops: ContextVar[list[int]] = ContextVar("template_loops")  # 这次还能用几次 range()


def _range(*args: int) -> range:
    """模板里的 range() 每层最多 200 次、最多套两层，避免写错时把网站或机器人卡住。"""
    numbers = range(*args)
    left = _loops.get()
    if len(numbers) > _MAX_LOOP or left[0] <= 0:
        raise ValueError(f"range() 每层最多 {_MAX_LOOP} 次，一条回复里最多用 {_MAX_LOOP} 次")
    left[0] -= 1
    return numbers


def _build_env() -> SandboxedEnvironment:
    env = SandboxedEnvironment(
        autoescape=False,
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=False,
        lstrip_blocks=False,
    )
    env.globals = {"range": _range}
    env.filters.update(
        {
            "num": _fmt_num,
            "comma": _comma,
            "plain": _plain,
            "pct": _pct,
            "clip": _clip,
            "time": _time,
            "upper": _upper,
            "lower": _lower,
        }
    )
    return env


_env = _build_env()


def _sample_context(meta: dict[str, Any]) -> dict[str, Any]:
    ctx = {str(v["name"]): v.get("sample") for v in meta.get("variables") or []}
    extra = meta.get("extra_sample") or {}
    if isinstance(extra, dict):
        for k, v in extra.items():
            ctx.setdefault(str(k), copy.deepcopy(v))
    return ctx


def sample_context(key: str) -> dict[str, Any]:
    return _sample_context(DEF_MAP[key])


@lru_cache(maxsize=512)
def _compile(template_text: str):
    """编译模板（按内容缓存；同一模板不必每次渲染都重新编译）。"""
    return _env.from_string(str(template_text))


def _render_content(key: str, content: str, ctx: dict[str, Any]) -> str:
    tmpl = _compile(content)
    _loops.set([_MAX_LOOP + 1])
    return wording.swap(str(tmpl.render(**wording.protect(key, ctx))))


def render_default(key: str, **ctx: Any) -> str:
    """仅使用代码内默认模板同步渲染（不读数据库；用于兼容同步调用/测试）。"""
    meta = DEF_MAP.get(key)
    if meta is None:
        return ""
    try:
        return _render_content(key, str(meta["default"]), ctx)
    except Exception as e:  # noqa: BLE001
        logger.warning("output_default_render_failed", key=key, error=repr(e))
        return ""


_LOOP_ALIAS_RE = re.compile(r"\{%-?\s*for\s+([A-Za-z_]\w*)\s+in\s+([A-Za-z_]\w*)\b")
_IDENT_RE = re.compile(r"^[A-Za-z_]\w*$")
_MAX_FIELDS_PER_VAR = 60


def _loop_aliases(template_text: str) -> dict[str, str]:
    """从默认模板里提取 for alias in var 的循环变量名（用于嵌套字段点击插入）。"""
    aliases: dict[str, str] = {}
    for alias, var in _LOOP_ALIAS_RE.findall(str(template_text or "")):
        aliases.setdefault(var, alias)
    return aliases


def _nested_fields(
    var_name: str, sample: Any, aliases: dict[str, str]
) -> list[dict[str, Any]]:
    """根据示例值自动展开对象的嵌套字段（含列表项字段），供后台变量面板完整展示。"""
    fields: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(insert_name: str, path: str, sample_value: Any) -> None:
        if len(fields) >= _MAX_FIELDS_PER_VAR or not insert_name or insert_name in seen:
            return
        seen.add(insert_name)
        fields.append(
            {
                "name": insert_name,
                "path": path,
                "desc": f"字段 {path}（点击插入 {{{{ {insert_name} }}}}）",
                "sample": sample_value,
            }
        )

    def walk_dict(
        value: dict[str, Any], display_path: str, insert_path: str, depth: int
    ) -> None:
        if depth > 3:
            return
        for k, v in value.items():
            if not isinstance(k, str) or not _IDENT_RE.match(k):
                continue
            if len(fields) >= _MAX_FIELDS_PER_VAR:
                return
            sub_path = f"{display_path}.{k}" if display_path else k
            sub_insert = f"{insert_path}.{k}" if insert_path else k
            add(sub_insert, sub_path, v)
            if isinstance(v, dict):
                walk_dict(v, sub_path, sub_insert, depth + 1)
            elif isinstance(v, list) and v and isinstance(v[0], dict):
                walk_dict(v[0], f"{sub_path}[]", f"{sub_insert}[0]", depth + 1)

    if isinstance(sample, dict):
        walk_dict(sample, var_name, var_name, 0)
    elif isinstance(sample, list) and sample and isinstance(sample[0], dict):
        alias = aliases.get(var_name)
        insert_root = alias or f"{var_name}[0]"
        walk_dict(sample[0], f"{var_name}[]", insert_root, 0)
    return fields


def _attach_variable_fields(meta: dict[str, Any]) -> None:
    aliases = _loop_aliases(str(meta.get("default") or ""))
    for v in meta.get("variables") or []:
        if isinstance(v, dict):
            v["fields"] = _nested_fields(str(v.get("name") or ""), v.get("sample"), aliases)


def _assemble_defs() -> list[dict[str, Any]]:
    raw = [*COMMON_DEFS, *SKYBLOCK_DEFS, *EXTRA_DEFS, *MARKET_DEFS, *UPDATES_DEFS, *MAYOR_DEFS, *REQUEST_DEFS]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        d = copy.deepcopy(item)
        key = str(d["key"])
        if key in seen:
            raise RuntimeError(f"重复的输出模板 key：{key}")
        seen.add(key)
        d.setdefault("description", "")
        d.setdefault("variables", [])
        d.setdefault("extra_sample", {})
        d["category_label"] = CATEGORY_LABELS.get(str(d.get("category") or "common"), str(d.get("category") or ""))
        _attach_variable_fields(d)
        out.append(d)
    return out


DEFS: list[dict[str, Any]] = _assemble_defs()
DEF_MAP: dict[str, dict[str, Any]] = {str(d["key"]): d for d in DEFS}

_cache: AsyncTTLCache[dict[str, str]] = AsyncTTLCache(maxsize=2, default_ttl=2.0)


async def _load_overrides() -> dict[str, str]:
    async with db.async_session_factory() as session:
        rows = (await session.execute(select(OutputTemplate))).scalars().all()
    return {r.key: r.content for r in rows if r.key in DEF_MAP}


async def get_overrides(*, fresh: bool = False) -> dict[str, str]:
    if not fresh:
        cached = await _cache.get("overrides")
        if isinstance(cached, dict):
            return cached
    try:
        data = await _load_overrides()
    except Exception as e:  # noqa: BLE001
        logger.debug("output_overrides_load_failed", error=repr(e))
        data = {}
    await _cache.set("overrides", data, ttl=2.0)
    return data


async def invalidate_cache() -> None:
    await _cache.clear()


async def render(key: str, **ctx: Any) -> str:
    """按控制台覆盖（或默认）渲染输出；模板异常自动回退默认模板，不向调用方抛错。"""
    meta = DEF_MAP.get(key)
    if meta is None:
        logger.warning("unknown_output_key", key=key)
        return ""
    overrides = await get_overrides()
    content = overrides.get(key) or str(meta["default"])
    try:
        return _render_content(key, content, ctx)
    except Exception as e:  # noqa: BLE001
        logger.warning("output_render_failed_fallback_default", key=key, error=repr(e))
        try:
            return _render_content(key, str(meta["default"]), ctx)
        except Exception as e2:  # noqa: BLE001
            logger.error("output_default_render_failed", key=key, error=repr(e2))
            return ""


def validate(key: str, content: Any) -> dict[str, Any]:
    """校验模板语法并用示例数据试渲染；返回预览结果，失败抛出 ValueError（中文原因）。"""
    if key not in DEF_MAP:
        raise ValueError(f"未知输出模板：{key}")
    text = str(content if content is not None else "").strip("\n")
    if not text.strip():
        raise ValueError("模板内容不能为空；如需恢复默认请点击「恢复默认」")
    if len(text) > MAX_TEMPLATE_LEN:
        raise ValueError(f"模板最长 {MAX_TEMPLATE_LEN} 字符（当前 {len(text)}）")
    meta = DEF_MAP[key]
    try:
        _compile(text)
    except TemplateSyntaxError as e:
        raise ValueError(f"模板语法错误（第 {e.lineno} 行）：{e.message}") from e
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"模板语法错误：{e}") from e
    ctx = _sample_context(meta)
    try:
        preview = _render_content(key, text, ctx)
    except UndefinedError as e:
        raise ValueError(f"模板使用了未定义变量：{e.message}（可用变量见变量表）") from e
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"模板渲染失败：{e}") from e
    return {"key": key, "preview": preview, "length": len(preview)}


def _decorate(key: str, override: str | None) -> dict[str, Any]:
    meta = DEF_MAP[key]
    default = str(meta["default"])
    effective = override if (override is not None and str(override).strip()) else default
    item = {
        "key": key,
        "label": str(meta.get("label") or key),
        "command": str(meta.get("command") or ""),
        "category": str(meta.get("category") or "common"),
        "category_label": meta.get("category_label") or CATEGORY_LABELS.get(str(meta.get("category") or ""), ""),
        "description": str(meta.get("description") or ""),
        "default": default,
        "content": effective,
        "is_overridden": bool(override is not None and str(override).strip()),
        "variables": copy.deepcopy(meta.get("variables") or []),
        "sample_context": _sample_context(meta),
    }
    try:
        item["preview"] = _render_content(key, effective, item["sample_context"])
        item["render_error"] = ""
    except Exception as e:  # noqa: BLE001
        item["preview"] = ""
        item["render_error"] = str(e)
    return item


async def list_templates() -> dict[str, Any]:
    overrides = await get_overrides(fresh=True)
    items = [_decorate(d["key"], overrides.get(d["key"])) for d in DEFS]
    return {
        "items": items,
        "total": len(items),
        "overridden": sum(1 for x in items if x["is_overridden"]),
        "categories": CATEGORY_META,
        "syntax": {
            "variables": "{{ name }}",
            "filters": ["num", "comma", "plain", "pct", "clip", "time", "upper", "lower", "default", "join", "length", "round", "int"],
            "loops": "{% for it in items %}...{% endfor %}",
            "conditions": "{% if cond %}...{% else %}...{% endif %}",
            "max_length": MAX_TEMPLATE_LEN,
        },
    }


async def save_template(key: str, content: Any, *, username: str = "web") -> dict[str, Any]:
    if key not in DEF_MAP:
        raise ValueError(f"未知输出模板：{key}")
    checked = validate(key, content)
    text = str(content if content is not None else "").strip("\n")
    now = utcnow()
    async with db.async_session_factory() as session:
        row = await session.get(OutputTemplate, key)
        if row is None:
            row = OutputTemplate(key=key, content="", updated_by="", updated_at=now)
            session.add(row)
        row.content = text
        row.updated_by = str(username or "web")[:64]
        row.updated_at = now
        await session.commit()
    await invalidate_cache()
    logger.info("output_template_saved", key=key, by=username, length=len(text))
    result = _decorate(key, text)
    result["preview"] = checked["preview"]
    return result


async def reset_template(key: str, *, username: str = "web") -> dict[str, Any]:
    if key not in DEF_MAP:
        raise ValueError(f"未知输出模板：{key}")
    async with db.async_session_factory() as session:
        row = await session.get(OutputTemplate, key)
        if row is not None:
            await session.delete(row)
            await session.commit()
    await invalidate_cache()
    logger.info("output_template_reset", key=key, by=username)
    return _decorate(key, None)


async def reset_all(*, username: str = "web") -> dict[str, Any]:
    async with db.async_session_factory() as session:
        result = await session.execute(delete(OutputTemplate))
        await session.commit()
    await invalidate_cache()
    count = int(result.rowcount or 0)
    logger.info("output_templates_reset_all", count=count, by=username)
    return {"ok": True, "deleted": count}


async def preview_template(key: str, content: Any) -> dict[str, Any]:
    if key not in DEF_MAP:
        raise ValueError(f"未知输出模板：{key}")
    checked = validate(key, content)
    return {"ok": True, "key": key, "preview": checked["preview"], "length": checked["length"]}

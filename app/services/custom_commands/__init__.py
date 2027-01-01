"""自定义指令 / 自定义缩写服务（Web 后台管理，Bot 端动态生效）。

- kind="alias"：把触发词重写为内置指令（支持 `{args}` 占位；未写时自动追加参数）
- kind="reply"：命中触发词后直接回复自定义文本（支持 {args}/{qq}/{group}/{time}/{date}）
- 触发词不得与内置指令 / 保留字冲突；Bot 端缓存 10 秒，后台修改约 10 秒内生效
- 使用次数落库；管理操作记审计日志
"""

from __future__ import annotations

import re
from typing import Any

import structlog
from sqlalchemy import select

import app.database as db
from app.core.timeutil import now_local
from app.core.cache import AsyncTTLCache
from app.database.models_ops import CustomCommand
from app.services.command_registry import STATIC_TOKENS

logger = structlog.get_logger("custom_commands")

# 内置指令名与别名（含预留的管理指令）——触发词不得与其冲突
# 直接取自指令注册表，新增/改名内置指令时不必再维护第二份名单
RESERVED: set[str] = {"echo", *STATIC_TOKENS}

_TRIGGER_RE = re.compile(r"^[\w\-]{1,32}$", re.UNICODE)
_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_]+)\}")
_cache: AsyncTTLCache[dict[str, dict[str, Any]]] = AsyncTTLCache(maxsize=4, default_ttl=10.0)


def normalize_trigger(raw: Any) -> str:
    """规范化触发词：去前导斜杠/空白、ASCII 转小写；拒绝空格与非法字符。"""
    s = str(raw or "").strip()
    while s[:1] in ("/", "／"):
        s = s[1:].strip()
    s = s.lower()
    if not s:
        raise ValueError("触发词不能为空")
    if len(s) > 32:
        raise ValueError("触发词最长 32 个字符")
    if not _TRIGGER_RE.fullmatch(s):
        raise ValueError("触发词只能包含中英文、数字、下划线和连字符，不能有空格")
    if s in RESERVED:
        raise ValueError(f"「{s}」是内置指令/保留字，不能作为自定义触发词")
    return s


def split_incoming(text: str) -> tuple[str, str]:
    """把消息纯文本拆为 (触发词, 剩余参数)；忽略前导 / 或 ／。"""
    s = str(text or "").strip()
    if s[:1] in ("/", "／"):
        s = s[1:].lstrip()
    if not s:
        return "", ""
    parts = s.split(None, 1)
    trigger = parts[0].lower()
    args = parts[1].strip() if len(parts) > 1 else ""
    return trigger, args


def validate_fields(
    *,
    trigger: Any,
    kind: str,
    target: Any,
    description: Any = "",
    feature: Any = "",
    require_admin: Any = False,
) -> dict[str, Any]:
    from app.services import permissions

    trig = normalize_trigger(trigger)
    kind_n = str(kind or "reply").strip().lower()
    if kind_n not in ("alias", "reply"):
        raise ValueError("指令类型只能是 alias（缩写别名）或 reply（固定回复）")
    target_s = str(target or "").rstrip()
    if not target_s:
        raise ValueError("目标内容不能为空")
    if kind_n == "reply":
        if len(target_s) > 4000:
            raise ValueError("回复文本最长 4000 字符")
    else:
        if len(target_s) > 500:
            raise ValueError("别名目标最长 500 字符")
        first = target_s.lstrip("/／").split(None, 1)[0].lower() if target_s.strip() else ""
        if not first or not re.fullmatch(r"[\w\-]+", first):
            raise ValueError("别名目标应为内置指令，如 /sb {args} 或 /networth {args}")
        if first in ("customcmd", "自定义指令"):
            raise ValueError("别名目标不能指向自定义指令管理命令")
    feat = str(feature or "").strip().lower()
    valid_features = {f["key"] for f in permissions.FEATURES}
    if feat and feat not in valid_features:
        raise ValueError(f"未知功能开关：{feat}（可用：{', '.join(sorted(valid_features))} 或留空）")
    desc = str(description or "").strip()[:255]
    if len(str(description or "")) > 255:
        raise ValueError("说明最长 255 字符")
    return {
        "trigger": trig,
        "kind": kind_n,
        "target": target_s,
        "description": desc,
        "feature": feat,
        "require_admin": bool(require_admin),
    }


def render_alias_target(target: str, args: str = "") -> str:
    """把别名目标展开为最终发送给内置指令的文本（带 / 前缀）。"""
    t = str(target or "").strip()
    if not t:
        return ""
    if t[:1] not in ("/", "／"):
        t = "/" + t
    else:
        t = "/" + t[1:]
    args = str(args or "").strip()
    if "{args}" in t:
        out = t.replace("{args}", args)
    elif args:
        out = f"{t} {args}"
    else:
        out = t
    out = re.sub(r"\s+", " ", out).strip()
    if out.endswith(" /"):
        out = out[:-2]
    return out


def render_reply(
    template: str, *, args: str = "", qq: str = "", group: str = "", extra: dict[str, str] | None = None
) -> str:
    """渲染固定回复文本（仅替换白名单占位符，其他花括号保持原样）。"""
    now = now_local()
    values = {
        "args": str(args or ""),
        "target": str(args or ""),
        "qq": str(qq or ""),
        "user": str(qq or ""),
        "group": str(group or ""),
        "time": now.strftime("%Y-%m-%d %H:%M:%S"),
        "date": now.strftime("%Y-%m-%d"),
    }
    if extra:
        values.update({str(k): str(v) for k, v in extra.items()})

    def _sub(match: re.Match[str]) -> str:
        key = match.group(1).lower()
        return values.get(key, match.group(0))

    return _PLACEHOLDER_RE.sub(_sub, str(template or ""))


def serialize(row: CustomCommand) -> dict[str, Any]:
    return {
        "id": row.id,
        "trigger": row.trigger,
        "kind": row.kind,
        "target": row.target,
        "description": row.description or "",
        "feature": row.feature or "",
        "require_admin": bool(row.require_admin),
        "is_enabled": bool(row.is_enabled),
        "use_count": int(row.use_count or 0),
        "created_by": row.created_by or "",
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


async def _validate_alias_target(fields: dict[str, Any]) -> None:
    """校验别名目标指向当前生效的内置指令（支持后台改名后的新名称/别名）。"""
    if fields.get("kind") != "alias":
        return
    try:
        from app.services import command_registry

        cmds = await command_registry.get_commands()
    except Exception:  # noqa: BLE001
        return
    first = str(fields.get("target") or "").lstrip("/／").split(None, 1)[0].lower()
    match = None
    for c in cmds:
        tokens = {str(t).lower() for t in [c.get("name"), *(c.get("aliases") or [])]}
        if first in tokens:
            match = c
            break
    if match is None:
        raise ValueError(f"别名目标「{first}」不是当前内置指令；请填写例如 /sb {{args}} 或 /networth {{args}}")
    if match.get("key") == "customcmd":
        raise ValueError("别名目标不能指向自定义指令管理命令")
    if not match.get("enabled", True):
        raise ValueError(f"别名目标指令 /{match.get('name')} 已被停用")


async def _check_dynamic_command_conflict(trigger: str) -> None:
    """检查触发词不与当前生效的内置指令名/别名冲突（指令名称可在后台修改）。"""
    try:
        from app.services import command_registry

        cmds = await command_registry.get_commands()
    except Exception:  # noqa: BLE001
        return
    low = str(trigger or "").lower()
    for c in cmds:
        tokens = {str(t).lower() for t in [c.get("name"), *(c.get("aliases") or [])]}
        if low in tokens:
            raise ValueError(f"触发词「{trigger}」与内置指令 /{c.get('name')} 的名称/别名冲突")
    return None


async def invalidate_cache() -> None:
    await _cache.clear()


async def list_commands() -> list[dict[str, Any]]:
    async with db.async_session_factory() as session:
        rows = (await session.execute(select(CustomCommand).order_by(CustomCommand.id.asc()))).scalars().all()
    return [serialize(r) for r in rows]


async def get_command(command_id: int) -> dict[str, Any] | None:
    async with db.async_session_factory() as session:
        row = await session.get(CustomCommand, command_id)
    return serialize(row) if row else None


async def upsert_command(payload: dict[str, Any], *, username: str = "web", command_id: int | None = None) -> dict[str, Any]:
    fields = validate_fields(
        trigger=payload.get("trigger"),
        kind=payload.get("kind", "reply"),
        target=payload.get("target"),
        description=payload.get("description", ""),
        feature=payload.get("feature", ""),
        require_admin=payload.get("require_admin", False),
    )
    await _check_dynamic_command_conflict(fields["trigger"])
    await _validate_alias_target(fields)
    async with db.async_session_factory() as session:
        if command_id is not None:
            row = await session.get(CustomCommand, command_id)
            if row is None:
                raise ValueError("自定义指令不存在")
            other = (
                await session.execute(
                    select(CustomCommand).where(
                        CustomCommand.trigger == fields["trigger"], CustomCommand.id != command_id
                    )
                )
            ).scalars().first()
            if other is not None:
                raise ValueError(f"触发词「{fields['trigger']}」已被占用")
        else:
            row = (
                await session.execute(select(CustomCommand).where(CustomCommand.trigger == fields["trigger"]))
            ).scalars().first()
            if row is None:
                row = CustomCommand(trigger=fields["trigger"], created_by=username[:64])
                session.add(row)
        row.kind = fields["kind"]
        row.target = fields["target"]
        row.description = fields["description"]
        row.feature = fields["feature"]
        row.require_admin = fields["require_admin"]
        if "is_enabled" in payload and payload["is_enabled"] is not None:
            row.is_enabled = bool(payload["is_enabled"])
        await session.commit()
        await session.refresh(row)
        out = serialize(row)
    await invalidate_cache()
    logger.info("custom_command_saved", trigger=out["trigger"], kind=out["kind"], by=username)
    return out


async def patch_command(command_id: int, payload: dict[str, Any], *, username: str = "web") -> dict[str, Any] | None:
    async with db.async_session_factory() as session:
        row = await session.get(CustomCommand, command_id)
        if row is None:
            return None
        merged = {
            "trigger": payload.get("trigger", row.trigger),
            "kind": payload.get("kind", row.kind),
            "target": payload.get("target", row.target),
            "description": payload.get("description", row.description),
            "feature": payload.get("feature", row.feature),
            "require_admin": payload.get("require_admin", row.require_admin),
        }
        fields = validate_fields(**merged)
        await _check_dynamic_command_conflict(fields["trigger"])
        await _validate_alias_target(fields)
        other = (
            await session.execute(
                select(CustomCommand).where(
                    CustomCommand.trigger == fields["trigger"], CustomCommand.id != command_id
                )
            )
        ).scalars().first()
        if other is not None:
            raise ValueError(f"触发词「{fields['trigger']}」已被占用")
        for key, val in fields.items():
            setattr(row, key, val)
        if payload.get("is_enabled") is not None:
            row.is_enabled = bool(payload["is_enabled"])
        await session.commit()
        await session.refresh(row)
        out = serialize(row)
    await invalidate_cache()
    logger.info("custom_command_patched", id=command_id, by=username)
    return out


async def delete_command(command_id: int) -> bool:
    async with db.async_session_factory() as session:
        row = await session.get(CustomCommand, command_id)
        if row is None:
            return False
        await session.delete(row)
        await session.commit()
    await invalidate_cache()
    return True


async def increment_use(command_id: int) -> None:
    try:
        async with db.async_session_factory() as session:
            row = await session.get(CustomCommand, command_id)
            if row is not None:
                row.use_count = int(row.use_count or 0) + 1
                await session.commit()
    except Exception as e:  # noqa: BLE001
        logger.debug("custom_command_use_count_failed", id=command_id, error=repr(e))


async def get_enabled_map() -> dict[str, dict[str, Any]]:
    """Bot 端缓存的启用指令表：trigger -> dict。缓存 10 秒。"""
    cached = await _cache.get("enabled")
    if isinstance(cached, dict):
        return cached
    try:
        async with db.async_session_factory() as session:
            rows = (
                await session.execute(select(CustomCommand).where(CustomCommand.is_enabled.is_(True)))
            ).scalars().all()
            data = {r.trigger: serialize(r) for r in rows}
    except Exception as e:  # noqa: BLE001
        logger.debug("custom_command_load_failed", error=repr(e))
        return {}
    await _cache.set("enabled", data, ttl=10.0)
    return data


async def match_incoming(text: str, kind: str | None = None) -> tuple[dict[str, Any] | None, str]:
    """匹配消息触发词，返回 (指令字典, 参数)。"""
    trigger, args = split_incoming(text)
    if not trigger:
        return None, ""
    mapping = await get_enabled_map()
    cmd = mapping.get(trigger)
    if cmd is None:
        return None, ""
    if kind and cmd.get("kind") != kind:
        return None, ""
    return cmd, args

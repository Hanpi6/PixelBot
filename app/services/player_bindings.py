"""玩家绑定（QQ ↔ Minecraft 账号）：管理后台与用户网站共用。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete as remove
from sqlalchemy import select, update

import app.database as db
from app.database.models_business import PlayerBinding
from app.services.minecraft import player as mc_player


def serialize(r: PlayerBinding) -> dict[str, Any]:
    return {
        "id": r.id,
        "qq_id": r.qq_id,
        "minecraft_uuid": r.minecraft_uuid,
        "minecraft_name": r.minecraft_name,
        "is_default": bool(r.is_default),
        "created_at": r.created_at,
    }


async def list_bindings(qq: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
    stmt = select(PlayerBinding).order_by(PlayerBinding.id.desc()).limit(limit)
    if qq:
        stmt = stmt.where(PlayerBinding.qq_id == str(qq))
    async with db.async_session_factory() as session:
        return [serialize(r) for r in (await session.execute(stmt)).scalars().all()]


async def default_for(qq: str) -> dict[str, Any] | None:
    """这个 QQ 查自己时使用的玩家：优先默认绑定，没有设默认时用最近添加的。"""
    stmt = select(PlayerBinding).where(PlayerBinding.qq_id == str(qq)).order_by(PlayerBinding.is_default.desc(), PlayerBinding.id.desc()).limit(1)
    async with db.async_session_factory() as session:
        row = (await session.execute(stmt)).scalars().first()
        return serialize(row) if row is not None else None


async def owner_of(uuid: str) -> str | None:
    """绑定了这名玩家的 QQ；有好几个时，取设为默认的、最早绑定的。"""
    stmt = select(PlayerBinding.qq_id).where(PlayerBinding.minecraft_uuid == uuid).order_by(PlayerBinding.is_default.desc(), PlayerBinding.id).limit(1)
    async with db.async_session_factory() as session:
        return (await session.execute(stmt)).scalars().first()


async def rename(uuid: str, name: str) -> None:
    """查到真实 ID 后更新绑定里的旧名字。改名、绑定时没有查到真实 ID 都会用到。"""
    async with db.async_session_factory() as session:
        await session.execute(update(PlayerBinding).where(PlayerBinding.minecraft_uuid == uuid).values(minecraft_name=name))
        await session.commit()


async def _resolve(name: str, uuid: str) -> tuple[str, str]:
    """换成真实的玩家 ID 和 UUID；解析失败抛 ValueError。"""
    try:
        uuid, real = await mc_player.identify(uuid or name, fallback=name or uuid[:16])
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"无法获取 Minecraft 玩家信息：{e}") from e
    return real, uuid


async def add(qq: str, name: str = "", uuid: str = "") -> dict[str, Any]:
    """一个 QQ 只绑定一个玩家，新的会替换旧的。"""
    qq, name, uuid = qq.strip(), name.strip(), uuid.strip()
    if not qq.isdigit():
        raise ValueError("qq_id 必须是数字")
    if not name and not uuid:
        raise ValueError("请填写 Minecraft 玩家名（或 UUID）")
    name, uuid = await _resolve(name, uuid)
    async with db.async_session_factory() as session:
        await session.execute(remove(PlayerBinding).where(PlayerBinding.qq_id == qq, PlayerBinding.minecraft_uuid != uuid))
        row = (
            await session.execute(
                select(PlayerBinding).where(PlayerBinding.qq_id == qq, PlayerBinding.minecraft_uuid == uuid)
            )
        ).scalars().first()
        updated = row is not None
        if row is None:
            row = PlayerBinding(qq_id=qq, minecraft_uuid=uuid)
            session.add(row)
        row.minecraft_name, row.is_default = name, True
        await session.commit()
        await session.refresh(row)
        return {**serialize(row), "ok": True, "updated": updated}


async def set_default(binding_id: int, qq: str) -> dict[str, Any] | None:
    async with db.async_session_factory() as session:
        row = await session.get(PlayerBinding, binding_id)
        if row is None or row.qq_id != qq:
            return None
        await session.execute(update(PlayerBinding).where(PlayerBinding.qq_id == qq).values(is_default=False))
        row.is_default = True
        await session.commit()
        await session.refresh(row)
        return serialize(row)


async def delete(binding_id: int, qq: str | None = None) -> dict[str, Any] | None:
    """qq 不为空时只能删除属于该 QQ 的绑定。"""
    async with db.async_session_factory() as session:
        row = await session.get(PlayerBinding, binding_id)
        if row is None or (qq is not None and row.qq_id != qq):
            return None
        out = serialize(row)
        await session.delete(row)
        await session.commit()
        return out


async def unbind(qq: str, name: str = "") -> dict[str, Any] | None:
    """QQ 里解除自己的绑定：不写名字时解除默认的那个，并把剩下的一个设为默认。"""
    mine = await list_bindings(qq)
    target = next((b for b in mine if b["minecraft_name"].lower() == name.lower()), None) if name else await default_for(qq)
    if target is None:
        return None
    await delete(target["id"], qq)
    rest = await default_for(qq)
    if rest is not None and not rest["is_default"]:
        rest = await set_default(rest["id"], qq)
    return {**target, "next": rest["minecraft_name"] if rest else ""}

"""Web 后台账号管理：自助修改用户名/密码，超级管理员管理管理员账号。

安全规则：
- 密码 bcrypt 哈希存储，永不在接口/日志/审计中回传或记录明文
- 用户名 3~32 位（字母/数字/下划线/点/连字符），密码 8~128 位
- 角色只会是 super_admin / admin / readonly；至少保留一个启用中的超级管理员
- 不能停用/降级/删除当前登录的自己（改名/改密走自助接口，需要验证当前密码）
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import func, select

import app.database as db
from app.core.security import hash_password, verify_password
from app.database.models_auth import AdminUser, UserRole
from app.database.models_web import WebUser
from app.services import audit, web_sessions

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
ROLES: list[dict[str, str]] = [
    {"value": UserRole.SUPER_ADMIN.value, "label": "超级管理员（全部权限，含账号/密钥/恢复/重启）"},
    {"value": UserRole.ADMIN.value, "label": "管理员（日常管理、不能改 Key/恢复/账号）"},
    {"value": UserRole.READONLY.value, "label": "只读用户（仅查看与查询）"},
]
_VALID_ROLES = {r["value"] for r in ROLES}


def validate_username(raw: Any) -> str:
    name = str(raw or "").strip()
    if not name:
        raise ValueError("用户名不能为空")
    if not USERNAME_RE.fullmatch(name):
        raise ValueError("用户名需为 3~32 位，只能包含字母、数字、下划线、点、连字符")
    return name


def validate_password(raw: Any) -> str:
    pwd = str(raw or "")
    if len(pwd) < 8:
        raise ValueError("密码至少 8 位")
    if len(pwd.encode("utf-8")) > 72:  # bcrypt 的上限
        raise ValueError("密码最长 72 个字符（中文算 3 个）")
    if not pwd.strip():
        raise ValueError("密码不能全为空白字符")
    return pwd


def validate_role(raw: Any) -> str:
    role = str(raw or "").strip()
    if role not in _VALID_ROLES:
        raise ValueError(f"角色只能是：{', '.join(sorted(_VALID_ROLES))}")
    return role


def serialize(user: AdminUser, *, self_id: int | None = None) -> dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "role": user.role,
        "is_active": bool(user.is_active),
        "is_self": bool(self_id is not None and user.id == self_id),
        "created_at": user.created_at,
        "updated_at": user.updated_at,
    }


async def write_audit(username: str, role: str, action: str, target: str, detail: str = "") -> None:
    await audit.write(action, target, detail, username=username, role=role, actor="admin")


async def _name_taken(name: str, exclude_id: int | None = None) -> bool:
    """用户名不区分大小写，并且不能和网站普通用户重复。"""
    key = name.lower()
    async with db.async_session_factory() as session:
        stmt = select(AdminUser.id).where(func.lower(AdminUser.username) == key)
        if exclude_id is not None:
            stmt = stmt.where(AdminUser.id != exclude_id)
        admin = (await session.execute(stmt)).first()
        user = (await session.execute(select(WebUser.id).where(WebUser.username_key == key))).first()
    return admin is not None or user is not None


async def _count_other_active_supers(session: Any, exclude_id: int) -> int:
    cnt = (
        await session.execute(
            select(func.count(AdminUser.id)).where(
                AdminUser.role == UserRole.SUPER_ADMIN.value,
                AdminUser.is_active.is_(True),
                AdminUser.id != exclude_id,
            )
        )
    ).scalar()
    return int(cnt or 0)


async def list_accounts() -> list[dict[str, Any]]:
    async with db.async_session_factory() as session:
        rows = (
            await session.execute(select(AdminUser).order_by(AdminUser.id.asc()))
        ).scalars().all()
        return [serialize(r) for r in rows]


async def create_account(
    username: Any, password: Any, role: Any = "admin", is_active: bool = True
) -> dict[str, Any]:
    name = validate_username(username)
    pwd = validate_password(password)
    role_v = validate_role(role)
    if await _name_taken(name):
        raise ValueError(f"用户名「{name}」已存在")
    async with db.async_session_factory() as session:
        user = AdminUser(
            username=name,
            password_hash=hash_password(pwd),
            role=role_v,
            is_active=bool(is_active),
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return serialize(user)


async def update_account(
    account_id: int,
    *,
    username: Any = None,
    password: Any = None,
    role: Any = None,
    is_active: bool | None = None,
    self_id: int | None = None,
) -> dict[str, Any] | None:
    async with db.async_session_factory() as session:
        user = await session.get(AdminUser, account_id)
        if user is None:
            return None
        if self_id is not None and user.id == self_id:
            if role is not None and validate_role(role) != user.role:
                raise ValueError("不能修改当前登录账号的角色（请由其他超级管理员操作）")
            if is_active is not None and not bool(is_active):
                raise ValueError("不能停用当前登录的账号")
        if username is not None:
            name = validate_username(username)
            if name != user.username:
                if await _name_taken(name, account_id):
                    raise ValueError(f"用户名「{name}」已存在")
                user.username = name
        if role is not None:
            new_role = validate_role(role)
            if (
                user.role == UserRole.SUPER_ADMIN.value
                and user.is_active
                and new_role != UserRole.SUPER_ADMIN.value
            ):
                if await _count_other_active_supers(session, user.id) == 0:
                    raise ValueError("至少保留一个启用中的超级管理员")
            user.role = new_role
        if is_active is not None:
            new_active = bool(is_active)
            if (
                not new_active
                and user.role == UserRole.SUPER_ADMIN.value
                and user.is_active
                and await _count_other_active_supers(session, user.id) == 0
            ):
                raise ValueError("至少保留一个启用中的超级管理员")
            user.is_active = new_active
        if password is not None:
            user.password_hash = hash_password(validate_password(password))
        await session.commit()
        await session.refresh(user)
        out = serialize(user, self_id=self_id)
    if account_id != self_id and (password is not None or role is not None or is_active is not None):
        await web_sessions.revoke_all(web_sessions.ADMIN, account_id)  # 立即退出所有设备
    return out


async def delete_account(account_id: int, *, self_id: int | None = None) -> bool:
    async with db.async_session_factory() as session:
        user = await session.get(AdminUser, account_id)
        if user is None:
            return False
        if self_id is not None and user.id == self_id:
            raise ValueError("不能删除当前登录的账号")
        if user.role == UserRole.SUPER_ADMIN.value and user.is_active:
            if await _count_other_active_supers(session, user.id) == 0:
                raise ValueError("至少保留一个启用中的超级管理员")
        await session.delete(user)
        await session.commit()
    await web_sessions.revoke_all(web_sessions.ADMIN, account_id)
    return True


async def change_self(
    account_id: int,
    *,
    current_password: Any,
    username: Any = None,
    new_password: Any = None,
) -> dict[str, Any]:
    current = str(current_password or "")
    if not current:
        raise ValueError("请输入当前密码")
    name_in = str(username).strip() if username is not None else ""
    new_pw = str(new_password) if new_password is not None else ""
    if not name_in and not new_pw:
        raise ValueError("请填写新用户名或新密码（至少一项）")
    async with db.async_session_factory() as session:
        user = await session.get(AdminUser, account_id)
        if user is None or not user.is_active:
            raise ValueError("当前账号不可用")
        if not verify_password(current, user.password_hash):
            raise ValueError("当前密码不正确")
        changed: list[str] = []
        if name_in and name_in != user.username:
            new_name = validate_username(name_in)
            if await _name_taken(new_name, account_id):
                raise ValueError(f"用户名「{new_name}」已存在")
            user.username = new_name
            changed.append("username")
        if new_pw:
            user.password_hash = hash_password(validate_password(new_pw))
            changed.append("password")
        if not changed:
            raise ValueError("新用户名/新密码与当前相同，未进行修改")
        await session.commit()
        await session.refresh(user)
        return {
            "id": user.id,
            "username": user.username,
            "role": user.role,
            "changed": changed,
        }

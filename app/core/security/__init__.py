"""安全与权限：密码哈希、角色校验（登录会话见 app/services/web_sessions.py）。"""

from __future__ import annotations

import bcrypt

from app.database.models_auth import UserRole

# 角色权限等级（数值越大权限越高）
ROLE_LEVEL: dict[str, int] = {
    UserRole.READONLY.value: 0,
    UserRole.ADMIN.value: 1,
    UserRole.SUPER_ADMIN.value: 2,
}


def hash_password(password: str) -> str:
    """密码哈希（bcrypt）。"""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """校验密码。"""
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def check_permission(required_role: str, actual_role: str) -> bool:
    """判断 actual_role 是否满足 required_role。"""
    return ROLE_LEVEL.get(actual_role, -1) >= ROLE_LEVEL.get(required_role, 99)

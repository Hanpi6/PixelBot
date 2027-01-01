"""用户与权限模型。

权限分级：超级管理员 / 普通管理员 / 只读用户。
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from sqlalchemy import false, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.database.models import IDMixin, TimestampMixin


class UserRole(str, Enum):
    """用户角色。"""

    SUPER_ADMIN = "super_admin"
    ADMIN = "admin"
    READONLY = "readonly"


class AdminUser(Base, IDMixin, TimestampMixin):
    """Web 后台管理员账号。"""

    __tablename__ = "admin_users"

    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(String(32), default=UserRole.ADMIN.value, nullable=False)
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<AdminUser {self.username} role={self.role}>"


class QQUser(Base, IDMixin, TimestampMixin):
    """QQ 用户（用于权限与绑定）。"""

    __tablename__ = "qq_users"

    qq_id: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    is_admin: Mapped[bool] = mapped_column(default=False, nullable=False)
    is_super_admin: Mapped[bool] = mapped_column(default=False, nullable=False)
    is_banned: Mapped[bool] = mapped_column(default=False, nullable=False)
    is_whitelisted: Mapped[bool] = mapped_column(default=False, nullable=False)
    nickname: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<QQUser {self.qq_id}>"


class GroupConfig(Base, IDMixin, TimestampMixin):
    """群配置：白名单/黑名单/功能开关。"""

    __tablename__ = "group_configs"

    group_id: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    is_whitelisted: Mapped[bool] = mapped_column(default=False, nullable=False)
    is_blacklisted: Mapped[bool] = mapped_column(default=False, nullable=False)
    is_muted: Mapped[bool] = mapped_column(default=False, server_default=false(), nullable=False)  # /mute all：什么都不发
    push_muted: Mapped[bool] = mapped_column(default=False, server_default=false(), nullable=False)  # /mute：不主动推送
    join_review: Mapped[bool] = mapped_column(default=False, server_default=false(), nullable=False)  # 有人申请入群时交给超级管理员处理
    welcome: Mapped[str] = mapped_column(String(500), default="", server_default="", nullable=False)  # 新成员欢迎词，空的就不发
    features_enabled: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    # 逗号分隔的功能开关列表
    group_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class SystemSetting(Base):
    """运行时配置覆盖（Web 后台修改；敏感项脱敏返回）。"""

    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="", nullable=False)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AuditLog(Base, IDMixin):
    """操作记录：管理员、网站用户、QQ 指令与系统自动处理。"""

    __tablename__ = "audit_logs"

    username: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    action: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    target: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # admin 管理员 / user 网站用户 / guest 访客 / qq QQ 指令 / system 自动处理
    actor: Mapped[str] = mapped_column(String(8), default="admin", server_default="admin", nullable=False)
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ip: Mapped[str] = mapped_column(String(45), default="", server_default="", nullable=False, index=True)
    device: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)

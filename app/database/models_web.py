"""对外网站模型：普通用户账号、登录会话、QQ 绑定验证码、IP 黑名单、访问记录。

普通用户与管理员（admin_users）刻意分表：普通账号没有角色字段，
任何接口漏洞都无法把它“改成”管理员。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.database.models import IDMixin


class WebUser(Base, IDMixin):
    """网站普通用户。"""

    __tablename__ = "web_users"
    # 编号永不复用：操作记录按编号关联，删除后新账号不能“继承”旧记录
    __table_args__ = {"sqlite_autoincrement": True}

    username: Mapped[str] = mapped_column(String(32), nullable=False)
    username_key: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)  # 小写，防止大小写仿冒
    password_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    suspend_reason: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    qq_id: Mapped[str | None] = mapped_column(String(32), unique=True, index=True, nullable=True)
    qq_linked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    register_ip: Mapped[str] = mapped_column(String(45), default="", nullable=False, index=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_login_ip: Mapped[str] = mapped_column(String(45), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)


class WebSession(Base, IDMixin):
    """登录会话（管理员与普通用户共用，kind 区分）。只保存令牌的 SHA-256。"""

    __tablename__ = "web_sessions"
    __table_args__ = {"sqlite_autoincrement": True}

    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)  # admin / user
    account_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    ip: Mapped[str] = mapped_column(String(45), default="", nullable=False)
    user_agent: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)


class QQLinkCode(Base, IDMixin):
    """网站生成、由用户用自己的 QQ 发给机器人的一次性验证码。"""

    __tablename__ = "qq_link_codes"

    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    user_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    ip: Mapped[str] = mapped_column(String(45), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class IpBlock(Base, IDMixin):
    """IP 黑名单（单个地址或 CIDR 网段）。"""

    __tablename__ = "ip_blocks"

    network: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    reason: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    source: Mapped[str] = mapped_column(String(8), default="manual", nullable=False)  # manual / auto
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # 空 = 永久


class AccessLog(Base, IDMixin):
    """访问记录：谁（或访客）在什么时间、用什么设备访问了什么。"""

    __tablename__ = "access_logs"

    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(8), default="guest", nullable=False)  # guest / user / admin
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    username: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    session_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ip: Mapped[str] = mapped_column(String(45), default="", nullable=False, index=True)
    device: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    user_agent: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    method: Mapped[str] = mapped_column(String(8), default="", nullable=False)
    path: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    status: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

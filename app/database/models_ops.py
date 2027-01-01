"""Phase 9 运维模型：自定义指令、任务控制请求、Bot 运行态快照、任务配置覆盖。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.database.models import IDMixin, TimestampMixin


class CustomCommand(Base, IDMixin, TimestampMixin):
    """后台自定义指令 / 缩写。

    - kind="alias"：trigger 作为缩写，target（如 "/sb {args}"）重写后交由内置指令处理
    - kind="reply"：trigger 命中后直接回复 target 文本（支持 {args}/{qq}/{group}/{time}）
    """

    __tablename__ = "custom_commands"

    trigger: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), default="reply", nullable=False)  # alias / reply
    target: Mapped[str] = mapped_column(Text, default="", nullable=False)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    feature: Mapped[str] = mapped_column(String(32), default="", nullable=False)  # 空=不额外限制
    require_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    use_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class BotRequest(Base, IDMixin):
    """好友申请、群邀请和入群申请，规则见 app/services/bot_requests.py。

    kind: friend 加机器人为好友 / invite 邀请机器人进群 / join 申请加入机器人所在的群
    status: pending 等待处理 / expected 超级管理员预先同意，对方还没有申请 / approved / rejected / ignored 黑名单
    """

    __tablename__ = "bot_requests"

    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    qq: Mapped[str] = mapped_column(String(32), default="", server_default="", nullable=False)
    nickname: Mapped[str] = mapped_column(String(128), default="", server_default="", nullable=False)
    group_id: Mapped[str] = mapped_column(String(32), default="", server_default="", nullable=False)
    group_name: Mapped[str] = mapped_column(String(128), default="", server_default="", nullable=False)
    comment: Mapped[str] = mapped_column(String(500), default="", server_default="", nullable=False)
    flag: Mapped[str] = mapped_column(String(255), default="", server_default="", nullable=False)  # NeroNet 用来认出这条申请
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending", index=True, nullable=False)
    error: Mapped[str] = mapped_column(String(500), default="", server_default="", nullable=False)
    handled_by: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)  # auto、QQ:号码、后台账号
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    handled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TaskRequest(Base, IDMixin):
    """Web → Bot 任务控制指令队列（IPC via SQLite）。

    kind: run / pause / resume / remove / interval / restart_bot / request（处理好友和加群申请）
    status: pending / processing / done / error
    """

    __tablename__ = "task_requests"

    kind: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    job_id: Mapped[str] = mapped_column(String(64), default="", index=True, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True, nullable=False)
    requested_by: Mapped[str] = mapped_column(String(64), default="web", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    result: Mapped[str] = mapped_column(Text, default="", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)


class CommandConfig(Base):
    """指令配置覆盖（名称 / 同义别名 / 子指令 / 描述 / 示例 / 开关）。"""

    __tablename__ = "command_configs"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    updated_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class OutputTemplate(Base):
    """通用输出模板覆盖（按输出 key 存储 Jinja 模板；未覆盖使用代码内默认模板）。"""

    __tablename__ = "output_templates"

    key: Mapped[str] = mapped_column(String(96), primary_key=True)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    updated_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class MayorNotifySubscription(Base):
    """市长选举结果主动推送订阅（群聊 / 私聊目标）。"""

    __tablename__ = "mayor_notify_subscriptions"
    __table_args__ = (UniqueConstraint("target_type", "target_id", name="uq_mayor_notify_target"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    target_type: Mapped[str] = mapped_column(String(16), default="group", nullable=False)  # group / private
    target_id: Mapped[str] = mapped_column(String(64), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="command", nullable=False)  # command / admin
    note: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class BotRuntime(Base):
    """Bot 进程运行态快照（心跳、任务列表、流量等），供 Web 后台读取。"""

    __tablename__ = "bot_runtime"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class JobOverride(Base, IDMixin, TimestampMixin):
    """后台对调度任务的持久化覆盖（间隔 / 暂停 / 移除），重启 Bot 后仍生效。"""

    __tablename__ = "job_overrides"

    job_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    interval_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_paused: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_removed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)

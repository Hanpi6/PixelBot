"""数据库引擎与会话管理。

- SQLAlchemy 2.0 异步
- SQLite WAL 模式 + 外键约束
- 异步 session 工厂
"""

from __future__ import annotations


from sqlalchemy import event, inspect
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config.settings import settings


class Base(DeclarativeBase):
    """所有 ORM 模型的基类。"""


engine = create_async_engine(
    settings.database_url,
    echo=False,
    future=True,
)

async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


@event.listens_for(engine.sync_engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):  # noqa: ANN001
    """SQLite 连接建立时启用 WAL + 外键。"""
    if settings.database_url.startswith("sqlite"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()


async def init_db() -> None:
    """给全新的数据库创建表。

    已经由 Alembic 管理的数据库不处理：迁移还没有运行就先建好新表，之后的迁移会因为「表已存在」而失败。
    """
    import app.database.models_registry  # noqa: F401  # 确保模型已注册

    async with engine.begin() as conn:
        if await conn.run_sync(lambda c: inspect(c).has_table("alembic_version")):
            return
        await conn.run_sync(Base.metadata.create_all)

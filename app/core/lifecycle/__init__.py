"""应用生命周期管理：统一启动/关闭各组件。"""

from __future__ import annotations

import structlog

from app.core.config.settings import settings
from app.core.http_client import http_manager
from app.core.logging.setup import setup_logging

logger = structlog.get_logger("lifecycle")


async def startup() -> None:
    """应用启动：初始化日志、HTTP 客户端、数据库等。"""
    setup_logging("web")
    logger.info("app_starting", app=settings.app_name, env=settings.app_env)
    await http_manager.start()
    # 数据库在 app.database 中初始化（避免循环导入，由调用方显式调用）
    logger.info("app_started")


async def shutdown() -> None:
    """应用关闭：释放资源。"""
    await http_manager.close()
    logger.info("app_stopped")

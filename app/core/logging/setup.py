"""结构化日志系统。

基于 structlog，输出 JSON（生产）或彩色可读格式（开发），
统一带时间戳、级别、模块名等上下文。
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

import structlog

from app.core.config.settings import settings
from app.core.timeutil import now_local

BASE_DIR = Path(__file__).resolve().parents[3]
LOG_DIR = BASE_DIR / "logs"
_console_handler: logging.Handler | None = None
_file_handler: logging.Handler | None = None


def _ensure_log_dir() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)


def setup_logging(name: str = "app") -> None:
    """初始化全局日志配置。name 是日志文件名；两个进程要写不同的文件，换文件时才不会互相影响。"""
    global _console_handler, _file_handler
    _ensure_log_dir()

    level = getattr(logging, settings.log_level.upper(), logging.INFO)

    # 基础 logging 配置，供第三方库使用
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=level,
    )

    # 控制台处理器（彩色可读）
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)

    # 文件处理器（JSON 持久化）
    file_handler = RotatingFileHandler(LOG_DIR / f"{name}.log", maxBytes=10 * 1024 * 1024, backupCount=3, encoding="utf-8")
    file_handler.setLevel(level)

    shared_processors: list = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        lambda _logger, _method, event: {**event, "timestamp": now_local().isoformat()},  # 和后台设置的时区一致
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    structlog.configure(
        processors=shared_processors
        + [
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter_console = structlog.stdlib.ProcessorFormatter(
        processor=structlog.dev.ConsoleRenderer(colors=sys.stdout.isatty()),
    )
    formatter_file = structlog.stdlib.ProcessorFormatter(
        processor=structlog.processors.JSONRenderer(ensure_ascii=False),
    )
    console_handler.setFormatter(formatter_console)
    file_handler.setFormatter(formatter_file)

    root = logging.getLogger()
    root.handlers = [console_handler, file_handler]
    root.setLevel(level)
    _console_handler = console_handler
    _file_handler = file_handler

    # 降低第三方库噪音
    for noisy in ("uvicorn.access", "httpx", "apscheduler"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def set_log_level(level_name: str) -> str:
    """运行时调整日志级别（Web 后台设置修改后调用；无需重启）。"""
    normalized = str(level_name or "INFO").upper()
    if normalized not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
        normalized = "INFO"
    level = getattr(logging, normalized, logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)
    for handler in (_console_handler, _file_handler):
        if handler is not None:
            handler.setLevel(level)
    for noisy in ("uvicorn.access", "httpx", "apscheduler"):
        logging.getLogger(noisy).setLevel(max(level, logging.WARNING))
    settings.log_level = normalized
    return normalized


def get_logger(name: str = "qqbot") -> structlog.stdlib.BoundLogger:
    """获取结构化日志器。"""
    return structlog.get_logger(name)

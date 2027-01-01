"""开发工具共用的环境：临时数据库、假账号，不读写 data/qqbot.db，也不使用 .env 里的密钥。

必须在 import app 之前导入，环境变量的优先级高于 .env。
"""

from __future__ import annotations

import logging
import os
import sys
import tempfile
from pathlib import Path

import structlog

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "logs" / "dev"  # 截图和卡片放这里，logs/ 不进 Git
PASSWORD = "local-ui-test"  # 只用于临时数据库里的假账号


def setup(name: str) -> Path:
    """每次都用全新的临时目录，返回它的路径。"""
    folder = Path(tempfile.mkdtemp(prefix=f"qqbot-{name}-"))
    os.environ.update(
        DATABASE_URL=f"sqlite+aiosqlite:///{(folder / 'dev.db').as_posix()}",
        WEB_ADMIN_USER="owner",
        WEB_ADMIN_PASSWORD=PASSWORD,
        SUPERUSERS='["10001"]',
        HYPIXEL_API_KEY="",
        GITHUB_TOKEN="",
        APP_ENV="development",
        APP_HOST="127.0.0.1",
        LOG_LEVEL="ERROR",
        PYTHONPATH=str(ROOT),
        PYTHONUTF8="1",
    )
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    OUT.mkdir(parents=True, exist_ok=True)
    logging.disable(logging.CRITICAL)
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.CRITICAL))
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    return folder

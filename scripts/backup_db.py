#!/usr/bin/env python3
"""SQLite 在线备份脚本（可作为 cron 任务使用）。

用法：
    python scripts/backup_db.py [数据库路径] [备份目录]
默认：./data/qqbot.db 与 ./backups/
特性：使用 SQLite 在线备份 API（包含 WAL 中未 checkpoint 数据），备份后自动做完整性校验；
校验失败会删除损坏文件并以非零退出码结束。不打印任何敏感数据。
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def resolve_path(raw: str) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else ROOT / p


def main() -> int:
    db_path = resolve_path(sys.argv[1] if len(sys.argv) > 1 else "data/qqbot.db")
    backup_dir = resolve_path(sys.argv[2] if len(sys.argv) > 2 else "backups")
    if not db_path.exists():
        print(f"数据库不存在：{db_path}", file=sys.stderr)
        return 2
    backup_dir.mkdir(parents=True, exist_ok=True)
    dest = backup_dir / f"qqbot-{datetime.now().strftime('%Y%m%d-%H%M%S')}-cli.db"

    src = sqlite3.connect(str(db_path), timeout=20.0)
    dst = sqlite3.connect(str(dest), timeout=20.0)
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()

    chk = sqlite3.connect(f"file:{dest}?mode=ro", uri=True, timeout=15.0)
    try:
        result = [r[0] for r in chk.execute("PRAGMA integrity_check").fetchall()]
    finally:
        chk.close()
    if result != ["ok"]:
        dest.unlink(missing_ok=True)
        print(f"备份完整性校验失败：{result[:5]}", file=sys.stderr)
        return 1
    print(f"备份完成：{dest}（{dest.stat().st_size} 字节，integrity_check=ok）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

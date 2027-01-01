#!/usr/bin/env python3
"""SQLite 备份恢复脚本（请先停止 qqbot-bot / qqbot-web 再执行）。

用法：
    python scripts/restore_db.py <备份文件> [数据库路径] [--yes]
默认数据库：./data/qqbot.db

安全措施：
- 校验备份文件完整性，异常则拒绝恢复
- 恢复前自动为当前库创建 pre-restore 安全备份
- 必须交互输入 RESTORE 确认（或显式传 --yes，仅建议在脚本化维护时使用）
恢复后请重启服务：systemctl restart qqbot-bot qqbot-web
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


def integrity(path: Path) -> list[str]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=15.0)
    try:
        return [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
    finally:
        conn.close()


def backup_to(src: Path, dest: Path) -> None:
    s = sqlite3.connect(str(src), timeout=20.0)
    d = sqlite3.connect(str(dest), timeout=20.0)
    try:
        s.backup(d)
        d.commit()
    finally:
        d.close()
        s.close()


def main() -> int:
    args = [a for a in sys.argv[1:] if a != "--yes"]
    assume_yes = "--yes" in sys.argv[1:]
    if not args:
        print(__doc__, file=sys.stderr)
        return 2
    backup = resolve_path(args[0])
    db_path = resolve_path(args[1] if len(args) > 1 else "data/qqbot.db")
    if not backup.exists():
        print(f"备份文件不存在：{backup}", file=sys.stderr)
        return 2
    ok = integrity(backup)
    if ok != ["ok"]:
        print(f"备份完整性校验失败，拒绝恢复：{ok[:5]}", file=sys.stderr)
        return 1
    if not db_path.exists():
        print(f"当前数据库不存在：{db_path}（仍可恢复为新库）")
    if not assume_yes:
        word = input("此操作将覆盖当前数据库，输入 RESTORE 确认：").strip()
        if word != "RESTORE":
            print("已取消")
            return 1

    safety = None
    if db_path.exists():
        safety = db_path.parent / f"pre-restore-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
        backup_to(db_path, safety)
        if integrity(safety) != ["ok"]:
            print("生成安全备份失败，已中止", file=sys.stderr)
            return 1

    backup_to(backup, db_path)
    if integrity(db_path) != ["ok"]:
        print("恢复后完整性检查失败！请使用安全备份回滚。", file=sys.stderr)
        return 1
    print(f"恢复完成：{backup} → {db_path}")
    if safety:
        print(f"恢复前安全备份：{safety}")
    print("请重启服务：systemctl restart qqbot-bot qqbot-web")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

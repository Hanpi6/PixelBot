"""数据库管理服务（Phase 9）：浏览、统计、导出、备份、恢复、完整性检查、清理。

安全约束：
- 表名/列名只能来自 SQLAlchemy 模型元数据白名单，绝不拼接用户输入原始标识符
- 浏览/导出自动脱敏：密码哈希、密钥/Token/API Key、system_settings 中 secret 类型值
- 恢复/清理必须二次确认（确认词 RESTORE / CLEAN）；恢复前自动生成安全备份并校验备份完整性
- 备份使用 SQLite 在线备份 API（包含 WAL 中未 checkpoint 的数据）
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import delete

import app.database as db
from app.core import persistent_cache as pc
from app.core.config.settings import settings
from app.core.timeutil import now_local, utcnow
from app.database.models_auth import AuditLog
from app.database.models_web import AccessLog
from app.database.models_business import (
    CoopNetworthHistory,
    NetworthHistory,
    NotificationLog,
    PlayerSnapshot,
    TaskRunLog,
)

logger = structlog.get_logger("db_admin")

BASE_DIR = Path(__file__).resolve().parents[2]
_MASK = "••••••"
_SENSITIVE_HINTS = ("password", "secret", "token", "api_key", "apikey", "private_key")


def db_path() -> Path:
    """当前 SQLite 数据库文件路径（由 DATABASE_URL 推导）。"""
    url = str(settings.database_url or "")
    if ":///" in url:
        raw = url.split(":///", 1)[1]
    else:
        raw = url
    raw = raw.split("?", 1)[0]
    if raw.startswith("//"):
        p = Path(raw[2:])
    elif raw.startswith("/") or (len(raw) > 2 and raw[1] == ":"):
        p = Path(raw)
    else:
        p = BASE_DIR / raw
    return p


def backup_dir() -> Path:
    d = BASE_DIR / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _models_loaded() -> None:
    import app.database.models_registry  # noqa: F401


def _table_obj(table: str):
    _models_loaded()
    t = db.Base.metadata.tables.get(str(table))
    if t is None:
        raise ValueError(f"未知数据表：{table}")
    return t


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _ro_connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=15.0)


def _mask_value(table: str, column: str, value: Any, row_ctx: dict[str, Any] | None = None) -> Any:
    low = str(column).lower()
    if value is None:
        return None
    if any(h in low for h in _SENSITIVE_HINTS):
        return _MASK if str(value) else ""
    if table == "system_settings" and low == "value":
        key = str((row_ctx or {}).get("key") or "")
        try:
            from app.services import app_settings

            if app_settings.SETTING_DEFS.get(key, {}).get("type") == "secret":
                return _MASK if str(value) else ""
        except Exception:  # noqa: BLE001
            pass
    return value


def _rows_masked(table: str, columns: list[str], rows: list[tuple[Any, ...]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        raw = dict(zip(columns, row))
        masked: dict[str, Any] = {}
        for col in columns:
            masked[col] = _mask_value(table, col, raw.get(col), raw)
        out.append(masked)
    return out


# ============ 状态 / 表 / 数据浏览 ============


def _file_sizes() -> dict[str, Any]:
    p = db_path()
    wal = Path(str(p) + "-wal")
    shm = Path(str(p) + "-shm")
    sizes = {
        "path": str(p),
        "exists": p.exists(),
        "bytes": p.stat().st_size if p.exists() else 0,
        "wal_bytes": wal.stat().st_size if wal.exists() else 0,
        "shm_bytes": shm.stat().st_size if shm.exists() else 0,
    }
    sizes["total_bytes"] = sizes["bytes"] + sizes["wal_bytes"] + sizes["shm_bytes"]
    sizes["mb"] = round(sizes["total_bytes"] / 1024 / 1024, 2)
    return sizes


async def status() -> dict[str, Any]:
    sizes = _file_sizes()
    cache = await pc.cache_stats()
    backs = await list_backups()
    return {
        "database": sizes,
        "backup_dir": str(backup_dir()),
        "backups": {"count": len(backs), "bytes": sum(b["bytes"] for b in backs)},
        "cache": cache,
        "tables": len(_table_names()),
        "sqlite": sqlite3.sqlite_version,
    }


def _table_names() -> list[str]:
    _models_loaded()
    real = set()
    try:
        if db_path().exists():
            conn = _ro_connect(db_path())
            try:
                real = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            finally:
                conn.close()
    except Exception:  # noqa: BLE001
        real = set()
    return [t for t in db.Base.metadata.tables.keys() if (not real or t in real)]


async def list_tables() -> list[dict[str, Any]]:
    def _sync() -> list[dict[str, Any]]:
        names = _table_names()
        out: list[dict[str, Any]] = []
        conn = _ro_connect(db_path())
        try:
            for name in names:
                t = db.Base.metadata.tables.get(name)
                try:
                    count = int(conn.execute(f"SELECT COUNT(*) FROM {_quote_ident(name)}").fetchone()[0])
                except Exception:  # noqa: BLE001
                    count = -1
                out.append(
                    {
                        "name": name,
                        "rows": count,
                        "columns": [c.name for c in t.columns] if t is not None else [],
                    }
                )
        finally:
            conn.close()
        out.sort(key=lambda x: x["name"])
        return out

    return await asyncio.to_thread(_sync)


async def table_rows(
    table: str, *, limit: int = 50, offset: int = 0, order_by: str | None = None, order_dir: str = "desc"
) -> dict[str, Any]:
    t = _table_obj(table)
    cols = [c.name for c in t.columns]
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    if order_by and order_by not in cols:
        raise ValueError(f"未知排序列：{order_by}")
    if not order_by:
        pk = [c.name for c in t.primary_key.columns]
        order_by = pk[0] if pk else cols[0]
    direction = "ASC" if str(order_dir).lower() == "asc" else "DESC"

    def _sync() -> dict[str, Any]:
        conn = _ro_connect(db_path())
        try:
            total = int(conn.execute(f"SELECT COUNT(*) FROM {_quote_ident(table)}").fetchone()[0])
            cur = conn.execute(
                f"SELECT {', '.join(_quote_ident(c) for c in cols)} FROM {_quote_ident(table)} "
                f"ORDER BY {_quote_ident(order_by)} {direction} LIMIT ? OFFSET ?",
                (limit, offset),
            )
            rows = cur.fetchall()
        finally:
            conn.close()
        return {
            "table": table,
            "columns": cols,
            "rows": _rows_masked(table, cols, rows),
            "total": total,
            "limit": limit,
            "offset": offset,
            "order_by": order_by,
            "order_dir": direction.lower(),
        }

    return await asyncio.to_thread(_sync)


async def export_table(table: str, fmt: str = "json", limit: int = 2000) -> tuple[bytes, str, str]:
    t = _table_obj(table)
    cols = [c.name for c in t.columns]
    limit = max(1, min(int(limit), 5000))
    newest = ", ".join(f"{_quote_ident(c.name)} DESC" for c in t.primary_key.columns) or "rowid DESC"
    fmt = str(fmt or "json").lower()
    if fmt not in ("json", "csv"):
        raise ValueError("导出格式只支持 json / csv")

    def _sync() -> list[dict[str, Any]]:
        conn = _ro_connect(db_path())
        try:
            cur = conn.execute(
                f"SELECT {', '.join(_quote_ident(c) for c in cols)} FROM {_quote_ident(table)} ORDER BY {newest} LIMIT ?",
                (limit,),
            )
            rows = cur.fetchall()
        finally:
            conn.close()
        return _rows_masked(table, cols, rows)

    rows = await asyncio.to_thread(_sync)
    stamp = now_local().strftime("%Y%m%d-%H%M%S")
    if fmt == "json":
        payload = json.dumps(
            {"table": table, "exported_at": utcnow().isoformat(), "count": len(rows), "rows": rows},
            ensure_ascii=False,
            indent=1,
            default=str,
        ).encode("utf-8")
        return payload, f"{table}-{stamp}.json", "application/json; charset=utf-8"
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cols)
    writer.writeheader()
    for r in rows:
        writer.writerow(r)
    return buf.getvalue().encode("utf-8-sig"), f"{table}-{stamp}.csv", "text/csv; charset=utf-8"


# ============ 备份 / 恢复 / 完整性 ============


def _backup_sync(src: Path, dest: Path) -> None:
    src_conn = sqlite3.connect(str(src), timeout=20.0)
    dst_conn = sqlite3.connect(str(dest), timeout=20.0)
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()


async def create_backup(label: str = "manual") -> dict[str, Any]:
    src = db_path()
    if not src.exists():
        raise ValueError("数据库文件不存在")
    safe_label = "".join(c for c in str(label or "manual") if c.isalnum() or c in ("-", "_"))[:24] or "manual"
    stamp = now_local().strftime("%Y%m%d-%H%M%S")
    dest = backup_dir() / f"qqbot-{stamp}-{safe_label}.db"
    await asyncio.to_thread(_backup_sync, src, dest)
    check = await integrity_check(dest)
    if not check.get("ok"):
        try:
            dest.unlink()
        except OSError:
            pass
        raise ValueError(f"备份完整性校验失败：{check.get('messages')}")
    logger.info("db_backup_created", file=dest.name, bytes=dest.stat().st_size)
    return {
        "ok": True,
        "file": dest.name,
        "bytes": dest.stat().st_size,
        "mb": round(dest.stat().st_size / 1024 / 1024, 2),
        "integrity": "ok",
    }


async def list_backups() -> list[dict[str, Any]]:
    d = backup_dir()

    def _sync() -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for p in sorted(d.glob("*.db"), key=lambda x: x.stat().st_mtime, reverse=True)[:100]:
            st = p.stat()
            items.append(
                {
                    "file": p.name,
                    "bytes": st.st_size,
                    "mb": round(st.st_size / 1024 / 1024, 2),
                    "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds"),
                }
            )
        return items

    return await asyncio.to_thread(_sync)


async def integrity_check(path: Path | str | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else db_path()
    if not target.exists():
        raise ValueError("数据库文件不存在")

    def _sync() -> dict[str, Any]:
        conn = _ro_connect(target)
        try:
            main = [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
            quick = [r[0] for r in conn.execute("PRAGMA quick_check").fetchall()]
            fk = conn.execute("PRAGMA foreign_key_check").fetchall()
            page_count = conn.execute("PRAGMA page_count").fetchone()[0]
            page_size = conn.execute("PRAGMA page_size").fetchone()[0]
            journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
            user_version = conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()
        return {
            "ok": main == ["ok"] and quick == ["ok"],
            "messages": main[:10],
            "quick_check": quick[:5],
            "foreign_key_violations": len(fk),
            "foreign_key_samples": [list(x) for x in fk[:10]],
            "page_count": int(page_count),
            "page_size": int(page_size),
            "size_mb": round(int(page_count) * int(page_size) / 1024 / 1024, 2),
            "journal_mode": journal,
            "user_version": int(user_version),
            "checked_at": utcnow().isoformat(),
        }

    return await asyncio.to_thread(_sync)


def _restore_sync(src: Path, dest: Path) -> None:
    src_conn = sqlite3.connect(str(src), timeout=20.0)
    dst_conn = sqlite3.connect(str(dest), timeout=30.0)
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
        try:
            dst_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:  # noqa: BLE001
            pass
    finally:
        dst_conn.close()
        src_conn.close()


async def restore_backup(filename: str, confirm: str, *, username: str = "web") -> dict[str, Any]:
    if str(confirm or "").strip().upper() != "RESTORE":
        raise ValueError("二次确认失败：请在确认框中输入 RESTORE")
    name = Path(str(filename or "")).name
    if not name or name != str(filename) or not name.endswith(".db"):
        raise ValueError("备份文件名非法")
    src = backup_dir() / name
    if not src.exists():
        raise ValueError("备份文件不存在")
    check = await integrity_check(src)
    if not check.get("ok"):
        raise ValueError(f"备份文件完整性校验失败，拒绝恢复：{check.get('messages')}")
    safety = await create_backup("pre-restore")
    await asyncio.to_thread(_restore_sync, src, db_path())
    try:
        await db.engine.dispose()
    except Exception:  # noqa: BLE001
        pass
    live = await integrity_check(db_path())
    logger.info("db_restored", file=name, by=username, safety=safety["file"], integrity=live.get("ok"))
    return {
        "ok": True,
        "restored_from": name,
        "safety_backup": safety["file"],
        "integrity": live,
        "note": "已通过 SQLite 在线备份 API 恢复；Bot 进程会在下次连接读取新数据，建议重启 qqbot-bot 与 qqbot-web 以确保缓存一致",
    }


async def migrate_after_restore() -> bool:
    """恢复的备份可能来自旧版本：补上之后新增的表和字段，否则恢复后后台会打不开。"""
    root, path = Path(__file__).resolve().parents[2], db_path()

    def _sync() -> bool:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        cfg = Config(str(root / "alembic.ini"))
        cfg.set_main_option("script_location", str(root / "migrations"))
        conn = _ro_connect(path)
        try:
            row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        except sqlite3.OperationalError:
            return False  # 不是由迁移创建的库（测试环境）
        finally:
            conn.close()
        if row and row[0] == ScriptDirectory.from_config(cfg).get_current_head():
            return False
        env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{path.resolve().as_posix()}"}
        res = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=root, env=env, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout).strip().splitlines()[-1][:300])
        return True

    return await asyncio.to_thread(_sync)


# ============ 数据清理 ============


CLEANUP_TARGETS = {
    "cache": "过期持久缓存（kv_cache）",
    "tasks": "任务执行记录（task_run_logs）",
    "audit": "操作记录（audit_logs）",
    "access": "访问记录（access_logs）",
    "notifications": "已发送/失败通知记录（notification_logs，保留 pending）",
    "snapshots": "玩家快照（player_snapshots）",
    "networth_history": "Networth / Coop 历史",
}


async def cleanup_data(
    targets: list[str], *, days: int = 30, confirm: str = "", username: str = "web"
) -> dict[str, Any]:
    if str(confirm or "").strip().upper() != "CLEAN":
        raise ValueError("二次确认失败：请在确认框中输入 CLEAN")
    valid = [t for t in targets if t in CLEANUP_TARGETS]
    if not valid:
        raise ValueError(f"请选择清理目标：{', '.join(CLEANUP_TARGETS)}")
    days = max(1, min(int(days or 30), 3650))
    cutoff = utcnow() - timedelta(days=days)
    result: dict[str, Any] = {"ok": True, "days": days, "cutoff": cutoff.isoformat(), "deleted": {}}
    if "cache" in valid:
        result["deleted"]["cache_expired"] = await pc.cleanup_expired()
    async with db.async_session_factory() as session:
        if "tasks" in valid:
            r = await session.execute(delete(TaskRunLog).where(TaskRunLog.started_at < cutoff))
            result["deleted"]["tasks"] = int(r.rowcount or 0)
        if "audit" in valid:
            r = await session.execute(delete(AuditLog).where(AuditLog.created_at < cutoff))
            result["deleted"]["audit"] = int(r.rowcount or 0)
        if "access" in valid:
            r = await session.execute(delete(AccessLog).where(AccessLog.created_at < cutoff))
            result["deleted"]["access"] = int(r.rowcount or 0)
        if "notifications" in valid:
            r = await session.execute(
                delete(NotificationLog).where(
                    NotificationLog.status.in_(("sent", "failed")),
                    NotificationLog.created_at < cutoff,
                )
            )
            result["deleted"]["notifications"] = int(r.rowcount or 0)
        if "snapshots" in valid:
            r = await session.execute(delete(PlayerSnapshot).where(PlayerSnapshot.created_at < cutoff))
            result["deleted"]["snapshots"] = int(r.rowcount or 0)
        if "networth_history" in valid:
            r1 = await session.execute(delete(NetworthHistory).where(NetworthHistory.created_at < cutoff))
            r2 = await session.execute(delete(CoopNetworthHistory).where(CoopNetworthHistory.created_at < cutoff))
            result["deleted"]["networth_history"] = int((r1.rowcount or 0) + (r2.rowcount or 0))
        await session.commit()
    logger.info("db_cleanup_done", targets=valid, days=days, by=username, deleted=result["deleted"])
    return result

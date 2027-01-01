"""phase 36：2026-12-29 服务器内存用尽、部署中断之后的修正。"""

from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.services import networth as nw

ROOT = Path(__file__).resolve().parents[1]
BEFORE, AFTER = "e5f6a7b8c9d0", "f6a7b8c9d0e1"


def test_booster_count_from_save_is_bounded(monkeypatch):
    """存档里的加成等级不能直接当循环次数，否则一个很大的数字就会占满内存。"""
    pricer = nw.PriceProvider(market_prices={"X_AXE": 1e6, "SWEEP_BOOSTER_COMMON": 1000, "SWEEP_BOOSTER_UNCOMMON": 5000})
    asked: list[str] = []
    real = pricer.k
    monkeypatch.setattr(pricer, "k", lambda key: asked.append(key) or real(key))

    def total(tier: int) -> float:
        asked.clear()
        return pricer.price_item({"item_id": "X_AXE", "count": 1, "booster_tiers": {"sweep": tier}}, 1, 1)["total"]

    assert total(1) < total(2)
    assert total(2) == total(100_000)  # 更高的等级没有价格
    assert len(asked) < 50


def _run(db: Path, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db.as_posix()}", "PYTHONUTF8": "1"}
    done = subprocess.run([sys.executable, *args], cwd=ROOT, env=env, capture_output=True, encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stderr[-2000:]


def _state(db: Path) -> tuple[str, bool, set[str]]:
    with sqlite3.connect(db) as con:
        version = con.execute("select version_num from alembic_version").fetchone()[0]
        table = con.execute("select count(*) from sqlite_master where name in ('bot_requests', 'ix_bot_requests_status')").fetchone()[0] == 2
        columns = {r[1] for r in con.execute("pragma table_info(group_configs)")}
    return version, table, columns & {"join_review", "welcome"}


def test_migration_continues_from_half_done_database(tmp_path):
    db = tmp_path / "half.db"
    _run(db, "-m", "alembic", "upgrade", BEFORE)
    _run(db, "-c", "import asyncio; from app.database import init_db; asyncio.run(init_db())")
    assert _state(db) == (BEFORE, False, set())  # 有迁移记录的数据库，启动时不再抢先建表

    with sqlite3.connect(db) as con:  # 中断之后的样子：表已经建好，版本没有更新，字段也只加了一个
        con.execute(
            "create table bot_requests (id integer primary key autoincrement, kind varchar(16) not null, qq varchar(32) not null, nickname varchar(128) not null, group_id varchar(32) not null, group_name varchar(128) not null,"
            " comment varchar(500) not null, flag varchar(255) not null, status varchar(16) not null, error varchar(500) not null, handled_by varchar(64) not null, created_at datetime not null, handled_at datetime)"
        )
        con.execute("alter table group_configs add column join_review boolean not null default 0")
    _run(db, "-m", "alembic", "upgrade", "head")
    version, table, columns = _state(db)
    assert table and columns == {"join_review", "welcome"} and version >= AFTER


@pytest.mark.skipif(sys.platform == "win32", reason="需要 bash 和 setsid")
def test_deploy_finishes_after_ssh_drops(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import deploy
    finally:
        sys.path.pop(0)
    done = tmp_path / "done"

    def script(body: str) -> bytes:
        return (deploy.LAUNCHER % body).replace("/opt/qqbot", str(tmp_path)).encode()

    ok = subprocess.run(["bash", "-s", "--", "deploy"], input=script('echo "$1 100%"; exit 3'), capture_output=True)
    assert (ok.returncode, ok.stdout) == (3, b"deploy 100%\n")

    proc = subprocess.Popen(["bash", "-s", "--", "deploy"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True)
    proc.stdin.write(script(f"echo a; sleep 1.5; echo b; touch {done}"))
    proc.stdin.close()
    assert proc.stdout.readline() == b"a\n"
    proc.stdout.close()
    os.killpg(proc.pid, signal.SIGHUP)
    proc.wait()
    assert not done.exists()
    for _ in range(50):
        if done.exists():
            break
        time.sleep(0.1)
    assert done.exists()


def test_deploy_stops_services_before_migrating():
    text = (ROOT / "scripts" / "deploy.py").read_text(encoding="utf-8")
    main = text[text.index('echo "[1/4]') :]
    assert main.index("systemctl stop qqbot-bot qqbot-web") < main.index("swap_in ||") < main.index("alembic upgrade head") < main.index("systemctl restart qqbot-bot qqbot-web")


# ---------- 在假的服务器上运行整个部署脚本 ----------

_STUBS = {
    "systemctl": 'echo "systemctl $*" >> "$LOG"; case "$1" in show) echo 1; echo 2;; is-active) [ "$FAIL" != health ] && [ "$FAIL" != both ];; esac',
    "runuser": 'shift 3; exec "$@"', "curl": "printf 200", "sleep": ":", "journalctl": ":", "chown": ":",
    "df": 'echo head; echo "x x x ${FREE:-9000} x"',
}
_PYTHON = """#!/bin/bash
case "$*" in
  *pip*) echo pip >> "$LOG"; [ "$FAIL" != pip ];;
  *alembic*) [ "$FAIL" = broken ] && { echo bad > "$(ls -t backups/deploy-code-*.tgz | head -n 1)"; exit 1; }; [ "$FAIL" != migrate ] && [ "$FAIL" != both ];;
  -c*) exec %s "$@";;
  "- "*) cat > /dev/null; touch "$2";;
esac
"""


def _fake_deploy(tmp_path, fail: str = "", *, deps: bool = False, action: str = "deploy", **env):
    """返回 (退出码, 输出, 线上的代码, 留下几份代码备份, 调用记录)。"""
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import deploy
    finally:
        sys.path.pop(0)
    server, stubs, new, log = (tmp_path / x for x in ("server", "stubs", "new", "log"))
    for folder in (server / "app", server / ".venv/bin", stubs, new / "app"):
        folder.mkdir(parents=True, exist_ok=True)
    if action == "deploy":
        for root, text in ((server, "old"), (new, "new")):
            (root / "app/a.py").write_text(text)
            (root / "pyproject.toml").write_text(f'[project]\ndependencies = ["x{">=2" if deps and text == "new" else ""}"]\n')
    for name, body in _STUBS.items():
        (stubs / name).write_text(f"#!/bin/bash\n{body}\n")
        (stubs / name).chmod(0o755)
    (server / ".venv/bin/python").write_text(_PYTHON % sys.executable)
    (server / ".venv/bin/python").chmod(0o755)
    log.write_text("")
    subprocess.run(["tar", "-czf", str(tmp_path / "pkg.tgz"), "-C", str(new), "app", "pyproject.toml"], check=True)
    script = deploy.REMOTE_SCRIPT.replace("/opt/qqbot", str(server)).replace("/tmp/qqbot-deploy.lock", str(tmp_path / "lock"))
    env = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}", "LOG": str(log), "FAIL": fail, **env}
    done = subprocess.run(["bash", "-s", "--", action, str(tmp_path / "pkg.tgz")], input=script, env=env, capture_output=True, text=True)
    return done.returncode, done.stdout + done.stderr, (server / "app/a.py").read_text(), len(list((server / "backups").glob("deploy-code-*.tgz"))), log.read_text()


bash_only = pytest.mark.skipif(sys.platform == "win32", reason="需要 bash")


@bash_only
def test_deploy_succeeds_and_can_be_rolled_back(tmp_path):
    code, text, live, backups, log = _fake_deploy(tmp_path, deps=True)
    assert (code, live, backups) == (0, "new", 1), text
    assert log.index("pip") < log.index("systemctl stop")  # 先装好依赖才停止服务
    code, text, live, _, _ = _fake_deploy(tmp_path, action="rollback")
    assert (code, live) == (0, "old"), text


@bash_only
@pytest.mark.parametrize(
    ("fail", "kept"),
    [("migrate", 0), ("health", 1), ("both", 1)],  # 还原后服务仍不正常时，要留下还原点
)
def test_failed_deploy_restores_the_old_code(tmp_path, fail, kept):
    code, text, live, backups, _ = _fake_deploy(tmp_path, fail)
    assert (code, live, backups) == (1, "old", kept), text


@bash_only
def test_restore_point_survives_a_failed_restore(tmp_path):
    """还原本身也出错时（例如磁盘满），还原点不能删。"""
    code, _, _, backups, _ = _fake_deploy(tmp_path, "broken")
    assert code != 0 and backups == 1


@bash_only
@pytest.mark.parametrize(("fail", "extra", "word"), [("pip", {}, "依赖安装失败"), ("", {"FREE": "500"}, "磁盘")])
def test_deploy_stops_before_touching_anything(tmp_path, fail, extra, word):
    code, text, live, backups, log = _fake_deploy(tmp_path, fail, deps=True, **extra)
    assert code == 1 and live == "old" and backups == 0 and word in text and "systemctl stop" not in log

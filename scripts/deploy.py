"""一键部署：测试 → 本地 commit → 上传 → 服务器备份 / 替换 / 迁移 / 重启 / 健康检查，失败自动还原代码。

用法（Windows 双击项目根目录的 deploy.bat，Linux 运行 bash deploy.sh）：
    python scripts/deploy.py [-m "提交说明"] [--skip-tests]
    python scripts/deploy.py --rollback      # 还原到上一次部署之前的代码

- 服务器地址写在项目根目录 deploy.local（一行，如 root@1.2.3.4；已被 .gitignore 忽略）
- 使用本机已配置的 SSH 公钥登录，不处理任何密码；不上传 .env / 数据库
- 全部输出同时写入 logs/deploy-last.log
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG_FILE = ROOT / "logs" / "deploy-last.log"
DEPLOY_PATHS = ["app", "frontend", "tests", "docs", "scripts", "migrations", "pyproject.toml", "alembic.ini"]
COMMIT_PATHS = [*DEPLOY_PATHS, ".env.example", ".gitignore", ".gitattributes", "README.md", "README.en.md", "README.zh-TW.md", "LICENSE", "deploy.bat", "deploy.sh", ".github", "integrations"]
if importlib.util.find_spec("local_only"):  # 维护者本机的额外设置，公开版本没有
    import local_only

    COMMIT_PATHS += local_only.COMMIT_PATHS
else:
    local_only = None
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=15"]

# 通过 stdin 交给远端 bash；$1 = deploy / rollback，$2 = 上传的代码包
REMOTE_SCRIPT = r"""
set -euo pipefail
ACTION="$1"; PKG="${2:-}"
APP=/opt/qqbot
ITEMS="app frontend tests docs scripts migrations pyproject.toml alembic.ini"
cd "$APP"
mkdir -p backups
exec 9>/tmp/qqbot-deploy.lock
flock -n 9 || { echo "另一个部署正在进行，已取消"; exit 1; }
TS=$(date +%Y%m%d-%H%M%S)
STAGE="$APP/.deploy-new"

swap_in() {  # 用暂存目录的内容整体替换代码（本地已删除的文件也会一并消失）
  for i in $ITEMS; do
    [ -e "$STAGE/$i" ] || continue
    rm -rf "${APP:?}/$i"
    mv "$STAGE/$i" "$APP/$i"
  done
  rm -rf "$STAGE"
}
unpack() {
  rm -rf "$STAGE"; mkdir "$STAGE"
  tar -xzf "$1" -C "$STAGE"
  chown -R qqbot:qqbot "$STAGE"
}
healthy() {  # 两个服务都在运行、12 秒内没有重启过、后台登录页返回 200
  sleep 6
  local a b code
  a=$(systemctl show -p MainPID --value qqbot-bot qqbot-web | xargs)
  sleep 12
  b=$(systemctl show -p MainPID --value qqbot-bot qqbot-web | xargs)
  systemctl is-active --quiet qqbot-bot && systemctl is-active --quiet qqbot-web || return 1
  [ "$a" = "$b" ] || return 1
  code=$(curl -s -o /dev/null -m 10 -w '%{http_code}' http://127.0.0.1:8080/login || true)
  [ "$code" = 200 ]
}
restore() {
  unpack "$1"; swap_in
  systemctl restart qqbot-bot qqbot-web
}

if [ "$ACTION" = rollback ]; then
  LAST=$(ls -1t backups/deploy-code-*.tgz 2>/dev/null | head -n 1 || true)
  [ -n "$LAST" ] || { echo "没有可还原的代码备份"; exit 1; }
  echo "还原 $LAST"
  restore "$LAST"
  if healthy; then echo "已还原，服务正常"; exit 0; fi
  echo "已还原，但健康检查未通过，请查看日志"; exit 1
fi

KEEP=0; CODE_BACKUP=""
cleanup() {  # 未成功的部署不留还原点，保证 --rollback 指向真正的上一版
  rm -f "$PKG"; rm -rf "$STAGE"
  [ "$KEEP" = 1 ] || [ -z "$CODE_BACKUP" ] || rm -f "$CODE_BACKUP"
}
trap cleanup EXIT
FREE=$(df -Pm "$APP" | awk 'NR==2 {print $4}')
[ "$FREE" -ge 1024 ] || { echo "服务器磁盘只剩 ${FREE} MB，少于 1 GB，没有开始部署。请先在后台「备份」删除旧备份"; exit 1; }
# 内存上限：机器人或网站占用异常时只重启它自己，不拖垮 QQ 和整台服务器
systemctl set-property qqbot-bot.service MemoryMax=700M MemorySwapMax=200M || echo "内存上限没有设置成功，不影响部署"
systemctl set-property qqbot-web.service MemoryMax=400M MemorySwapMax=200M || true
echo "[1/4] 备份数据库与当前代码"
runuser -u qqbot -- .venv/bin/python - "backups/deploy-db-$TS.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect("data/qqbot.db"); dst = sqlite3.connect(sys.argv[1])
src.backup(dst); dst.close(); src.close()
PY
CODE_BACKUP="backups/deploy-code-$TS.tgz"
tar -czf "$CODE_BACKUP" --exclude=__pycache__ $(for i in $ITEMS; do [ -e "$i" ] && echo "$i"; done)

echo "[2/4] 检查代码"
unpack "$PKG"
(cd "$STAGE" && "$APP/.venv/bin/python" -m compileall -q app scripts migrations)
find "$STAGE" -name __pycache__ -prune -exec rm -rf {} +
if ! cmp -s "$STAGE/pyproject.toml" pyproject.toml; then  # 依赖可能有变化；已经满足时 pip 不会下载
  echo "安装依赖"
  .venv/bin/python -c 'import sys, tomllib; print(*tomllib.load(open(sys.argv[1], "rb"))["project"]["dependencies"], sep="\n")' "$STAGE/pyproject.toml" > "$STAGE/requirements.txt"
  .venv/bin/python -m pip install -q --disable-pip-version-check -r "$STAGE/requirements.txt" || { echo "依赖安装失败，没有替换代码，服务继续运行旧版本"; exit 1; }
fi

fail() {
  KEEP=1  # 确认还原成功以前，还原点不能删
  echo "!! 部署失败：$1。最近日志："
  journalctl -u qqbot-bot -u qqbot-web -n 40 --no-pager || true
  echo "!! 正在还原部署前的代码"
  restore "$CODE_BACKUP"
  if healthy; then KEEP=0; echo "已还原到部署前的版本，服务正常"; else echo "已还原代码，但服务仍不正常，请检查日志"; fi
  exit 1
}
echo "[3/4] 停止服务，替换代码并迁移数据库"
# 先停止：空出内存，也避免旧的进程在迁移完成前用新代码重新启动
systemctl stop qqbot-bot qqbot-web || fail "服务停止出错"
swap_in || fail "替换代码出错"
runuser -u qqbot -- .venv/bin/python -m alembic upgrade head || fail "数据库迁移出错"
systemctl restart qqbot-bot qqbot-web || fail "服务重启出错"
echo "[4/4] 健康检查（约 20 秒）"
healthy || fail "健康检查未通过"
KEEP=1

# 只清理本脚本产生的旧备份，各保留最近 5 份
for p in deploy-db deploy-code; do
  ls -1t backups/$p-* 2>/dev/null | tail -n +6 | xargs -r rm -f --
done
echo "部署成功，两个服务运行正常"
"""

# 部署在服务器后台运行，SSH 断开也会做完。输出写进日志，这里只是跟着看
LAUNCHER = r"""
mkdir -p /opt/qqbot/logs
RUN=$(mktemp /tmp/qqbot-deploy-XXXXXX.sh); LOG=/opt/qqbot/logs/deploy-remote.log
cat > "$RUN" <<'QQBOT_REMOTE_END'
%s
QQBOT_REMOTE_END
: > "$LOG"
setsid bash "$RUN" "$@" > "$LOG" 2>&1 < /dev/null &
PID=$!
tail -n +1 -f --pid="$PID" "$LOG" < /dev/null
wait "$PID"; CODE=$?
rm -f "$RUN"
exit "$CODE"
"""
_SSH_LOST = 255  # ssh 自己的错误码


class DeployError(Exception):
    pass


def say(text: str) -> None:
    print(text, flush=True)
    with LOG_FILE.open("a", encoding="utf-8") as fh:
        fh.write(text + "\n")


def run(cmd: list[str], *, stdin: bytes | None = None, env: dict[str, str] | None = None) -> int:
    """执行命令，输出同时显示并写日志。"""
    proc = subprocess.Popen(
        cmd,
        cwd=ROOT,
        env=env,
        stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if stdin is not None and proc.stdin:
        try:
            proc.stdin.write(stdin)
            proc.stdin.close()
        except OSError:
            pass  # 连接失败时管道会提前关闭，错误由退出码体现
    assert proc.stdout is not None
    for line in proc.stdout:
        say("  " + line.decode("utf-8", errors="replace").rstrip())
    return proc.wait()


def check(cmd: list[str], message: str, **kwargs) -> None:
    if run(cmd, **kwargs) != 0:
        raise DeployError(message)


def git_output(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, check=True, encoding="utf-8", errors="replace"
    ).stdout.strip()


def read_host() -> str:
    path = ROOT / "deploy.local"
    host = path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""
    if not host or host.startswith("-") or len(host.split()) != 1:
        raise DeployError("请在项目根目录的 deploy.local 写入一行服务器地址，例如 root@1.2.3.4")
    return host


def check_leaks() -> None:
    if not local_only:
        return
    files = git_output("-c", "core.quotepath=false", "ls-files", "-co", "--exclude-standard").splitlines()
    if found := local_only.leaks(ROOT, files):
        raise DeployError("以下文件带有不能公开的内容，已停止，没有提交，服务器没有变动：" + "、".join(found))


def commit(message: str) -> None:
    check(["git", "-c", "core.safecrlf=false", "add", "-A", "--", *(p for p in COMMIT_PATHS if (ROOT / p).exists())], "git add 失败")
    if not git_output("diff", "--cached", "--name-only"):
        say("  没有新的改动，使用当前提交")
        return
    check(["git", "commit", "-q", "-m", message], "git commit 失败")


def remote(host: str, *args: str) -> None:
    script = (LAUNCHER % REMOTE_SCRIPT).replace("\r\n", "\n").encode("utf-8")
    code = run(["ssh", *SSH_OPTS, host, "bash", "-s", "--", *args], stdin=script)
    if code == _SSH_LOST:
        raise DeployError("和服务器的连接中断。已经开始的部署会在服务器上继续，请等 3 分钟再打开后台确认；结果在服务器的 /opt/qqbot/logs/deploy-remote.log")
    if code != 0:
        raise DeployError("服务器端执行失败（见上方输出）")


def deploy(message: str, skip_tests: bool) -> None:
    host = read_host()
    if not skip_tests:
        say("== 运行测试（约 1 分钟，期间没有输出属正常现象）")
        env = {**os.environ, "RUN_REAL_API_TESTS": "0", "PYTHONUTF8": "1"}
        check([sys.executable, "-m", "pytest", "-q", "-W", "ignore"], "测试未通过，已停止，服务器没有变动", env=env)
    check_leaks()
    say("== 提交到本地 Git")
    commit(message)
    say(f"== 部署 {git_output('log', '-1', '--format=%h %s')}")
    with tempfile.TemporaryDirectory() as tmp:
        package = Path(tmp) / "qqbot.tgz"
        # 从提交打包：不会带上未跟踪文件，换行符也统一为 LF
        check(["git", "archive", "--format=tar.gz", "-o", str(package), "HEAD", *DEPLOY_PATHS], "打包失败")
        target = f"/tmp/qqbot-deploy-{datetime.now():%Y%m%d%H%M%S}.tgz"
        check(["scp", "-q", *SSH_OPTS, str(package), f"{host}:{target}"], "上传失败，服务器没有变动（请检查网络与 SSH）")
    remote(host, "deploy", target)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="PixelBot 一键部署")
    parser.add_argument("-m", "--message", default=f"deploy: {datetime.now():%Y-%m-%d %H:%M}")
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    LOG_FILE.parent.mkdir(exist_ok=True)
    LOG_FILE.write_text(f"{datetime.now():%Y-%m-%d %H:%M:%S}\n", encoding="utf-8")
    try:
        if args.rollback:
            say("== 还原上一次部署前的代码")
            remote(read_host(), "rollback")
        else:
            deploy(args.message, args.skip_tests)
    except (DeployError, OSError, subprocess.CalledProcessError) as e:
        say(f"\n[失败] {e}")
        return 1
    say("\n[完成]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

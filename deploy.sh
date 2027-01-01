#!/usr/bin/env bash
# Linux 上的 deploy.bat。Windows 的 .venv 在 Linux 不能用，所以虚拟环境另外放在用户目录里。
#   bash deploy.sh                 测试并部署
#   bash deploy.sh --rollback      还原上一次部署前的代码
#   bash deploy.sh --setup         只准备虚拟环境
set -euo pipefail
cd "$(dirname "$0")"
VENV="${QQBOT_VENV:-$HOME/.local/share/qqbot-venv}"
if [ ! -x "$VENV/bin/python" ]; then
  echo "第一次使用，正在准备 $VENV（需要 Python 3.12 以上）"
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || { echo "Python 版本太旧"; exit 1; }
  python3 -m venv "$VENV"
  "$VENV/bin/python" -m pip install -q -e ".[dev]"
fi
[ "${1:-}" = "--setup" ] && { echo "$VENV/bin/python"; exit 0; }
exec "$VENV/bin/python" scripts/deploy.py "$@"

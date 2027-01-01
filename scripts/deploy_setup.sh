#!/usr/bin/env bash
# 第一次安装：建立运行用户和虚拟环境，安装依赖。先把代码放到 /opt/qqbot，完整步骤见 docs/部署说明.md
# 用法：以 root 执行 bash scripts/deploy_setup.sh，要用 Discord 时执行 EXTRAS=discord bash scripts/deploy_setup.sh
set -euo pipefail

APP_DIR="/opt/qqbot"
APP_USER="qqbot"

echo "==> 创建应用目录 ${APP_DIR}"
mkdir -p "${APP_DIR}"

echo "==> 创建运行用户 ${APP_USER}（如不存在）"
if ! id "${APP_USER}" &>/dev/null; then
    useradd --system --home "${APP_DIR}" --shell /usr/sbin/nologin "${APP_USER}"
fi

echo "==> 安装系统依赖"
DEBIAN_FRONTEND=noninteractive apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
    python3 python3-venv python3-pip git curl

echo "==> 创建虚拟环境"
if [ ! -d "${APP_DIR}/.venv" ]; then
    python3 -m venv "${APP_DIR}/.venv"
fi

echo "==> 安装 Python 依赖（清华镜像）"
export PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
"${APP_DIR}/.venv/bin/pip" install --upgrade pip -q
# 依赖写在 pyproject.toml；EXTRAS=discord 时一起安装 Discord 需要的程序库
"${APP_DIR}/.venv/bin/pip" install -q "${APP_DIR}${EXTRAS:+[${EXTRAS}]}"
"${APP_DIR}/.venv/bin/pip" uninstall -q -y qqbot  # 只要依赖，程序直接从目录运行

echo "==> 设置目录权限"
chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}"

echo "==> 部署脚本执行完成"
echo "    应用目录: ${APP_DIR}"
echo "    venv:     ${APP_DIR}/.venv"
echo "    下一步: 配置 .env -> 执行 alembic upgrade head -> 配置 systemd"

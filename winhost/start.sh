#!/usr/bin/env bash
# 前台启动（Ctrl+C 停止）。
# 装了 systemd/launchd 的话不用这个，直接 systemctl start labai-gateway。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

if [[ ! -x .venv/bin/python ]]; then
  echo "还没装依赖，先运行： bash install.sh"
  exit 1
fi

exec .venv/bin/python manage.py start

#!/usr/bin/env bash
# 停止后台实例。装了 systemd 的机器建议用 systemctl stop，这个脚本也照样能用
# （它按端口找进程，不依赖服务管理器）。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

if [[ ! -x .venv/bin/python ]]; then
  echo "还没装依赖，先运行： bash install.sh"
  exit 1
fi

exec .venv/bin/python manage.py stop

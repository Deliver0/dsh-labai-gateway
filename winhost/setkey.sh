#!/usr/bin/env bash
# 换 DeepSeek API Key（Linux / macOS 版，对应 setkey.bat）
#
#   bash setkey.sh            交互输入
#   bash setkey.sh sk-xxxx    直接给
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

if [[ ! -x .venv/bin/python ]]; then
  echo "还没装依赖，先运行： bash install.sh"
  exit 1
fi

exec .venv/bin/python setkey.py "$@"

#!/usr/bin/env bash
# 起服务并打开管理面板（Linux / macOS 版，对应 admin.bat）
#
# 端口从 config.json 读，不写死。没图形界面的机器上只打印地址，不尝试开浏览器。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

VPY=".venv/bin/python"
[[ -x "$VPY" ]] || { echo "[错误] 还没装依赖，先运行： bash install.sh"; exit 1; }
[[ -f config.json ]] || { echo "[错误] 找不到 config.json"; exit 1; }

PORT="$("$VPY" -c "import json;print(json.load(open('config.json',encoding='utf-8'))['port'])")"
TOKEN="$("$VPY" -c "import json;print(json.load(open('config.json',encoding='utf-8'))['admin_token'])")"

URL="http://127.0.0.1:$PORT/admin?token=$TOKEN"

healthz() { "$VPY" - "$PORT" <<'PY' >/dev/null 2>&1
import sys, urllib.request
try:
    urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/healthz", timeout=2).read()
except Exception:
    sys.exit(1)
PY
}

if ! healthz; then
  echo "  网关没在跑，正在后台启动 ..."
  mkdir -p logs
  nohup "$VPY" manage.py start >> logs/service.log 2>&1 &
  for _ in $(seq 1 15); do healthz && break; sleep 1; done
  healthz || echo "  [注意] 15 秒内没起来，看看 logs/service.log"
else
  echo "  网关已在运行"
fi

echo
echo "  管理面板  $URL"
echo

# 有图形界面就打开浏览器，纯终端（服务器）就只打印
if [[ "$(uname -s)" == "Darwin" ]]; then
  open "$URL" 2>/dev/null || true
elif [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]] && command -v xdg-open >/dev/null 2>&1; then
  xdg-open "$URL" >/dev/null 2>&1 || true
else
  echo "  （没有图形界面，请手动复制上面的地址到浏览器打开）"
fi

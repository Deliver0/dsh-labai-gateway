#!/usr/bin/env bash
# Linux / macOS 环境自检 —— 装之前或出问题时跑一遍，逐项报结论。
#
#   bash doctor.sh
#
# 只读检查，不改任何东西，不联网花钱。全部 OK 就可以直接 bash install.sh。
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

OK=0; BAD=0; WARN=0
say()  { printf "\n\033[1;36m%s\033[0m\n" "$*"; }
pass() { printf "  \033[1;32mOK\033[0m    %s\n" "$*"; OK=$((OK+1)); }
fail() { printf "  \033[1;31mFAIL\033[0m  %s\n" "$*"; BAD=$((BAD+1)); }
note() { printf "  \033[1;33m注意\033[0m  %s\n" "$*"; WARN=$((WARN+1)); }

say "1. 系统"
OS="$(uname -s)"
if [[ "$OS" == "Linux" || "$OS" == "Darwin" ]]; then
  pass "平台 $OS $(uname -r)"
else
  fail "平台 $OS —— 只支持 Linux / macOS，Windows 请用 setup.ps1"
fi

say "2. Python"
PY=""
for cand in python3.13 python3.12 python3.11 python3.10 python3 python; do
  command -v "$cand" >/dev/null 2>&1 || continue
  v="$("$cand" -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null || true)"
  [[ -n "$v" ]] || continue
  major="${v%%.*}"; minor="${v##*.}"
  if [[ "$major" -eq 3 && "$minor" -ge 10 ]]; then PY="$cand"; PYVER="$v"; break; fi
done
if [[ -n "$PY" ]]; then
  pass "Python $PYVER（$PY）"
else
  fail "没找到 Python 3.10+。Ubuntu: sudo apt install python3 python3-venv"
fi
if [[ -n "$PY" ]] && "$PY" -c 'import venv, ensurepip' >/dev/null 2>&1; then
  pass "venv / ensurepip 可用"
elif [[ -n "$PY" ]]; then
  fail "缺 venv 模块。Ubuntu: sudo apt install python3-venv"
fi

say "3. 虚拟环境与依赖"
VPY=".venv/bin/python"
# 读配置用的解释器：优先 venv，没有就退到刚找到的系统 Python。
# 不能直接写 "${VPY:-python3}" —— venv 目录不存在时 VPY 是非空字符串，回退不生效。
if [[ -x "$VPY" ]]; then PYC="$VPY"; elif [[ -n "$PY" ]]; then PYC="$PY"; else PYC=""; fi

if [[ -x "$VPY" ]]; then
  pass "虚拟环境已存在"
  missing=""
  for m in fastapi uvicorn pydantic jwt cryptography httpx; do
    "$VPY" -c "import $m" >/dev/null 2>&1 || missing="$missing $m"
  done
  if [[ -z "$missing" ]]; then pass "运行依赖齐全"; else fail "缺依赖：$missing（重跑 install.sh）"; fi
  if "$VPY" -c "import psutil" >/dev/null 2>&1; then
    pass "psutil 可用（manage.py 走跨平台路径）"
  else
    note "没装 psutil，manage.py 会退回 netstat/ss 找端口 —— 能用，只是不如 psutil 准"
  fi
else
  note "还没建虚拟环境，install.sh 会建"
fi

# 配置读取统一走这个函数，解释器不在就返回空串而不是报错
cfg() {
  [[ -n "$PYC" ]] || { echo ""; return; }
  "$PYC" - "$1" <<'PY' 2>/dev/null || echo ""
import json, sys
try:
    c = json.load(open("config.json", encoding="utf-8"))
except Exception:
    print(""); raise SystemExit
v = c.get(sys.argv[1])
print("" if v is None else v)
PY
}

say "4. 配置"
if [[ -f config.json ]]; then
  port="$(cfg port)"; port="${port:-8800}"
  pass "config.json 存在，端口 $port"
  keylen="$("$PYC" -c "import json;print(len(json.load(open('config.json',encoding='utf-8')).get('deepseek_api_key','')))" 2>/dev/null || echo 0)"
  if [[ "${keylen:-0}" -gt 12 ]]; then pass "API Key 已配置"; else note "API Key 未配置，装完用 bash setkey.sh 补"; fi
  tok="$("$PYC" -c "import json;print(len(json.load(open('config.json',encoding='utf-8')).get('admin_token','')))" 2>/dev/null || echo 0)"
  if [[ "${tok:-0}" -ge 16 ]]; then pass "admin_token 已生成"; else fail "admin_token 缺失或太短"; fi

  # 当前用户能不能写这个目录（systemd 以当前用户身份跑，权限不对会起不来）
  if [[ -w "." ]] && [[ -w "config.json" ]]; then pass "目录与配置可写"; else fail "目录或 config.json 不可写"; fi
else
  note "还没有 config.json，install.sh 会生成"
fi

say "5. 目录与权限"
mkdir -p data logs 2>/dev/null
if [[ -w "data" && -w "logs" ]]; then pass "data/ 与 logs/ 可写"; else fail "data/ 或 logs/ 不可写（检查属主）"; fi

say "6. 端口"
port="${port:-$(cfg port)}"; port="${port:-8800}"
if [[ -n "$PYC" ]] && "$PYC" -c "import socket,sys; s=socket.socket(); s.settimeout(1); sys.exit(0 if s.connect_ex(('127.0.0.1',$port))!=0 else 1)" 2>/dev/null; then
  pass "端口 $port 空闲"
else
  note "端口 $port 已被占用（可能网关已经在跑，用 manage.py status 确认）"
fi

say "7. 服务管理器"
if command -v systemctl >/dev/null 2>&1; then
  pass "有 systemd —— install.sh 会装成开机自启服务"
elif [[ "$OS" == "Darwin" ]] && command -v launchctl >/dev/null 2>&1; then
  pass "有 launchd —— install.sh 会装成登录自启服务"
else
  note "没有 systemd/launchd，只能用 bash start.sh 手动起"
fi

say "8. 防火墙"
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -qi active; then
  note "ufw 在运行，install.sh 会尝试放行端口（可能要 sudo）"
elif command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
  note "firewalld 在运行，install.sh 会尝试放行端口（可能要 root）"
else
  pass "没有活动的 ufw/firewalld"
fi

say "9. 网关是否在跑"
if [[ -x "$VPY" ]]; then
  "$VPY" manage.py status 2>/dev/null | sed 's/^/  /'
else
  note "还没建虚拟环境，跳过"
fi

printf "\n"
printf "结果：%d 通过 / %d 失败 / %d 注意\n" "$OK" "$BAD" "$WARN"
if [[ $BAD -eq 0 ]]; then
  printf '\033[1;32m可以运行 bash install.sh 了\033[0m\n'
  exit 0
fi
printf '\033[1;31m先把上面的 FAIL 解决掉\033[0m\n'
exit 1

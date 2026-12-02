#!/usr/bin/env bash
# 实验室 AI 助手 · Linux / macOS 主机安装脚本
#
#   bash install.sh                 正常安装（会问要不要开机自启）
#   bash install.sh --no-service    不装 systemd/launchd，手动 start.sh 启动
#   bash install.sh --port 8800     指定端口（默认 8800）
#
# 和 Windows 的 setup.ps1 干的是同一件事：
#   建虚拟环境 -> 装依赖 -> 生成 config.json -> 测连通性 -> 放行防火墙 -> 起服务
#
# 全程可以重跑。已有的 config.json / data/ 一律保留，不会覆盖密钥和数据库。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

WANT_SERVICE=1
PORT_ARG=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --no-service) WANT_SERVICE=0; shift ;;
    --port) PORT_ARG="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "不认识的参数: $1（用 --help 看用法）"; exit 1 ;;
  esac
done

say()  { printf "\n\033[1;36m==> %s\033[0m\n" "$*"; }
info() { printf "      %s\n" "$*"; }
warn() { printf "\033[1;33m[注意] %s\033[0m\n" "$*"; }
die()  { printf "\033[1;31m[失败] %s\033[0m\n" "$*"; exit 1; }

# 权限类操作（防火墙、服务、日志）失败不该让整个安装中断 —— 那些都是锦上添花，
# 真正致命的是 Python/依赖/配置文件，那些点我会显式 die。
perm() { "$@" >/dev/null 2>&1 || true; }

OS="$(uname -s)"
case "$OS" in
  Linux)  PLATFORM=linux ;;
  Darwin) PLATFORM=mac ;;
  *)      die "这个脚本只支持 Linux 和 macOS（当前是 $OS）。Windows 请用 setup.ps1。" ;;
esac

printf "\n==========================================\n"
printf "  实验室 AI 助手 · %s 主机安装\n" "$PLATFORM"
printf "==========================================\n"

# ---------------------------------------------------------------- 1. Python
say "[1/7] 检查 Python"
PY=""
for cand in python3.13 python3.12 python3.11 python3.10 python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then
    v="$("$cand" -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null || true)"
    if [[ -n "$v" ]]; then
      major="${v%%.*}"; minor="${v##*.}"
      if [[ "$major" -eq 3 && "$minor" -ge 10 ]]; then PY="$cand"; PYVER="$v"; break; fi
    fi
  fi
done
[[ -n "$PY" ]] || die "没找到 Python 3.10+。
  Ubuntu/Debian:  sudo apt install -y python3 python3-venv python3-pip
  CentOS/RHEL:    sudo dnf install -y python3 python3-pip
  macOS:          brew install python@3.12"
info "Python $PYVER（$PY）"

# venv 在 Debian 系是单独的包，缺了会在下一步报 ensurepip 失败，提前提示
if ! "$PY" -c 'import venv, ensurepip' >/dev/null 2>&1; then
  die "这个 Python 缺 venv/ensurepip 模块。
  Ubuntu/Debian:  sudo apt install -y python3-venv
  CentOS/RHEL:    sudo dnf install -y python3-pip"
fi

# ---------------------------------------------------------------- 2. 虚拟环境
say "[2/7] 创建运行环境（第一次要下依赖，约 1-3 分钟）"
VPY="$HERE/.venv/bin/python"
if [[ ! -x "$VPY" ]]; then
  "$PY" -m venv .venv
fi
"$VPY" -m pip install --quiet --upgrade pip

# 先试清华镜像，失败回退官方源（和 setup.ps1 一致）
if ! "$VPY" -m pip install --quiet -r requirements.txt \
      -i https://pypi.tuna.tsinghua.edu.cn/simple 2>/dev/null; then
  warn "清华镜像不可用，切到官方源 ..."
  "$VPY" -m pip install --quiet -r requirements.txt \
    || die "依赖安装失败。检查这台机器能不能上外网。"
fi
info "依赖安装完成"

# ---------------------------------------------------------------- 3. 配置
say "[3/7] 生成配置"
if [[ -f config.json ]]; then
  info "发现已有 config.json，保留原有密钥"
fi

# 交给 Python 生成/补全：结构跟当前版本对齐，缺字段补默认值，已有的值一个不动
CFG_PORT="${PORT_ARG:-}" "$VPY" - <<'PYCONF'
import json, os, secrets, sys
from pathlib import Path

p = Path("config.json")
conf = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

port = os.environ.get("CFG_PORT", "").strip()
if port:
    if not port.isdigit():
        sys.exit(f"端口必须是数字: {port}")
    conf["port"] = int(port)
conf.setdefault("port", 8800)

# 缺才补，有就保留 —— 重跑安装不会把密钥换掉
conf.setdefault("admin_token", secrets.token_urlsafe(32))
conf.setdefault("jwt_secret", secrets.token_urlsafe(48))
conf.setdefault("deepseek_api_key", "")
conf.setdefault("deepseek_base", "https://api.deepseek.com")
conf.setdefault("models", [
    {"id": "deepseek-flash", "name": "DeepSeek Flash"},
    {"id": "deepseek-v4-pro", "name": "DeepSeek V4 Pro"},
])
conf.setdefault("default_model", "deepseek-flash")
conf.setdefault("monthly_cost", 60.0)      # 每人每月 ¥，0 或 -1 = 不限
conf.setdefault("monthly_tokens", 0)       # 0 = 不限（现在上限只看金额）
conf.setdefault("token_ttl_hours", 12)
conf.setdefault("cookie_secure", False)
conf.setdefault("invite_ttl_hours", 24)
conf.setdefault("auto_approve", True)
conf.setdefault("identity_mode", "device")
conf.setdefault("pricing", {
    "deepseek-flash": {
        "cache_hit":  {"peak": 0.04, "offpeak": 0.02},
        "cache_miss": {"peak": 2.0,  "offpeak": 1.0},
        "output":     {"peak": 8.0,  "offpeak": 4.0},
    },
    "deepseek-v4-pro": {
        "cache_hit":  {"peak": 0.30, "offpeak": 0.15},
        "cache_miss": {"peak": 9.0,  "offpeak": 4.5},
        "output":     {"peak": 27.0, "offpeak": 13.5},
    },
})
conf.setdefault("holidays", [])
conf.setdefault("admin_allow_ips", ["127.0.0.1", "::1"])
conf.setdefault("trust_proxy", False)
conf.setdefault("balance_watch_minutes", 5)

p.write_text(json.dumps(conf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"      配置已写入 config.json（端口 {conf['port']}）")
PYCONF

# API Key 单独问，不在 Python 里做（要交互、要静默输入）
CUR_KEY="$("$VPY" -c "import json;print(json.load(open('config.json',encoding='utf-8')).get('deepseek_api_key',''))")"
if [[ -z "$CUR_KEY" ]]; then
  echo
  echo "  请粘贴 DeepSeek API Key（platform.deepseek.com -> API keys，以 sk- 开头）"
  printf "  输入时不会显示，粘贴后回车（直接回车可跳过，之后用 setkey.sh 补）："
  read -rs NEW_KEY || true
  echo
  if [[ -n "$NEW_KEY" ]]; then
    KEY="$NEW_KEY" "$VPY" -c "
import json, os
p='config.json'; c=json.load(open(p,encoding='utf-8'))
c['deepseek_api_key']=os.environ['KEY'].strip()
open(p,'w',encoding='utf-8').write(json.dumps(c,ensure_ascii=False,indent=2)+'\n')
"
    info "API Key 已写入"
  else
    warn "跳过。装完记得运行： bash setkey.sh"
  fi
else
  info "API Key 已配置，跳过"
fi

PORT="$("$VPY" -c "import json;print(json.load(open('config.json',encoding='utf-8'))['port'])")"

# ---------------------------------------------------------------- 4. 连通性
say "[4/7] 测试 DeepSeek 连通性"
"$VPY" check.py || warn "连通性测试没通过，先继续，稍后用 check.py 再查。"

# ---------------------------------------------------------------- 5. 数据目录
say "[5/7] 准备数据目录"
mkdir -p data logs
info "data/ 存数据库，logs/ 存日志"

# ---------------------------------------------------------------- 6. 端口放行
say "[6/7] 端口放行"
PORT_OPENED=0
if [[ "$PLATFORM" == "linux" ]]; then
  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -qi active; then
    if sudo -n ufw allow "$PORT/tcp" >/dev/null 2>&1 || ufw allow "$PORT/tcp" >/dev/null 2>&1; then
      info "ufw 已放行 TCP $PORT"; PORT_OPENED=1
    else
      warn "ufw 放行失败（需要 sudo）。手动执行： sudo ufw allow $PORT/tcp"
    fi
  elif command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
    if firewall-cmd --permanent --add-port="$PORT/tcp" >/dev/null 2>&1 && firewall-cmd --reload >/dev/null 2>&1; then
      info "firewalld 已放行 TCP $PORT"; PORT_OPENED=1
    else
      warn "firewalld 放行失败（需要 root）。手动执行： sudo firewall-cmd --permanent --add-port=$PORT/tcp && sudo firewall-cmd --reload"
    fi
  else
    info "没检测到活动的 ufw/firewalld，跳过（云服务器还要去安全组放行 $PORT）"
  fi
elif [[ "$PLATFORM" == "mac" ]]; then
  info "macOS 首次启动时系统会弹窗问「是否允许 python 接受传入连接」，点「允许」"
fi
[[ $PORT_OPENED -eq 1 ]] || true

# ---------------------------------------------------------------- 7. 开机自启
say "[7/7] 开机自启"
SERVICE_INSTALLED=0

if [[ $WANT_SERVICE -eq 1 ]]; then
  if [[ "$PLATFORM" == "linux" ]] && command -v systemctl >/dev/null 2>&1; then
    # systemd 是 Linux 的服务管家：开机自动拉起来、崩了自动重启、日志进 journalctl。
    # 装成「系统级」还是「用户级」，取决于当前有没有 root。
    if [[ $EUID -eq 0 ]]; then
      UNIT=/etc/systemd/system/labai-gateway.service
      cat > "$UNIT" <<EOF
[Unit]
Description=Lab AI Gateway
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$HERE
ExecStart=$VPY manage.py start
Restart=always
RestartSec=5
StandardOutput=append:$HERE/logs/service.log
StandardError=append:$HERE/logs/service.log

[Install]
WantedBy=multi-user.target
EOF
      systemctl daemon-reload || true
      systemctl enable labai-gateway >/dev/null 2>&1 || true
      if systemctl restart labai-gateway; then
        info "已装系统服务 labai-gateway（开机自启，崩溃自动重启）"
        info "看日志： sudo journalctl -u labai-gateway -f"
        SERVICE_INSTALLED=1
      else
        warn "systemd 服务启动失败，退回手动方式。可手动查： systemctl status labai-gateway"
        SERVICE_INSTALLED=0
      fi
    else
      # 非 root：装成用户级服务，同样能开机自启（要开 lingering）
      UDIR="$HOME/.config/systemd/user"
      mkdir -p "$UDIR"
      cat > "$UDIR/labai-gateway.service" <<EOF
[Unit]
Description=Lab AI Gateway
After=network-online.target

[Service]
Type=simple
WorkingDirectory=$HERE
ExecStart=$VPY manage.py start
Restart=always
RestartSec=5
StandardOutput=append:$HERE/logs/service.log
StandardError=append:$HERE/logs/service.log

[Install]
WantedBy=default.target
EOF
      systemctl --user daemon-reload || true
      systemctl --user enable labai-gateway >/dev/null 2>&1 || true
      if systemctl --user restart labai-gateway; then
        SERVICE_INSTALLED=1
        # 不开 lingering 的话，用户没登录时服务不会起来
        sudo -n loginctl enable-linger "$USER" >/dev/null 2>&1 \
          || warn "没开 lingering，重启机器后要登录一次才会自动起来。想开机就起： sudo loginctl enable-linger $USER"
        info "已装用户服务 labai-gateway（systemctl --user status labai-gateway 查看）"
      else
        warn "用户级服务启动失败（某些机器的 systemd --user 没开 dbus），退回手动方式"
        SERVICE_INSTALLED=0
      fi
    fi
  elif [[ "$PLATFORM" == "mac" ]]; then
    PLIST="$HOME/Library/LaunchAgents/top.labai.gateway.plist"
    mkdir -p "$HOME/Library/LaunchAgents"
    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>top.labai.gateway</string>
  <key>ProgramArguments</key>
  <array>
    <string>$VPY</string>
    <string>$HERE/manage.py</string>
    <string>start</string>
  </array>
  <key>WorkingDirectory</key><string>$HERE</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$HERE/logs/service.log</string>
  <key>StandardErrorPath</key><string>$HERE/logs/service.log</string>
</dict>
</plist>
EOF
    launchctl unload "$PLIST" >/dev/null 2>&1 || true
    launchctl load "$PLIST" >/dev/null 2>&1 \
      && { info "已装 launchd 服务（登录后自动启动）"; SERVICE_INSTALLED=1; } \
      || warn "launchd 加载失败，用 bash start.sh 手动起"
  else
    info "没有 systemd / launchd，跳过"
  fi
else
  info "按 --no-service 跳过（手动 bash start.sh 启动）"
fi

# 没装成服务就前台拉起一次，保证装完就能用
if [[ $SERVICE_INSTALLED -eq 0 ]]; then
  if "$VPY" manage.py status 2>/dev/null | grep -q "运行中"; then
    info "服务已经在跑"
  else
    nohup "$VPY" manage.py start >> logs/service.log 2>&1 &
    info "已在后台启动（pid $!），日志 logs/service.log"
  fi
fi

# ---------------------------------------------------------------- 验证 + 汇总
OK=0
for _ in $(seq 1 20); do
  if "$VPY" - "$PORT" <<'PYCHK' >/dev/null 2>&1
import sys, urllib.request
try:
    urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/healthz", timeout=2).read()
except Exception:
    sys.exit(1)
PYCHK
  then OK=1; break; fi
  sleep 1
done

LAN="$("$VPY" - <<'PYIP'
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
try:
    s.connect(("10.255.255.255", 1)); print(s.getsockname()[0])
except OSError:
    print("")
finally:
    s.close()
PYIP
)"

printf "\n"
if [[ $OK -eq 1 ]]; then
  printf '\033[1;32m安装完成，服务已在运行\033[0m\n\n'
else
  printf '\033[1;33m服务似乎没起来，看看日志： tail -50 logs/service.log\033[0m\n\n'
fi

TOKEN="$("$VPY" -c "import json;print(json.load(open('config.json',encoding='utf-8'))['admin_token'])")"

cat <<EOF
  本机访问    http://127.0.0.1:$PORT
EOF
[[ -n "$LAN" ]] && cat <<EOF
  局域网访问  http://$LAN:$PORT
  学生查额度  http://$LAN:$PORT/my
EOF
cat <<EOF
  管理面板    http://127.0.0.1:$PORT/admin?token=$TOKEN
  管理员令牌  $TOKEN
  配置文件    $HERE/config.json

常用命令

  bash start.sh                    前台启动（Ctrl+C 停）
  bash stop.sh                     停止后台实例
  .venv/bin/python manage.py status   看运行状态
  tail -f logs/service.log         跟踪日志

下一步

  1. 自检，确认整条链路正常：
       .venv/bin/python e2e_approval.py
       .venv/bin/python e2e_portal.py

  2. 添加第一个同学，记下返回的邀请码：
       .venv/bin/python admin_cli.py add 张三 zhangsan@mail.com
     （没有 admin_cli.py 就打开管理面板，在网页上点）

  3. 把这个文件发给同学：
       dsh-plugin/README.md

管理员令牌相当于总钥匙，别发到群里、别写进文档。
EOF

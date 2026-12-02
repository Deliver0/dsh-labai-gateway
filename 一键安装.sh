#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# 实验室 AI 网关 · Linux / macOS 一键安装
#
# 真正的活都在 install-labai.mjs 里，这里只干两件事：
#   1. 确认这台机器有 node
#   2. 把参数原样转过去
#
# 用法：
#   bash 一键安装.sh                 正常安装
#   bash 一键安装.sh --repair        断线重连 / 升级，不用打字
#   bash 一键安装.sh --uninstall     卸载
#   bash 一键安装.sh --help          看全部选项
# ---------------------------------------------------------------------------
set -eu

cd "$(dirname "$0")"

if ! command -v node >/dev/null 2>&1; then
  cat <<'EOF'

  没找到 node。

  DSH 本身就是 Node 写的，装完 DSH 一般就有 node。
  如果确实没有，装个 Node 20 以上的版本再来：

    macOS    brew install node
    Ubuntu   sudo apt install nodejs
    Fedora   sudo dnf install nodejs

EOF
  exit 1
fi

# 版本太老的话 fetch/ESM 都可能有问题，提前说清楚，别让它在半路报错
NODE_MAJOR=$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)
if [ "${NODE_MAJOR:-0}" -lt 16 ]; then
  echo
  echo "  这台机器的 Node 是 $(node -v)，太老了，至少需要 16。"
  echo "  升级一下再来：https://nodejs.org/"
  echo
  exit 1
fi

exec node install-labai.mjs "$@"

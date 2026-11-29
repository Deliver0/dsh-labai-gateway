"""
启动 / 停止 / 查看状态（Windows 主机上用）

    python manage.py start     前台启动（关掉窗口就停）
    python manage.py stop      停止后台运行的实例
    python manage.py status    看是否在跑、监听哪个端口
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent


def conf() -> dict:
    p = BASE / "config.json"
    if not p.exists():
        sys.exit("找不到 config.json，请先运行 setup.ps1")
    return json.loads(p.read_text(encoding="utf-8"))


def find_pids(port: int) -> list[int]:
    try:
        out = subprocess.run(
            ["netstat", "-ano"], capture_output=True, text=True,
            encoding="utf-8", errors="ignore",
        ).stdout
    except Exception:
        return []
    pids = set()
    for line in out.splitlines():
        if "LISTENING" not in line.upper():
            continue
        if f":{port} " not in line:
            continue
        parts = line.split()
        if parts and parts[-1].isdigit():
            pids.add(int(parts[-1]))
    return sorted(pids)


def start() -> None:
    c = conf()
    port = int(c.get("port", 8000))
    if find_pids(port):
        print(f"端口 {port} 已被占用，服务可能已经在跑。用 status 看看。")
        return
    os.chdir(BASE)
    print(f"启动中… 访问 http://127.0.0.1:{port}")
    print("按 Ctrl+C 停止\n")
    import uvicorn
    # proxy_headers 只在确实架了反向代理时打开。默认关掉，否则 uvicorn 会把
    # X-Forwarded-For 当成真实来源 —— 局域网里谁都能伪造，API Key 绑 IP 就形同虚设。
    uvicorn.run("app:app", host="0.0.0.0", port=port,
                proxy_headers=bool(c.get("trust_proxy")), log_level="info")


def stop() -> None:
    port = int(conf().get("port", 8000))
    pids = find_pids(port)
    if not pids:
        print("没有在运行。")
        return
    for pid in pids:
        try:
            # taskkill 在中文 Windows 上输出 GBK，别按 UTF-8 解码（否则抛 UnicodeDecodeError）
            subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="ignore")
            print(f"已停止进程 {pid}")
        except Exception as exc:
            print(f"停止 {pid} 失败: {exc}")


def lan_ip() -> str:
    """本机局域网地址，用来拼发给同学的链接（同 app.lan_ip，不真的发包）。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def status() -> None:
    c = conf()
    port = int(c.get("port", 8000))
    pids = find_pids(port)
    if pids:
        print(f"运行中  端口 {port}  进程 {', '.join(map(str, pids))}")
        print(f"本机访问  http://127.0.0.1:{port}")
    else:
        print(f"未运行（端口 {port} 没有监听）")
    host = lan_ip()
    if host:
        print(f"学生查询  http://{host}:{port}/my")
    print(f"每月额度  ¥{c.get('monthly_cost', 0):.2f}/人（按估算费用算）")
    print(f"月度上限  {c.get('monthly_tokens'):,} tokens")
    key = c.get("deepseek_api_key", "")
    print(f"API Key   {key[:6]}…{key[-4:]}" if len(key) > 12 else "API Key   未配置")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    {"start": start, "stop": stop, "status": status}.get(cmd, status)()

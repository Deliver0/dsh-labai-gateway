"""
启动 / 停止 / 查看状态

    python manage.py start     前台启动（关掉窗口就停）
    python manage.py stop      停止后台运行的实例
    python manage.py status    看是否在跑、监听哪个端口

Windows 和 Linux 都能跑。查端口用 psutil（有就精确、没有就退回系统工具），
停进程在 Windows 上走 taskkill、在 Linux 上走 SIGTERM → 等不住再 SIGKILL。
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
IS_WIN = os.name == "nt"

try:  # psutil 是可选依赖，装上就跨平台一把抓，没装也能用
    import psutil
except ImportError:  # pragma: no cover - 取决于部署环境
    psutil = None


def conf() -> dict:
    p = BASE / "config.json"
    if not p.exists():
        sys.exit("找不到 config.json，请先运行 setup.ps1（Windows）或 install.sh（Linux）")
    return json.loads(p.read_text(encoding="utf-8"))


def _pids_psutil(port: int) -> list[int]:
    pids = set()
    for conn in psutil.net_connections(kind="inet"):
        if conn.status == psutil.CONN_LISTEN and conn.laddr and conn.laddr.port == port:
            if conn.pid:
                pids.add(conn.pid)
    return sorted(pids)


def _pids_netstat(port: int) -> list[int]:
    """没有 psutil 时的退路。Windows 解析 netstat -ano，Linux 解析 ss -ltnp。"""
    pids = set()
    try:
        if IS_WIN:
            out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                                 encoding="utf-8", errors="ignore").stdout
            for line in out.splitlines():
                if "LISTENING" not in line.upper() or f":{port} " not in line:
                    continue
                parts = line.split()
                if parts and parts[-1].isdigit():
                    pids.add(int(parts[-1]))
        else:
            out = subprocess.run(["ss", "-ltnp"], capture_output=True, text=True,
                                 encoding="utf-8", errors="ignore").stdout
            for line in out.splitlines():
                if f":{port} " not in line:
                    continue
                # users:(("python",pid=1234,fd=7)) —— 抠 pid=
                for chunk in line.split("pid=")[1:]:
                    num = chunk.split(",")[0].strip()
                    if num.isdigit():
                        pids.add(int(num))
    except Exception:
        return []
    return sorted(pids)


def find_pids(port: int) -> list[int]:
    if psutil is not None:
        try:
            return _pids_psutil(port)
        except Exception:
            pass  # 权限不足之类的，退回系统工具
    return _pids_netstat(port)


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


def _kill(pid: int) -> None:
    if IS_WIN:
        # taskkill 在中文 Windows 上输出 GBK，别按 UTF-8 解码（否则抛 UnicodeDecodeError）
        subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                       capture_output=True, text=True,
                       encoding="utf-8", errors="ignore")
        return
    # Linux：先礼后兵。uvicorn 收到 SIGTERM 会优雅收尾，给 5 秒，不走再 SIGKILL。
    os.kill(pid, signal.SIGTERM)
    for _ in range(50):
        if not _alive(pid):
            return
        time.sleep(0.1)
    os.kill(pid, signal.SIGKILL)


def _alive(pid: int) -> bool:
    if psutil is not None:
        return psutil.pid_exists(pid)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def stop() -> None:
    port = int(conf().get("port", 8000))
    pids = find_pids(port)
    if not pids:
        print("没有在运行。")
        return
    for pid in pids:
        try:
            _kill(pid)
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

    # 0 和 -1 都表示「不限」，别把 -1 打印成 ¥-1.00
    cost = c.get("monthly_cost")
    cost = 0 if cost is None else float(cost)
    print(f"每月额度  {'不限（按人可在管理页另设）' if cost <= 0 else f'¥{cost:.2f}/人（按估算费用算）'}")
    tok = c.get("monthly_tokens")
    tok = 0 if tok is None else int(tok)
    print(f"月度上限  {'不限' if tok <= 0 else f'{tok:,} tokens'}")
    key = c.get("deepseek_api_key", "")
    print(f"API Key   {key[:6]}…{key[-4:]}" if len(key) > 12 else "API Key   未配置")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    {"start": start, "stop": stop, "status": status}.get(cmd, status)()

"""
管理面板启动器 —— 双击「管理面板.vbs」实际跑的是这个。

做三件事：
  1. 网关没跑就后台拉起来（独立进程，VBS 退出后它继续活着）
  2. 等 /healthz 应答
  3. 用默认浏览器打开带 token 的管理页

出错会弹 Windows 消息框，并把原因写进 logs/launcher.log —— 因为跑起来没有控制台，
不这么处理的话双击没反应，只能靠猜。
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
LOG_DIR = BASE / "logs"
LOG_FILE = LOG_DIR / "launcher.log"
PY = BASE / ".venv" / "Scripts" / "python.exe"


def log(msg: str) -> None:
    try:
        LOG_DIR.mkdir(exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def box(title: str, text: str, icon: int = 0x10) -> None:
    """没有控制台时的报错出口。0x10 = 错误图标，0x40 = 信息。"""
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, icon)
    except Exception:
        print(text)


def health(port: int, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=timeout) as r:
            return getattr(r, "status", r.getcode()) == 200
    except Exception:
        return False


def _proxy_args() -> list:
    """默认不让 uvicorn 相信 X-Forwarded-For：局域网里谁都能伪造这个头。"""
    try:
        conf = json.loads((BASE / "config.json").read_text(encoding="utf-8"))
    except Exception:
        conf = {}
    return ["--proxy-headers"] if conf.get("trust_proxy") else ["--no-proxy-headers"]


PROXY_ARGS = _proxy_args()


def main() -> int:
    if not PY.exists():
        box("实验室 AI 网关", "找不到 .venv\\Scripts\\python.exe\n\n"
            "这个目录还没装好运行环境。请先右键 setup.ps1 → 使用 PowerShell 运行。")
        return 1

    try:
        conf = json.loads((BASE / "config.json").read_text(encoding="utf-8"))
    except Exception as exc:
        log(f"读 config.json 失败: {exc}")
        box("实验室 AI 网关", f"读不了 config.json：\n{exc}")
        return 1

    port = int(conf.get("port", 8800))
    token = conf.get("admin_token", "")
    if not token:
        box("实验室 AI 网关", "config.json 里没有 admin_token，管理页进不去。")
        return 1

    if health(port):
        log(f"网关已在 {port} 上运行，直接开页面")
    else:
        log(f"网关未运行，开始启动（端口 {port}）")
        flags = 0
        if sys.platform == "win32":
            # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP：脱离启动器独立存活，
            # 关掉浏览器、关掉这个脚本都不会把网关带走。
            flags = 0x00000008 | 0x00000200
        try:
            subprocess.Popen(
                [str(PY), "-m", "uvicorn", "app:app", "--host", "0.0.0.0",
                 "--port", str(port), "--log-level", "warning"] + PROXY_ARGS,
                cwd=str(BASE), creationflags=flags,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
            )
        except Exception as exc:
            log(f"启动失败: {exc}")
            box("实验室 AI 网关", f"启动网关失败：\n{exc}")
            return 1

        for _ in range(40):
            time.sleep(0.5)
            if health(port):
                break
        else:
            log("20 秒内没应答")
            box("实验室 AI 网关",
                "网关 20 秒内没起来。\n\n"
                "手动排查：在这个目录打开命令行，运行\n"
                f"  .venv\\Scripts\\python.exe -m uvicorn app:app --port {port}\n\n"
                f"详细日志：{LOG_FILE}")
            return 1
        log("网关已就绪")

    url = f"http://127.0.0.1:{port}/admin?token={token}"
    if "--no-browser" in sys.argv:
        log("已就绪（--no-browser，不打开浏览器）")
        print(url)
        return 0
    log(f"打开 {url.split('?')[0]}")
    webbrowser.open(url)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # 兜底：任何没预料到的异常都别静默退出
        log(f"未捕获异常: {exc!r}")
        box("实验室 AI 网关", f"启动器出错：\n{exc}\n\n日志：{LOG_FILE}")
        sys.exit(1)

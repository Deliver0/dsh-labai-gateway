"""
生成网关图标 + 桌面快捷方式。只用标准库，不依赖 Pillow。

    python tools/make_shortcut.py              # 桌面快捷方式（默认）
    python tools/make_shortcut.py --startup    # 顺便加开机自启（计划任务）
    python tools/make_shortcut.py --remove     # 删掉桌面快捷方式

图标是现画的：深蓝圆角方块 + 三根白色柱条（用量监控的意思），
写进 winhost/assets/gateway.ico，快捷方式指过去。
"""
from __future__ import annotations

import argparse
import struct
import subprocess
import sys
import zlib
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
ASSETS = BASE / "assets"
ICO = ASSETS / "gateway.ico"
VBS = BASE / "管理面板.vbs"
SHORTCUT_NAME = "实验室 AI 网关"


# --------------------------------------------------------------------------
# 手写 PNG / ICO：标准库就够，省得为了一个图标装 Pillow
# --------------------------------------------------------------------------
def _png(size: int, pixels: list[list[tuple[int, int, int, int]]]) -> bytes:
    raw = b"".join(b"\x00" + b"".join(bytes(px) for px in row) for row in pixels)

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _rounded(x: float, y: float, size: float, r: float) -> bool:
    if x < r and y < r:
        return (x - r) ** 2 + (y - r) ** 2 <= r * r
    if x > size - r and y < r:
        return (x - (size - r)) ** 2 + (y - r) ** 2 <= r * r
    if x < r and y > size - r:
        return (x - r) ** 2 + (y - (size - r)) ** 2 <= r * r
    if x > size - r and y > size - r:
        return (x - (size - r)) ** 2 + (y - (size - r)) ** 2 <= r * r
    return True


def draw(size: int) -> bytes:
    """超采样 4 倍再降采样，边缘就不会锯齿。"""
    S = 4
    n = size * S
    acc = [[[0, 0, 0, 0] for _ in range(size)] for _ in range(size)]

    r = n * 0.22
    bar_w = n * 0.115
    gap = n * 0.075
    heights = (0.30, 0.52, 0.40)          # 三根柱子的相对高度
    total_w = 3 * bar_w + 2 * gap
    x0 = (n - total_w) / 2
    base_y = n * 0.76

    for py in range(n):
        for px in range(n):
            if not _rounded(px + 0.5, py + 0.5, n, r):
                continue
            # 竖向渐变：上浅下深，像块屏幕
            t = py / n
            cr = int(31 + (12 - 31) * t)
            cg = int(111 + (52 - 111) * t)
            cb = int(235 + (170 - 235) * t)
            col = (cr, cg, cb, 255)

            for i, h in enumerate(heights):
                bx = x0 + i * (bar_w + gap)
                top = base_y - n * h
                if bx <= px < bx + bar_w and top <= py < base_y:
                    # 柱子用白色，顶端一点点透明做柔和
                    col = (255, 255, 255, 255)
                    break
            cell = acc[py // S][px // S]
            cell[0] += col[0]
            cell[1] += col[1]
            cell[2] += col[2]
            cell[3] += col[3]

    out = []
    div = S * S
    for row in acc:
        out.append([(c[0] // div, c[1] // div, c[2] // div, c[3] // div) for c in row])
    return _png(size, out)


def build_ico(sizes=(16, 24, 32, 48, 64, 128, 256)) -> Path:
    ASSETS.mkdir(exist_ok=True)
    blobs = [(s, draw(s)) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(blobs))
    entries = b""
    offset = 6 + 16 * len(blobs)
    data = b""
    for s, p in blobs:
        w = 0 if s >= 256 else s
        entries += struct.pack("<BBBBHHII", w, w, 0, 0, 1, 32, len(p), offset)
        offset += len(p)
        data += p
    ICO.write_bytes(header + entries + data)
    return ICO


# --------------------------------------------------------------------------
def ps(script: str) -> str:
    r = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise SystemExit((r.stderr or r.stdout or "PowerShell 执行失败").strip())
    return r.stdout.strip()


def desktop_dir() -> Path:
    out = ps('[Environment]::GetFolderPath("Desktop")')
    return Path(out)


def make_shortcut(ico: Path) -> Path:
    """快捷方式直接指 pythonw.exe + launch.py：pythonw 没有控制台窗口，
    比「VBS 套一层」少一个可能出错的环节。"""
    lnk = desktop_dir() / f"{SHORTCUT_NAME}.lnk"
    pyw = BASE / ".venv" / "Scripts" / "pythonw.exe"
    launcher = BASE / "tools" / "launch.py"
    script = (
        "$ws = New-Object -ComObject WScript.Shell;"
        f"$s = $ws.CreateShortcut('{lnk}');"
        f"$s.TargetPath = '{pyw}';"
        f"$s.Arguments = '\"{launcher}\"';"
        f"$s.WorkingDirectory = '{BASE}';"
        f"$s.IconLocation = '{ico},0';"
        "$s.Description = '实验室 AI 网关管理面板（双击打开，自动起服务）';"
        "$s.WindowStyle = 7;"
        "$s.Save()"
    )
    ps(script)
    return lnk


def add_startup() -> str:
    """开机自启：计划任务，登录时后台起网关（不开浏览器）。"""
    py = BASE / ".venv" / "Scripts" / "python.exe"
    task = "LabAIGateway"
    cmd = (f'"{py}" -m uvicorn app:app --host 0.0.0.0 --port 8800 '
           f'--log-level warning --no-proxy-headers')
    ps(f'schtasks /Delete /TN "{task}" /F 2>$null | Out-Null')
    ps(f'schtasks /Create /TN "{task}" /SC ONLOGON /RL HIGHEST /F '
       f'/TR "cmd /c cd /d \"{BASE}\" && {cmd}"')
    return task


def remove_shortcut() -> None:
    lnk = desktop_dir() / f"{SHORTCUT_NAME}.lnk"
    if lnk.exists():
        lnk.unlink()
        print(f"已删除 {lnk}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--startup", action="store_true", help="顺便加开机自启")
    ap.add_argument("--remove", action="store_true", help="删掉桌面快捷方式")
    ap.add_argument("--no-icon", action="store_true", help="不重新画图标")
    a = ap.parse_args()

    if a.remove:
        remove_shortcut()
        return 0

    ico = ICO if (a.no_icon and ICO.exists()) else build_ico()
    print(f"图标：{ico}  ({ico.stat().st_size:,} 字节)")

    lnk = make_shortcut(ico)
    print(f"快捷方式：{lnk}")

    if a.startup:
        name = add_startup()
        print(f"开机自启：已注册计划任务 {name}（登录后自动在后台起网关）")

    print("\n双击桌面上的「实验室 AI 网关」就能打开管理页。")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""
设置 DeepSeek API Key，并立即验证能不能用。

    .venv\\Scripts\\python.exe setkey.py

也可以直接双击 setkey.bat。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONF_PATH = BASE / "config.json"


def main() -> None:
    if not CONF_PATH.exists():
        sys.exit("找不到 config.json，请先运行 install.bat")

    conf = json.loads(CONF_PATH.read_text(encoding="utf-8"))
    old = conf.get("deepseek_api_key", "")

    print()
    print("  粘贴 DeepSeek API Key（platform.deepseek.com -> API keys，sk- 开头）")
    if old:
        print(f"  当前已配置：{old[:6]}…{old[-4:]}")
        print("  直接回车 = 保持不变")
    print()

    try:
        import getpass
        key = getpass.getpass("  API Key: ").strip()
    except Exception:
        key = input("  API Key: ").strip()

    if not key:
        if old:
            print("  保持原值不变。")
            return
        sys.exit("  Key 不能为空。")

    if not key.startswith("sk-"):
        print("  [注意] 这个 Key 不是 sk- 开头，确认一下有没有复制错。")

    conf["deepseek_api_key"] = key
    CONF_PATH.write_text(
        json.dumps(conf, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("  已写入 config.json")

    print()
    print("  正在验证 ...")
    import subprocess
    r = subprocess.run([sys.executable, str(BASE / "check.py")])
    if r.returncode != 0:
        print()
        print("  验证没通过。Key 已经存下来了，但先别发给同学。")
        sys.exit(1)

    print()
    print("  搞定。如果服务正在运行，需要重启一次才会读到新 Key：")
    print("      先运行 stop.bat，再运行 start.bat")


if __name__ == "__main__":
    main()

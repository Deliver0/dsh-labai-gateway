"""
连通性检查：确认 API Key 能用、看余额、并逐个真实调用配置里的模型。

    .venv\\Scripts\\python.exe check.py

setkey.bat 会在写入 Key 后自动调用本脚本。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

BASE = Path(__file__).resolve().parent
CONF = json.loads((BASE / "config.json").read_text(encoding="utf-8"))

key = CONF.get("deepseek_api_key", "")
base = CONF.get("deepseek_base", "https://api.deepseek.com").rstrip("/")

if not key or not key.startswith("sk-"):
    sys.exit("config.json 里的 deepseek_api_key 没填或格式不对")

headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

print(f"  接口地址  {base}")

try:
    with httpx.Client(timeout=40) as c:
        # 余额：Key 有效但没充钱时这里会明确显示
        try:
            rb = c.get(f"{base}/user/balance", headers=headers)
            if rb.status_code == 200:
                infos = rb.json().get("balance_infos") or []
                cny = next((i for i in infos if i.get("currency") == "CNY"), None)
                if cny:
                    print(f"  账户余额  ¥{cny.get('total_balance', '?')}"
                          f"（可用：{cny.get('is_available', rb.json().get('is_available', '?'))}）")
        except httpx.HTTPError:
            pass

        # /models 只作参考：DeepSeek 会兼容 deepseek-chat / deepseek-reasoner 这类旧名，
        # 即使它们没出现在列表里也能正常调用，所以不能拿这个列表判断配置对不对。
        r = c.get(f"{base}/models", headers=headers)
        if r.status_code != 200:
            print(f"  [失败] /models 返回 {r.status_code}: {r.text[:200]}")
            sys.exit(1)
        upstream = [m.get("id") for m in r.json().get("data", [])]
        print(f"  上游模型  {', '.join(upstream) or '(空)'}")

        configured = [m["id"] for m in CONF.get("models", [])] or [
            CONF.get("default_model", "deepseek-chat")
        ]
        all_ok = True
        for model in configured:
            try:
                r2 = c.post(
                    f"{base}/chat/completions",
                    headers=headers,
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": "只回复两个字：正常"}],
                        # 推理模型会先把 token 花在思考上，给太少会返回空内容
                        "max_tokens": 100,
                        "stream": False,
                    },
                )
            except httpx.HTTPError as exc:
                print(f"  [失败] {model} 网络错误：{exc}")
                all_ok = False
                continue
            if r2.status_code != 200:
                print(f"  [失败] {model} 返回 {r2.status_code}: {r2.text[:200]}")
                all_ok = False
                continue
            data = r2.json()
            msg = (data.get("choices") or [{}])[0].get("message") or {}
            text = (msg.get("content") or "").strip()
            usage = data.get("usage") or {}
            real = data.get("model", model)
            if not text:
                print(f"  [失败] {model} 返回了空内容，检查该模型是否正常")
                all_ok = False
            else:
                print(f"  对话测试  OK  {model} → {real}，回复「{text}」，"
                      f"消耗 {usage.get('total_tokens', '?')} tokens")

        # Claude Code 走 Anthropic 兼容层，顺手确认一下
        try:
            ra = c.post(
                f"{base}/anthropic/v1/messages",
                headers={
                    "x-api-key": key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                },
                json={
                    "model": configured[0],
                    "max_tokens": 100,
                    "messages": [{"role": "user", "content": "只回复两个字：正常"}],
                },
            )
            if ra.status_code == 200:
                print("  Claude Code  OK  /anthropic/v1/messages 可用")
            else:
                print(f"  Claude Code  不可用（{ra.status_code}），"
                      "Claude Code 用户会报错，OpenAI 格式不受影响")
        except httpx.HTTPError as exc:
            print(f"  Claude Code  端点连不上：{exc}")

        if not all_ok:
            sys.exit(1)
except httpx.HTTPError as exc:
    print(f"  [失败] 网络错误：{exc}")
    print("         检查这台机器能不能访问 api.deepseek.com")
    sys.exit(1)

print("  检查通过")
print("  如果服务正在运行，需要 stop.bat → start.bat 重启一次才会读到新 Key")

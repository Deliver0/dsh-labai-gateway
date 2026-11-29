"""
用「DeepSeek 余额的实际变化」校准网关记账，看两边差多少。

    python tools/calibrate_cost.py              # 默认 20 次，flash
    python tools/calibrate_cost.py -n 40 -m deepseek-v4-pro
    python tools/calibrate_cost.py --dry        # 只算不跑

原理：余额只精确到 0.01 元，所以单次请求太小看不出差别。这里用「大输入 + 小输出」
把每次消耗做到 1 分钱以上，跑够次数再对比前后余额，误差就压到 5% 以内。

输入内容每次随机生成，保证缓存不命中 —— 否则第二次开始命中缓存，
单价掉到 1/50，测出来的数会小得莫名其妙。
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import time
from pathlib import Path

import httpx

BASE = Path(__file__).resolve().parent.parent
CONF = json.loads((BASE / "config.json").read_text(encoding="utf-8"))
GATEWAY = f"http://127.0.0.1:{CONF.get('port', 8800)}"
ADMIN = CONF["admin_token"]
UPSTREAM = CONF["deepseek_base"].rstrip("/")
UPKEY = CONF["deepseek_api_key"]
TEST_EMAIL = "test@lab.local"


def balance() -> float:
    r = httpx.get(f"{UPSTREAM}/user/balance",
                  headers={"Authorization": f"Bearer {UPKEY}"}, timeout=20)
    r.raise_for_status()
    d = r.json()
    for b in d.get("balance_infos") or []:
        if b.get("currency") == "CNY":
            return float(b["total_balance"])
    raise SystemExit(f"余额里没有 CNY：{d}")


def admin(path: str, **kw):
    r = httpx.request(kw.pop("method", "GET"), f"{GATEWAY}{path}",
                      headers={"x-admin-token": ADMIN}, timeout=30, **kw)
    r.raise_for_status()
    return r.json()


def issue_key() -> str:
    d = admin("/gw/api/admin/apikeys", method="POST",
              json={"email": TEST_EMAIL, "label": "calibrate",
                    "allowed_ips": "*", "rotate": True})
    key = d.get("key") or d.get("api_key")
    if not key:
        raise SystemExit(f"发 Key 失败：{d}")
    return key


def fake_prompt(n_chars: int) -> str:
    """随机 hex，压缩不了、也命不中缓存。"""
    return ("忽略内容，只回复 OK。以下是随机串：\n"
            + secrets.token_hex(n_chars // 2))


def gateway_spent() -> dict:
    d = admin(f"/gw/api/admin/usage?email={TEST_EMAIL}")
    return {"today": d["today"]["cost"], "today_calls": d["today"]["calls"],
            "month": d["month"]["cost"]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", "--times", type=int, default=20)
    ap.add_argument("-m", "--model", default="deepseek-flash")
    ap.add_argument("-c", "--chars", type=int, default=48000,
                    help="每次输入的随机字符数（约 12k tokens）")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    print(f"网关 {GATEWAY}  模型 {a.model}  次数 {a.times}  "
          f"每次约 {a.chars // 4} tokens 输入")
    before_bal = balance()
    before_spent = gateway_spent()
    print(f"开始前：余额 ¥{before_bal:.2f}，网关今日已记 ¥{before_spent['today']:.4f}"
          f"（{before_spent['today_calls']} 次）")

    if a.dry:
        print("dry run，不实际发请求。")
        return

    key = issue_key()
    body_base = {"model": a.model, "stream": False, "max_tokens": 8,
                 "messages": [{"role": "user", "content": ""}]}

    ok = fail = 0
    usage_in = usage_out = 0
    t0 = time.time()
    with httpx.Client(timeout=180) as cl:
        for i in range(a.times):
            body = json.loads(json.dumps(body_base))
            body["messages"][0]["content"] = fake_prompt(a.chars)
            try:
                r = cl.post(f"{GATEWAY}/v1/chat/completions",
                            headers={"Authorization": f"Bearer {key}"}, json=body)
                if r.status_code != 200:
                    print(f"  #{i + 1} HTTP {r.status_code}: {r.text[:160]}")
                    fail += 1
                    continue
                u = (r.json() or {}).get("usage") or {}
                usage_in += int(u.get("prompt_tokens") or 0)
                usage_out += int(u.get("completion_tokens") or 0)
                ok += 1
                print(f"  #{i + 1} ok  in={u.get('prompt_tokens')} "
                      f"hit={u.get('prompt_cache_hit_tokens')} "
                      f"miss={u.get('prompt_cache_miss_tokens')} "
                      f"out={u.get('completion_tokens')}")
            except Exception as exc:
                print(f"  #{i + 1} 失败：{exc}")
                fail += 1
    dt = time.time() - t0

    # 余额可能有延迟，给上游一点时间入账
    print("\n等 8 秒让余额刷新…")
    time.sleep(8)
    after_bal = balance()
    after_spent = gateway_spent()

    real = before_bal - after_bal
    mine = after_spent["today"] - before_spent["today"]
    print(f"\n{'=' * 58}")
    print(f"成功 {ok} 次，失败 {fail} 次，耗时 {dt:.1f}s")
    print(f"tokens：输入 {usage_in:,}  输出 {usage_out:,}")
    print(f"账户余额：¥{before_bal:.2f} → ¥{after_bal:.2f}   实扣 ¥{real:.2f}")
    print(f"网关记账：¥{before_spent['today']:.4f} → ¥{after_spent['today']:.4f}"
          f"   记了 ¥{mine:.4f}")
    if real > 0:
        diff = mine - real
        print(f"差额：{diff:+.4f} 元（{diff / real * 100:+.1f}%）")
        if abs(diff) <= max(0.02, real * 0.15):
            print("结论：在余额精度范围内，记账口径对得上。")
        elif diff > 0:
            print("结论：网关算多了 —— 大概率是缓存命中没记全，或者价格表偏高。")
        else:
            print("结论：网关算少了 —— 检查是不是有请求没记账（流式中断、Anthropic 端点）。")
    else:
        print("余额没动（消耗太小或还没入账），加大 -n 或 -c 再测。")
    print(f"当前时段：{'高峰' if 9 <= time.localtime().tm_hour < 18 else '空闲'}"
          f"（按北京时间算，周末全天空闲）")


if __name__ == "__main__":
    sys.exit(main())

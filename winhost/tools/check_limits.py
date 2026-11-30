# -*- coding: utf-8 -*-
"""额度 -1 语义自检：直接调内部函数，不经过 HTTP，不花钱。

验证「-1 表示不限」在三个地方都成立：
  1. effective_limits()   —— 返回 -1，调用方据此判断
  2. quota_error()        —— 返回 None（不拦），即使本月已花的钱远超任何上限
  3. _portal_usage()      —— remaining / percent 返回 None，前端显示「不限」

用法：
    python tools/check_limits.py

会临时改 test@lab.local 的额度，跑完恢复原值。找不到这个成员就自己挑一个有消费记录的。
"""
from __future__ import annotations

import sqlite3
import sys
import time
from contextlib import closing

sys.path.insert(0, ".")

import app  # noqa: E402

passed = 0
failed = 0


def check(label: str, ok: bool, extra: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS  {label}   {extra}")
    else:
        failed += 1
        print(f"  FAIL  {label}   {extra}")


def set_cost(member_id: str, value) -> None:
    """改库。网关在跑时偶尔会撞上写锁，重试几次再放弃。"""
    last = None
    for _ in range(4):
        try:
            with closing(app.db()) as c:
                c.execute("PRAGMA busy_timeout=5000")
                c.execute("UPDATE members SET monthly_cost = ? WHERE id = ?",
                          (value, member_id))
                c.commit()
            return
        except sqlite3.OperationalError as exc:
            last = exc
            time.sleep(0.6)
    raise last


def main() -> int:
    with closing(app.db()) as c:
        row = c.execute(
            "SELECT id, name, monthly_cost FROM members WHERE email = 'test@lab.local'"
        ).fetchone()
        if row is None:
            row = c.execute(
                "SELECT m.id, m.name, m.monthly_cost FROM members m "
                "JOIN usage u ON u.member_id = m.id GROUP BY m.id "
                "ORDER BY SUM(u.prompt_tokens + u.completion_tokens) DESC LIMIT 1"
            ).fetchone()
        if row is None:
            print("没有可用的成员（需要有消费记录），先跑一次对话再来")
            return 2
        mid, name, original = row["id"], row["name"], row["monthly_cost"]
        spent = app._usage_block(c, mid, app.month_window())["cost"]

    print(f"\n用 {name}（本月已花 ¥{spent:.4f}，原额度 {original}）\n")

    try:
        # ---- -1：不限 ----
        set_cost(mid, -1)
        cap, _ = app.effective_limits(mid)
        check("-1 → effective_limits 返回 -1", cap == -1, f"cap={cap}")
        check("-1 → quota_error 不拦", app.quota_error(mid) is None,
              f"spent={spent:.4f}")
        u = app._portal_usage(mid)
        check("-1 → 门户 monthly_cost = -1", u.get("monthly_cost") == -1,
              f"monthly_cost={u.get('monthly_cost')}")
        check("-1 → 门户 remaining 为空（显示「不限」）", u.get("remaining") is None,
              f"remaining={u.get('remaining')}")
        check("-1 → 门户 percent 为空", u.get("percent") is None,
              f"percent={u.get('percent')}")

        # ---- 0：沿用旧写法，也是不限 ----
        set_cost(mid, 0)
        cap, _ = app.effective_limits(mid)
        check("0 → effective_limits 返回 0", cap == 0, f"cap={cap}")
        check("0 → quota_error 不拦", app.quota_error(mid) is None)
        u = app._portal_usage(mid)
        check("0 → 门户 remaining 为空", u.get("remaining") is None)

        # ---- 真上限：应当拦住 ----
        tiny = round(spent / 2, 2) if spent >= 0.02 else 0.01
        set_cost(mid, tiny)
        cap, _ = app.effective_limits(mid)
        blocked = app.quota_error(mid)
        check("设成已花金额的一半 → 被拦", blocked is not None,
              f"cap=¥{tiny} spent=¥{spent:.4f} msg={(blocked or '')[:24]}")
        u = app._portal_usage(mid)
        check("被拦时 remaining = 0", u.get("remaining") == 0, f"remaining={u.get('remaining')}")
        # percent 不夹到 100 —— 前端自己 Math.min(...,100)。超了就该显示 >100，别悄悄抹平
        check("被拦时 percent >= 100", (u.get("percent") or 0) >= 100,
              f"percent={u.get('percent')}")

        # ---- null：回到 config 默认 ----
        set_cost(mid, None)
        cap, _ = app.effective_limits(mid)
        check("null → 回落到 config 默认",
              cap == float(app.CONF["monthly_cost"]), f"cap={cap}")

    finally:
        set_cost(mid, original)
        print(f"\n  已恢复原额度：{original}")

    print(f"\n=== 结果：{passed} 通过 / {failed} 失败 ===\n")
    return failed


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(1 if main() else 0)

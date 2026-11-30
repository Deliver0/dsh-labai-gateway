# -*- coding: utf-8 -*-
"""端到端验证审批链路；跑完自动清理测试数据，不会留下成员记录。"""
import json
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
BASE = "http://127.0.0.1:8800"
HERE = Path(__file__).resolve().parent
ADMIN = json.loads((HERE / "config.json").read_text(encoding="utf-8"))["admin_token"]
DB = HERE / "data" / "labai.db"
EMAIL = "e2e-selftest@lab.local"
passed = failed = 0


def call(path, method="GET", body=None, key=None, admin=False, device=None):
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = "Bearer " + key
    if admin:
        headers["X-Admin-Token"] = ADMIN
    if device:
        headers["X-LabAI-Device"] = device
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            return e.code, {}


def check(label, ok, extra=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS  {label}   {extra}")
    else:
        failed += 1
        print(f"  FAIL  {label}   {extra}")


def cleanup():
    if not DB.exists():
        return
    con = sqlite3.connect(DB, timeout=10)
    try:
        rows = con.execute("SELECT id FROM members WHERE email = ?", (EMAIL,)).fetchall()
        for (mid,) in rows:
            for tbl in ("api_keys", "invites", "usage", "logins", "devices",
                        "conversations", "api_logs"):
                try:
                    con.execute(f"DELETE FROM {tbl} WHERE member_id = ?", (mid,))
                except sqlite3.Error:
                    pass
            con.execute("DELETE FROM members WHERE id = ?", (mid,))
        con.commit()
    finally:
        con.close()


def main():
    cleanup()
    print("\n=== 审批链路端到端自检 ===\n")

    # 1. 管理员添加成员 -> 默认待审批
    st, d = call("/gw/api/admin/members", "POST",
                 {"name": "端到端自检", "email": EMAIL}, admin=True)
    check("管理员添加成员", st == 200 and d.get("status") == "pending",
          f"status={d.get('status')} http={st}")

    # 2. 给待审批成员签发 Key（用管理页的默认 IP 值 "*"，复现真实操作）
    st, d = call("/gw/api/admin/apikeys", "POST",
                 {"email": EMAIL, "allowed_ips": "*",
                  "label": "e2e", "rotate": True}, admin=True)
    KEY = d.get("api_key", "")
    check("待审批成员也能拿到 Key（管理页默认 *）", st == 200 and KEY.startswith("sk-lab-"),
          f"prefix={d.get('prefix')} http={st}")

    # 3. 审批前：模型列表应被拦
    st, d = call("/v1/models", key=KEY)
    code = (d.get("error") or {}).get("code", "")
    check("审批前 /v1/models 被拦", st in (401, 403) and code == "member_pending",
          f"http={st} code={code}")

    # 4. 同学安装完报到
    st, d = call("/gw/api/claim", "POST", {}, key=KEY,
                 device="win32 E2E-TEST-PC")
    check("同学粘贴 Key 后自动报到", st == 200 and d.get("status") == "pending",
          f"http={st} msg={d.get('message', '')[:28]}")

    # 5. 管理页能看到待审批 + 报到时间和设备
    st, d = call("/gw/api/admin/usage", admin=True)
    s = d.get("summary", {})
    row = next((m for m in d.get("members", []) if m.get("email") == EMAIL), {})
    check("管理页出现待审批申请", s.get("pending_count", 0) >= 1
          and s.get("requested_count", 0) >= 1 and row.get("status") == "pending",
          f"pending={s.get('pending_count')} requested={s.get('requested_count')} "
          f"device={row.get('requested_device')}")

    # 6. 管理员点「通过」
    st, d = call("/gw/api/admin/members/status", "POST",
                 {"email": EMAIL, "status": "active", "reason": ""}, admin=True)
    check("管理员点通过", st == 200 and d.get("status") == "active",
          f"note={d.get('note', '')[:30]}")

    # 7. 审批后：模型列表可用
    st, d = call("/v1/models", key=KEY)
    check("审批后 /v1/models 放行", st == 200 and len(d.get("data", [])) > 0,
          f"http={st} models={len(d.get('data', []))}")

    # 8. 审批后：真实对话（走真实 DeepSeek 经费）
    # max_tokens 别给太小：deepseek-flash 现在会先吐 reasoning_content，
    # 20 个 token 可能全被思考吃掉，content 是空的、finish_reason=length
    st, d = call("/v1/chat/completions", "POST",
                 {"model": "deepseek-chat", "stream": False, "max_tokens": 200,
                  "messages": [{"role": "user", "content": "只回复两个字：正常"}]}, key=KEY)
    reply = ""
    try:
        reply = d["choices"][0]["message"]["content"]
    except Exception:
        pass
    check("审批后真实对话可用", st == 200 and bool(reply),
          f"http={st} reply={reply[:20]!r}")

    # 9. 状态查询返回 active
    st, d = call("/gw/api/claim", key=KEY)
    check("同学侧状态查询显示已通过", st == 200 and d.get("status") == "active",
          f"http={st} status={d.get('status')}")

    # 10. 停用 -> 拦截 -> 恢复 -> 放行
    st, d = call("/gw/api/admin/members/status", "POST",
                 {"email": EMAIL, "status": "disabled", "reason": "e2e"}, admin=True)
    st2, d2 = call("/v1/models", key=KEY)
    code2 = (d2.get("error") or {}).get("code", "")
    check("停用后立即失效", st == 200 and code2 == "member_disabled",
          f"http={st2} code={code2}")
    st3, _ = call("/gw/api/admin/members/status", "POST",
                  {"email": EMAIL, "status": "active", "reason": ""}, admin=True)
    st4, d4 = call("/v1/models", key=KEY)
    check("恢复后原 Key 立即可用", st3 == 200 and st4 == 200,
          f"http={st4}")

    # 11. 用量确实记到这个成员名下
    st, d = call("/gw/api/admin/usage?email=" + EMAIL, admin=True)
    calls = d.get("total", {}).get("calls", 0)
    check("用量能按人查到", st == 200 and calls >= 1,
          f"http={st} total.calls={calls}")

    # 12. 额度 -1 = 不限（语义细节由 tools/check_limits.py 覆盖，这里只验接口放行）
    st, d = call("/gw/api/admin/members/limit", "POST",
                 {"email": EMAIL, "monthly_cost": -1}, admin=True)
    check("-1 被接受，cap 原样返回", st == 200 and d.get("monthly_cap") == -1,
          f"http={st} cap={d.get('monthly_cap')}")
    st, d = call("/gw/api/admin/members/limit", "POST",
                 {"email": EMAIL, "monthly_cost": -2}, admin=True)
    check("-2 被拒绝（只认 -1）", st == 400, f"http={st}")
    call("/gw/api/admin/members/limit", "POST",
         {"email": EMAIL, "monthly_cost": None, "monthly_tokens": None}, admin=True)

    print(f"\n=== 结果：{passed} 通过 / {failed} 失败 ===\n")
    return failed


if __name__ == "__main__":
    try:
        rc = main()
    finally:
        cleanup()
        print("（测试数据已清理，成员列表恢复原样）\n")
    sys.exit(1 if rc else 0)

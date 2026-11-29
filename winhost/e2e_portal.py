# -*- coding: utf-8 -*-
"""端到端验证「学生自助查询门户」；跑完自动清理，不留成员和门户账号。

覆盖：注册校验 → 重复注册 → 密码错误计数与锁定 → 管理员重置 → 重新注册
      → 用量接口字段 → 改密码 → 退出 → 未登录拦截。
"""
import json
import sqlite3
import sys
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
BASE = "http://127.0.0.1:8800"
HERE = Path(__file__).resolve().parent
ADMIN = json.loads((HERE / "config.json").read_text(encoding="utf-8"))["admin_token"]
DB = HERE / "data" / "labai.db"
EMAIL = "e2e-portal@lab.local"
PW = "portal123"
PW2 = "portal456"
passed = failed = 0


def opener():
    """每次新建一个带 cookie 罐的 opener —— 门户用 cookie 认人。"""
    jar = CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar)), jar


def call(path, method="GET", body=None, admin=False, op=None):
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if admin:
        headers["X-Admin-Token"] = ADMIN
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with (op or urllib.request.build_opener()).open(req, timeout=40) as r:
            raw = r.read().decode("utf-8") or "{}"
            return r.status, (json.loads(raw) if raw.strip().startswith(("{", "[")) else {})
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
        row = con.execute("SELECT id FROM members WHERE email = ?", (EMAIL,)).fetchone()
        if row:
            mid = row[0]
            for tbl in ("portal_accounts", "api_keys", "invites", "usage", "logins",
                        "devices", "conversations"):
                try:
                    col = "member_id" if tbl != "conversations" else "member_id"
                    con.execute(f"DELETE FROM {tbl} WHERE {col} = ?", (mid,))
                except sqlite3.Error:
                    pass
            con.execute("DELETE FROM members WHERE id = ?", (mid,))
        con.execute("DELETE FROM applications WHERE email = ?", (EMAIL,))
        con.commit()
    finally:
        con.close()


def main():
    cleanup()
    print("\n[准备：建一个测试成员]")
    st, d = call("/gw/api/admin/members", "POST",
                 {"name": "门户自检", "email": EMAIL}, admin=True)
    check("管理员建成员", st == 200, f"http={st}")
    # 新建的成员默认是 pending，门户只对 active 开放 —— 先按管理页「通过」那一下
    st, d = call("/gw/api/admin/members/status", "POST",
                 {"email": EMAIL, "status": "active"}, admin=True)
    check("成员通过审批（变成 active）", st == 200, f"http={st}")

    print("\n[登录失败要说清是哪一种]")
    # 三种「查不到」以前混成一句话「没有这个账号」，用户只能猜。
    # 现在分开：不在名单 / 没审批 / 只是还没设密码。
    st, d = call("/gw/api/my/login", "POST", {"email": "nobody@nowhere.com", "password": PW})
    check("不在名单 -> 提示不在名单",
          st == 404 and "不在实验室名单" in d.get("detail", ""),
          f"http={st} {d.get('detail', '')}")

    st, d = call("/gw/api/my/login", "POST", {"email": EMAIL, "password": PW})
    check("名单内但没设过密码 -> 提示去注册",
          st == 404 and "还没设过密码" in d.get("detail", ""),
          f"http={st} {d.get('detail', '')}")

    print("\n[管理员直接设密码（没注册也能设）]")
    st, d = call("/gw/api/admin/portal/setpw", "POST",
                 {"email": EMAIL, "password": "admin123"}, admin=True)
    check("管理员给未注册的人设密码", st == 200, f"http={st}")
    opa, _ = opener()
    st, d = call("/gw/api/my/login", "POST", {"email": EMAIL, "password": "admin123"}, op=opa)
    check("学生用这个密码能登录", st == 200, f"http={st}")

    st, d = call("/gw/api/admin/portal/setpw", "POST",
                 {"email": EMAIL, "password": "admin456"}, admin=True)
    check("管理员覆盖密码", st == 200, f"http={st}")
    st, d = call("/gw/api/my/login", "POST", {"email": EMAIL, "password": "admin123"})
    check("旧密码立刻失效", st == 401, f"http={st}")

    st, d = call("/gw/api/admin/portal/setpw", "POST",
                 {"email": "ghost@nowhere.com", "password": "admin123"}, admin=True)
    check("给名单外的人设密码被拒", st == 404, f"http={st}")

    # 清回未注册，后面的注册流程从头走
    call("/gw/api/admin/portal/reset", "POST", {"email": EMAIL}, admin=True)

    print("\n[注册]")
    op, jar = opener()
    st, d = call("/gw/api/my/register", "POST",
                 {"email": "nobody@lab.local", "password": PW}, op=op)
    check("不在名单里的邮箱被拒", st == 404, f"http={st}")

    st, d = call("/gw/api/my/register", "POST", {"email": EMAIL, "password": "123"}, op=op)
    check("密码太短被拒", st == 400, f"http={st}")

    st, d = call("/gw/api/my/register", "POST", {"email": EMAIL.upper(), "password": PW}, op=op)
    check("注册成功（邮箱大小写不敏感）", st == 200, f"http={st} name={d.get('member', {}).get('name')}")
    check("注册后立刻拿到 cookie", any(c.name == "lab_my" for c in jar), f"{len(list(jar))} 个")

    st, d = call("/gw/api/my/register", "POST", {"email": EMAIL, "password": PW}, op=op)
    check("重复注册被拒", st == 409, f"http={st}")

    print("\n[用量接口]")
    st, u = call("/gw/api/my/usage", op=op)
    check("登录后能取用量", st == 200, f"http={st}")
    check("返回本月额度 60", u.get("monthly_cost") == 60.0, f"cap={u.get('monthly_cost')}")
    check("reset_at 是北京时间下月 1 号 00:00",
          str(u.get("reset_at", "")).endswith("+08:00") and "T00:00:00" in str(u.get("reset_at")),
          str(u.get("reset_at")))
    check("带 day_of_month / days_in_month",
          isinstance(u.get("day_of_month"), int) and isinstance(u.get("days_in_month"), int),
          f"{u.get('day_of_month')}/{u.get('days_in_month')}")
    check("daily 是列表、by_model 是列表",
          isinstance(u.get("daily"), list) and isinstance(u.get("by_model"), list),
          f"daily={len(u.get('daily') or [])} models={len(u.get('by_model') or [])}")
    check("没有泄露别人的数据（只有自己的名字）",
          u.get("member", {}).get("email") == EMAIL, str(u.get("member")))

    print("\n[密码错误与锁定]")
    op2, _ = opener()
    for i in range(4):
        st, d = call("/gw/api/my/login", "POST", {"email": EMAIL, "password": "wrong"}, op=op2)
    check("连错 4 次还是 401", st == 401, f"http={st} {d.get('detail', '')}")
    st, d = call("/gw/api/my/login", "POST", {"email": EMAIL, "password": "wrong"}, op=op2)
    check("第 5 次被锁", st == 429, f"http={st} {d.get('detail', '')}")
    st, d = call("/gw/api/my/login", "POST", {"email": EMAIL, "password": PW}, op=op2)
    check("锁定期间正确密码也进不去", st == 429, f"http={st}")

    print("\n[管理员重置]")
    st, d = call("/gw/api/admin/portal", admin=True)
    accs = d.get("accounts") or []
    check("管理页能列出已注册账号", any(a.get("email") == EMAIL for a in accs),
          f"{len(accs)} 条")
    check("能列出还没注册的人", isinstance(d.get("unregistered"), list),
          f"{len(d.get('unregistered') or [])} 人")

    st, d = call("/gw/api/admin/portal/reset", "POST", {"email": EMAIL}, admin=True)
    check("重置成功", st == 200, f"http={st}")

    op3, jar3 = opener()
    st, d = call("/gw/api/my/login", "POST", {"email": EMAIL, "password": PW}, op=op3)
    check("重置后旧密码登录失败（账号已清）", st == 404, f"http={st}")

    st, d = call("/gw/api/my/register", "POST", {"email": EMAIL, "password": PW}, op=op3)
    check("重置后能重新注册", st == 200, f"http={st}")

    print("\n[改密码 / 退出 / 未登录]")
    st, d = call("/gw/api/my/password", "POST", {"old": "nope", "new": PW2}, op=op3)
    check("原密码不对时拒绝", st == 401, f"http={st}")

    st, d = call("/gw/api/my/password", "POST", {"old": PW, "new": PW2}, op=op3)
    check("改密码成功", st == 200, f"http={st}")

    op4, _ = opener()
    st, d = call("/gw/api/my/login", "POST", {"email": EMAIL, "password": PW}, op=op4)
    check("旧密码不能再登录", st == 401, f"http={st}")
    st, d = call("/gw/api/my/login", "POST", {"email": EMAIL, "password": PW2}, op=op4)
    check("新密码能登录", st == 200, f"http={st}")

    st, d = call("/gw/api/my/logout", "POST", op=op4)
    check("退出成功", st == 200, f"http={st}")
    st, d = call("/gw/api/my/usage", op=op4)
    check("退出后取用量 401", st == 401, f"http={st}")

    st, d = call("/gw/api/my/usage")
    check("完全没登录也是 401", st == 401, f"http={st}")

    print("\n[页面]")
    for path in ("/my", "/admin"):
        try:
            with urllib.request.urlopen(BASE + path, timeout=20) as r:
                html = r.read().decode("utf-8")
                check(f"{path} 能打开", r.status == 200 and len(html) > 1000,
                      f"http={r.status} {len(html)} bytes")
        except Exception as e:
            check(f"{path} 能打开", False, str(e))


if __name__ == "__main__":
    try:
        main()
    finally:
        cleanup()
        print(f"\n=== 结果：{passed} 通过 / {failed} 失败 ===")
        print("（测试数据已清理）")
        sys.exit(1 if failed else 0)

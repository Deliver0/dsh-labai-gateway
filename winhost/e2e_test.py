#!/usr/bin/env python3
"""
端到端流程验证：在本地跑通完整链路，不需要外网，不需要 DeepSeek API Key。

模拟步骤：
  1. 生成配置文件（随机密钥，假 API Key）
  2. 启动 uvicorn 服务（后台线程）
  3. 管理员创建成员 → 拿到邀请码
  4. 模拟学生端 enroll（生成本机密钥对 + 签名）
  5. 模拟学生端 challenge → login → 拿到 token
  6. 用 token 访问 /gw/api/me，验证身份
  7. 安全边界测试：
     a) 邀请码重放 → 必须 403
     b) 伪造签名 → 必须 403
     c) 无令牌访问 → 必须 401
     d) 吊销设备后旧令牌 → 必须 401
  8. 管理员查看 report

用法：
  .venv/Scripts/python.exe winhost/e2e_test.py
"""
import base64
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request

# 确保用 venv 的包
HERE = os.path.dirname(os.path.abspath(__file__))
VENV_PY = os.path.join(HERE, "..", ".venv", "Scripts", "python.exe")
if not os.path.exists(VENV_PY):
    VENV_PY = sys.executable  # fallback

import threading
import subprocess

# ---------------------------------------------------------------------------
# 1. 生成配置
# ---------------------------------------------------------------------------
CONF_DIR = os.path.join(HERE, "data")
os.makedirs(CONF_DIR, exist_ok=True)

config = {
    "port": 18099,
    "admin_token": secrets.token_urlsafe(24),
    "jwt_secret": secrets.token_urlsafe(48),
    "deepseek_api_key": "sk-fake-for-testing-only",
    "deepseek_base": "http://127.0.0.1:18099",  # 指向自己，不会真的发请求
    "models": [
        {"id": "deepseek-chat", "name": "DeepSeek Chat"},
    ],
    "default_model": "deepseek-chat",
    "monthly_cost": 60.0,
    "monthly_tokens": 30_000_000,
    "token_ttl_hours": 12,
    "cookie_secure": False,
    "invite_ttl_hours": 24,
    "auto_approve": True,
    "identity_mode": "device",
}

conf_path = os.path.join(HERE, "config.json")
with open(conf_path, "w", encoding="utf-8") as f:
    json.dump(config, f, ensure_ascii=False, indent=2)

print(f"[1/8] 配置已生成 → {conf_path}")
print(f"      admin_token = {config['admin_token'][:12]}...")
print(f"      port = {config['port']}")

# ---------------------------------------------------------------------------
# 2. 启动服务（后台进程）
# ---------------------------------------------------------------------------
SERVER = f"http://127.0.0.1:{config['port']}"
ADMIN = config["admin_token"]

# 先清理可能残留的旧 db
db_path = os.path.join(CONF_DIR, "labai.db")
for suffix in ("", "-wal", "-shm"):
    p = db_path + suffix
    if os.path.exists(p):
        os.remove(p)

print(f"\n[2/8] 启动服务 {SERVER} ...")

proc = subprocess.Popen(
    [VENV_PY, "-m", "uvicorn", "winhost.app:app",
     "--host", "127.0.0.1", "--port", str(config["port"]), "--log-level", "warning"],
    cwd=os.path.join(HERE, ".."),
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)

# 等服务起来
for _ in range(30):
    try:
        req = urllib.request.Request(f"{SERVER}/healthz")
        with urllib.request.urlopen(req, timeout=2) as resp:
            data = json.loads(resp.read())
            if data.get("ok"):
                break
    except Exception:
        time.sleep(0.3)
else:
    stderr = proc.stderr.read().decode(errors="replace")
    stdout = proc.stdout.read().decode(errors="replace")
    print(f"  服务启动失败！")
    print(f"  stderr: {stderr[:500]}")
    print(f"  stdout: {stdout[:500]}")
    proc.kill()
    sys.exit(1)

print(f"  服务已启动 (PID {proc.pid})")


# ---------------------------------------------------------------------------
# HTTP 工具
# ---------------------------------------------------------------------------
def api_call(path: str, payload: dict | None = None, method: str = "POST",
             headers: dict | None = None, expect_error: bool = False) -> tuple[int, dict]:
    url = SERVER + path
    data = json.dumps(payload).encode() if payload else None
    h = {"Accept": "application/json"}
    if data:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read().decode() or "{}")
            return resp.status, body
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            body = json.loads(raw)
        except Exception:
            body = {"raw": raw}
        if not expect_error:
            print(f"  ⚠️  意外的 {e.code}: {body}")
        return e.code, body


# ---------------------------------------------------------------------------
# 3. 创建成员
# ---------------------------------------------------------------------------
print(f"\n[3/8] 创建成员「张三」...")
st, res = api_call("/gw/api/admin/members",
                    {"name": "张三", "email": "zhangsan@lab.edu.cn"},
                    headers={"X-Admin-Token": ADMIN})
assert st == 200, f"创建成员失败: {st} {res}"
invite_code = res["invite_code"]
member_id = res["member_id"]
print(f"  成员 ID: {member_id}")
print(f"  邀请码: {invite_code}")


# ---------------------------------------------------------------------------
# 4. 模拟学生端 enroll
# ---------------------------------------------------------------------------
print(f"\n[4/8] 模拟学生登记设备...")

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
import hashlib, socket, platform, uuid

def fake_fingerprint():
    parts = ["test-machine-guid", socket.gethostname(), platform.system(),
             platform.machine(), str(uuid.getnode())]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]

priv = Ed25519PrivateKey.generate()
pub_bytes = priv.public_key().public_bytes(
    encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
fp = fake_fingerprint()

st, res = api_call("/gw/api/enroll", {
    "code": invite_code,
    "fingerprint": fp,
    "pubkey": base64.b64encode(pub_bytes).decode(),
    "device_name": "TEST-PC (Windows)",
    "os": "Windows 11",
    "win_user": "zhangsan",
})
assert st == 200, f"登记失败: {st} {res}"
device_id = res["device_id"]
print(f"  设备 ID: {device_id}")
print(f"  成员: {res['member']['name']}")
print(f"  状态: {res['status']}")


# ---------------------------------------------------------------------------
# 5. 模拟 challenge → login
# ---------------------------------------------------------------------------
print(f"\n[5/8] 模拟登录流程...")

st, res = api_call("/gw/api/challenge", {"device_id": device_id})
assert st == 200, f"challenge 失败: {st} {res}"
nonce = res["nonce"]
print(f"  nonce: {nonce[:16]}...")

signature = priv.sign(f"{device_id}:{nonce}".encode())
st, res = api_call("/gw/api/login", {
    "device_id": device_id,
    "nonce": nonce,
    "signature": base64.b64encode(signature).decode(),
    "fingerprint": fp,
    "win_user": "zhangsan",
})
assert st == 200, f"login 失败: {st} {res}"
token = res["token"]
print(f"  token: {token[:20]}...")
print(f"  成员: {res['member']['name']}")
print(f"  有效期: {res['expires_in'] // 3600} 小时")


# ---------------------------------------------------------------------------
# 6. 用 token 访问 /gw/api/me
# ---------------------------------------------------------------------------
print(f"\n[6/8] 验证身份...")
st, res = api_call("/gw/api/me", method="GET",
                    headers={"Authorization": f"Bearer {token}"})
assert st == 200, f"me 失败: {st} {res}"
print(f"  当前用户: {res['member']['name']}")
print(f"  设备: {res['device']['name']}")
print(f"  模型: {[m['id'] for m in res['models']]}")


# ---------------------------------------------------------------------------
# 7. 安全边界测试
# ---------------------------------------------------------------------------
print(f"\n[7/8] 安全边界测试...")
passed = 0
failed = 0

def check(name: str, condition: bool, detail: str = ""):
    global passed, failed
    if condition:
        print(f"  ✅ {name}")
        passed += 1
    else:
        print(f"  ❌ {name}  {detail}")
        failed += 1

# a) 邀请码重放（用一个合法的 32 位 hex 指纹，但和之前不同）
evil_fp = hashlib.sha256(b"evil-machine-identity").hexdigest()[:32]
st2, res2 = api_call("/gw/api/enroll", {
    "code": invite_code,
    "fingerprint": evil_fp,
    "pubkey": base64.b64encode(
        Ed25519PrivateKey.generate().public_key().public_bytes(
            encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    ).decode(),
    "device_name": "EVIL-PC",
}, expect_error=True)
check("邀请码重用被拒绝", st2 == 403, f"got {st2}")

# b) 伪造签名
st3, res3 = api_call("/gw/api/challenge", {"device_id": device_id})
bad_nonce = res3["nonce"] if st3 == 200 else ""
if bad_nonce:
    bad_priv = Ed25519PrivateKey.generate()
    bad_sig = bad_priv.sign(f"{device_id}:{bad_nonce}".encode())
    st4, res4 = api_call("/gw/api/login", {
        "device_id": device_id,
        "nonce": bad_nonce,
        "signature": base64.b64encode(bad_sig).decode(),
        "fingerprint": fp,
        "win_user": "zhangsan",
    }, expect_error=True)
    check("伪造签名被拒绝", st4 == 403, f"got {st4}")
else:
    check("伪造签名被拒绝", False, "challenge 失败，无法测试")

# c) 无令牌访问
st5, res5 = api_call("/gw/api/me", method="GET", expect_error=True)
check("无令牌访问被拒绝", st5 == 401, f"got {st5}")

# d) 吊销设备后旧令牌
st6, res6 = api_call("/gw/api/admin/revoke",
                      {"device_id": device_id, "reason": "测试吊销"},
                      headers={"X-Admin-Token": ADMIN})
check("吊销设备成功", st6 == 200, f"got {st6}")

st7, res7 = api_call("/gw/api/me", method="GET",
                      headers={"Authorization": f"Bearer {token}"},
                      expect_error=True)
check("吊销后旧令牌立即失效", st7 == 401, f"got {st7}")


# ---------------------------------------------------------------------------
# 8. 管理员查看 report
# ---------------------------------------------------------------------------
print(f"\n[8/8] 管理员查看全局报告...")
st, res = api_call("/gw/api/admin/report", method="GET",
                    headers={"X-Admin-Token": ADMIN})
assert st == 200, f"report 失败: {st} {res}"
print(f"  成员数: {len(res['members'])}")
for m in res["members"]:
    print(f"    {m['name']}  状态={m['status']}  在用设备={m['active_devices']}  最近登录={m.get('last_login','从未')}")
print(f"  最近登录记录: {len(res['recent_logins'])} 条")
print(f"  本月用量: {res['month_usage']['calls']} 次调用, {res['month_usage']['prompt_tokens']} prompt tokens")


# ---------------------------------------------------------------------------
# 收尾
# ---------------------------------------------------------------------------
print(f"\n{'='*50}")
print(f"结果: {passed} PASS / {failed} FAIL")
print(f"{'='*50}")

proc.terminate()
proc.wait(timeout=5)

# 清理配置文件
if os.path.exists(conf_path):
    os.remove(conf_path)
for suffix in ("", "-wal", "-shm"):
    p = db_path + suffix
    if os.path.exists(p):
        os.remove(p)

if failed > 0:
    sys.exit(1)
else:
    print("\n✅ 全部通过！服务可以投入使用了。")

"""
实验室 AI 助手 —— Windows 单机版（v1）

一个进程搞定全部：
  设备准入（Ed25519 私钥签名） + 聊天界面 + DeepSeek 转发 + 额度 + 日志

为什么不用 Docker / nginx / Open WebUI：
  Windows 上装 Docker Desktop 要开虚拟化、吃内存、还涉及授权问题。
  v1 的目标是"一台实验室电脑，双击就能跑"，所以压成一个 Python 进程。

接口路径和 gateway/main.py 保持一致，所以 client/ds.py 不用改。
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import json
import re
import secrets
import socket
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
DATA.mkdir(exist_ok=True)
DB_PATH = DATA / "labai.db"
CONF_PATH = BASE / "config.json"
STATIC = BASE / "static"

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
DEFAULTS = {
    "port": 8000,
    "admin_token": "",
    "jwt_secret": "",
    "deepseek_api_key": "",
    "deepseek_base": "https://api.deepseek.com",
    "models": [
        {"id": "deepseek-flash", "name": "DeepSeek Flash"},
        {"id": "deepseek-v4-pro", "name": "DeepSeek V4 Pro"},
    ],
    "default_model": "deepseek-flash",
    # 元 / 百万 tokens。官方高峰价、缓存未命中档；网关拿不到缓存命中量，所以估算是偏高的。
    "pricing": {
        "deepseek-flash": {"input": 2.0, "output": 8.0},
        "deepseek-v4-pro": {"input": 9.0, "output": 27.0},
    },
    # 每人每月最多花多少钱（元）。按 pricing 里的单价估算，和页面上显示的「¥」同一套口径。
    # 0 表示不限。原来是「每天几条消息」，后来改成「每天几元」，现在统一按「每月几元」：
    # 一天的花费波动很大，按月算才和「充一次值、用一个月」的实际节奏对得上。
    # 老配置里的 daily_cost 不再读，留着的值不影响这里（见 load_conf 的说明）。
    "monthly_cost": 60.0,
    "monthly_tokens": 30_000_000,
    "token_ttl_hours": 12,
    "cookie_secure": False,
    "invite_ttl_hours": 24,
    "auto_approve": True,
    # 身份模式：
    #   device  = 一台机器绑一个人（一人一台，默认）
    #   winuser = 机器共用，按 Windows 登录账号认人（ToDesk/UU 远程共用机器的场景）
    "identity_mode": "device",
    # 兼容 API（学生在自己工具里填 base_url + key 直接用）
    "api_enabled": True,
    # 为 true 时，API Key 必须带 IP 绑定；没有绑定的 key 一律拒绝
    "api_require_ip": True,
    # 管理接口的 IP 白名单。默认只允许「网关这台机器自己」访问（含 127.0.0.1 和本机网卡地址）。
    # 要在别的电脑上开管理页，把那台机器的 IP 加进来，例如
    #   "admin_allow_ips": ["127.0.0.1", "::1", "10.16.35.7"]
    # 填 "*" 表示不限制 —— 局域网里任何人拿到令牌就能改额度，不建议。
    "admin_allow_ips": ["127.0.0.1", "::1"],
    # 只有把网关架在 nginx / Caddy 后面时才置 true：此时才信任 X-Forwarded-For。
    # 直接暴露在局域网里开着它，别人伪造这个头就能绕开 API Key 的 IP 绑定。
    "trust_proxy": False,
    # 后台多久记一次账户余额快照（分钟）。0 = 关。
    # 没有它的话，只有管理员打开管理页时才会记 —— 夜里没人看，余额掉多少就查不出来。
    "balance_watch_minutes": 10,
}


def load_conf() -> dict:
    if CONF_PATH.exists():
        with open(CONF_PATH, "r", encoding="utf-8") as f:
            conf = json.load(f)
    else:
        conf = {}
    merged = dict(DEFAULTS)
    merged.update(conf)
    # 老配置里只有 daily_cost（元/天）。不能直接 ×30 当成月额度 —— 那会把
    # 「每天 3 元」变成「每月 90 元」，和「每人每月 60」的意图正好相反。
    # 所以只把它当成痕迹：有 daily_cost 而没写 monthly_cost，就按 DEFAULTS 的
    # monthly_cost 走，并记下旧值，启动时打印一行提示。
    global _MIGRATED_FROM_DAILY
    if "monthly_cost" not in conf and "daily_cost" in conf:
        merged["monthly_cost"] = float(DEFAULTS["monthly_cost"])
        _MIGRATED_FROM_DAILY = conf.get("daily_cost")
    merged.pop("daily_cost", None)
    return merged


_MIGRATED_FROM_DAILY = None

CONF = load_conf()

if not CONF["jwt_secret"] or len(CONF["jwt_secret"]) < 32:
    raise SystemExit("config.json 里的 jwt_secret 缺失或太短，请重跑 setup.ps1")
if not CONF["admin_token"] or len(CONF["admin_token"]) < 16:
    raise SystemExit("config.json 里的 admin_token 缺失或太短，请重跑 setup.ps1")

if _MIGRATED_FROM_DAILY is not None:
    _cap = float(CONF["monthly_cost"])
    _cap_txt = "不限" if _cap <= 0 else f"¥{_cap:.2f}"
    print(f"[config] 老的 daily_cost={_MIGRATED_FROM_DAILY} 元/天 已不生效，"
          f"现在按每人每月 {_cap_txt} 算；"
          "需要例外就到管理页「每月额度」按人改。", flush=True)

COOKIE_NAME = "lab_token"
_NONCES: dict[str, tuple[str, float]] = {}
NONCE_TTL = 180

app = FastAPI(title="Lab AI", docs_url=None, redoc_url=None, openapi_url=None)

# ---------------------------------------------------------------------------
# 存储
# ---------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS members (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL,
  win_user TEXT
);
CREATE TABLE IF NOT EXISTS invites (
  code TEXT PRIMARY KEY, member_id TEXT NOT NULL,
  expires_at INTEGER NOT NULL, used_at INTEGER, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
  id TEXT PRIMARY KEY, member_id TEXT NOT NULL, name TEXT NOT NULL, os TEXT,
  fingerprint TEXT NOT NULL, pubkey TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', enrolled_at TEXT NOT NULL,
  approved_at TEXT, last_login_at TEXT, note TEXT
);
CREATE TABLE IF NOT EXISTS logins (
  id INTEGER PRIMARY KEY AUTOINCREMENT, device_id TEXT, member_id TEXT,
  ts TEXT NOT NULL, ip TEXT, ok INTEGER NOT NULL, reason TEXT
);
CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY, member_id TEXT NOT NULL, title TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, cid TEXT NOT NULL,
  role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
  id INTEGER PRIMARY KEY AUTOINCREMENT, member_id TEXT, device_id TEXT,
  ts TEXT NOT NULL, model TEXT, prompt_tokens INTEGER, completion_tokens INTEGER,
  -- 上游 usage 里带 prompt_cache_hit_tokens / prompt_cache_miss_tokens：
  -- 命中部分比未命中便宜 50 倍（flash 0.04 vs 2.0 元/百万），不分开记会严重高估。
  cache_hit_tokens INTEGER DEFAULT 0,
  cache_miss_tokens INTEGER DEFAULT 0,
  -- 1 = 高峰时段调用，0 = 空闲时段（价格差一倍）。记录时算好，事后不用再猜。
  peak INTEGER
);
CREATE TABLE IF NOT EXISTS api_keys (
  id TEXT PRIMARY KEY, member_id TEXT NOT NULL,
  key_hash TEXT NOT NULL UNIQUE, key_prefix TEXT NOT NULL,
  label TEXT, allowed_ips TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT NOT NULL, last_used_at TEXT, note TEXT
);
-- 账户余额快照：用来和网关记账对账。
-- DeepSeek 的余额不是实时刷新的（实测扣费后几分钟内仍是旧值），
-- 所以只能靠「隔一段时间记一次」算区间差值，不能拿单次查询当准数。
CREATE TABLE IF NOT EXISTS balance_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL, balance REAL NOT NULL, source TEXT
);
-- 自助申请：学生双击安装脚本 → 提交姓名邮箱 → 拿到一个申请码 →
-- 管理员在管理页点「通过」→ 脚本凭申请码换 Key。
-- 这样就不用「先查 IP 发管理员、等回 Key、再装」来回两趟。
CREATE TABLE IF NOT EXISTS applications (
  code TEXT PRIMARY KEY,
  name TEXT NOT NULL, email TEXT NOT NULL,
  device TEXT, ip TEXT,
  status TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected
  member_id TEXT, api_key TEXT,             -- 批准后填
  created_at TEXT NOT NULL, decided_at TEXT, note TEXT
);
-- 学生自助查询门户的账号：用登记时的邮箱自助注册、设密码，登录后只看自己的用量。
-- 和 members 一对一，但分开存 —— 门户密码和 DSH 的 Key 完全无关，
-- 删掉这一行不影响他继续用 Key，只是查不了页面。
CREATE TABLE IF NOT EXISTS portal_accounts (
  member_id TEXT PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,          -- 小写，注册时从 members 复制过来
  pw_hash TEXT NOT NULL,               -- pbkdf2_sha256$轮数$salt$hash
  created_at TEXT NOT NULL,
  last_login_at TEXT,
  reg_ip TEXT, last_ip TEXT,
  fail_count INTEGER NOT NULL DEFAULT 0,
  locked_until TEXT                    -- 连续输错 5 次锁 10 分钟
);
CREATE INDEX IF NOT EXISTS idx_conv_member ON conversations(member_id);
CREATE INDEX IF NOT EXISTS idx_msg_cid ON messages(cid);
CREATE INDEX IF NOT EXISTS idx_usage_ts ON usage(ts);
CREATE INDEX IF NOT EXISTS idx_apikey_hash ON api_keys(key_hash);
"""


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


with closing(db()) as _c:
    _c.executescript(SCHEMA)
    _c.commit()


def _migrate() -> None:
    """给已有数据库补字段，避免升级时丢数据。"""
    with closing(db()) as c:
        cols = {r["name"] for r in c.execute("PRAGMA table_info(members)")}
        # 审批流字段：同学装好插件、粘贴 Key 后向网关报到，记录在这儿
        extra = {
            "win_user": "TEXT",
            "requested_at": "TEXT",       # 首次报到（或首次带 Key 请求）的时间
            "requested_ip": "TEXT",
            "requested_device": "TEXT",
            "approved_at": "TEXT",
            "note": "TEXT",              # 管理员备注 / 拒绝原因
            # 单独给这个人设的额度。NULL = 不单独设：
            #   monthly_cost   跟随 config.monthly_cost（每人每月多少元）；0 或 -1 = 不限
            #   monthly_tokens 个人每月 token 上限，NULL / 0 / -1 = 不限
            "monthly_cost": "REAL",
            "monthly_tokens": "INTEGER",
            # 历史遗留，代码里一律不读，只保留列以免动老库：
            #   daily_limit  早期按「每天几条消息」限，单位是条
            #   daily_cost   中期按「每天几元」限，单位是元
            # 从 daily_cost 迁到 monthly_cost 时**不做换算**：10 元/天 × 30 天 = 300 元/月，
            # 和「每人每月 60」的意图相反。统一回落到 config 的默认值，管理员需要的话
            # 在管理页按人改。第一次加 monthly_cost 时顺手把这两列清空。
            "daily_cost": "REAL",
            "daily_limit": "INTEGER",
        }
        changed = False
        for name, typ in extra.items():
            if name not in cols:
                c.execute(f"ALTER TABLE members ADD COLUMN {name} {typ}")
                changed = True
        # 清空历史额度列：只在「这两列确实存在」时做。
        # 全新装的库里 daily_cost / daily_limit 根本不会被创建（不在 SCHEMA 里），
        # 无条件 UPDATE 会报 no such column —— 所以先看 PRAGMA，缺了就跳过。
        have = {r["name"] for r in c.execute("PRAGMA table_info(members)")}
        legacy = [f"{col} = NULL" for col in ("daily_cost", "daily_limit") if col in have]
        if legacy:
            c.execute("UPDATE members SET " + ", ".join(legacy))
        if changed:
            c.commit()

        # usage 表：补缓存命中与峰谷标记，再把历史行回填一遍。
        ucols = {r["name"] for r in c.execute("PRAGMA table_info(usage)")}
        for name, typ in (("cache_hit_tokens", "INTEGER DEFAULT 0"),
                          ("cache_miss_tokens", "INTEGER DEFAULT 0"),
                          ("peak", "INTEGER")):
            if name not in ucols:
                c.execute(f"ALTER TABLE usage ADD COLUMN {name} {typ}")
                changed = True

        # 历史行没有 cache 字段：prompt_tokens 全按「未命中」算（当时确实是这个价），
        # peak 按 ts 反推，这样老的账单不会因为升级而变成另一个数。
        if changed:
            c.commit()
        todo = c.execute(
            "SELECT id, ts, prompt_tokens FROM usage "
            "WHERE peak IS NULL OR cache_miss_tokens IS NULL OR cache_miss_tokens = 0"
        ).fetchall()
        if todo:
            rows = []
            for r in todo:
                try:
                    dt = datetime.fromisoformat(r["ts"])
                except ValueError:
                    dt = bj_now()
                pt = int(r["prompt_tokens"] or 0)
                rows.append((1 if is_peak(dt) else 0, pt, r["id"]))
            c.executemany(
                "UPDATE usage SET peak = ?, cache_miss_tokens = ? WHERE id = ?", rows)
            c.commit()


_migrate_pending = True


# ---------------------------------------------------------------------------
# 时间与计价口径
# ts 一律存 UTC（历史数据不动），但「今天」「本月」「高峰/空闲」全部按北京时间
# （UTC+8）算 —— 否则北京时间 0 点到 8 点之间产生的用量会被算到前一天，
# 「今日花费」跟账户对不上，额度也会提前或延后触发。
# ---------------------------------------------------------------------------
TZ_CN = timezone(timedelta(hours=8))
PEAK_WINDOWS = ((9, 12), (14, 18))     # 北京时间，仅周一至周五


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def bj_now() -> datetime:
    return datetime.now(TZ_CN)


def day_window(d: datetime | None = None) -> tuple[str, str]:
    """北京时间「今天」对应的 UTC 半开区间 [起, 止)，用来查 usage。"""
    start = (d or bj_now()).astimezone(TZ_CN).replace(
        hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    return (start.astimezone(timezone.utc).isoformat(timespec="seconds"),
            end.astimezone(timezone.utc).isoformat(timespec="seconds"))


def month_window(d: datetime | None = None) -> tuple[str, str]:
    """北京时间「本月」对应的 UTC 半开区间。"""
    start = (d or bj_now()).astimezone(TZ_CN).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0)
    end = (start + timedelta(days=32)).replace(day=1)
    return (start.astimezone(timezone.utc).isoformat(timespec="seconds"),
            end.astimezone(timezone.utc).isoformat(timespec="seconds"))


def day_window_ago(n: int) -> tuple[str, str]:
    """n 天前那一天的 UTC 区间（趋势图用）。"""
    return day_window(bj_now() - timedelta(days=n))


def is_peak(dt: datetime | None = None) -> bool:
    """高峰时段：北京时间周一至周五 9:00-12:00、14:00-18:00。

    法定节假日官方也按空闲计价，但脚本判断不了，config.json 里可以用
    `holidays: ["2026-10-01", ...]` 手动补，命中就按空闲算。
    """
    dt = (dt or bj_now()).astimezone(TZ_CN)
    if dt.strftime("%Y-%m-%d") in (CONF.get("holidays") or []):
        return False
    if dt.weekday() >= 5:
        return False
    return any(a <= dt.hour < b for a, b in PEAK_WINDOWS)


def today() -> str:
    """北京时间今天的日期字符串（只用于显示 / 拼标签，不用于查库）。"""
    return bj_now().strftime("%Y-%m-%d")


def this_month() -> str:
    return bj_now().strftime("%Y-%m")


# 迁移要在 is_peak / bj_now 定义之后才能跑（回填 peak 要用到它们）。
_migrate()


def client_ip(request: Request) -> str:
    """请求来源 IP。

    默认**不信任** X-Forwarded-For：这个头谁都能伪造，信了它，
    「API Key 绑 IP」就等于没绑 —— 换台机器加一行头就绕过去了。
    只有确实架在反向代理后面（config.trust_proxy = true）才读它。
    """
    if CONF.get("trust_proxy"):
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else ""


_LAN_CACHE: dict = {"ip": "", "ts": 0.0}
_LAN_TTL = 60.0   # 秒。笔记本换了 WiFi 也能一分钟内跟上。


def lan_ip() -> str:
    """本机在局域网里的地址，用来拼「发给同学的链接」。

    不真的发包：UDP connect 只让系统选一条路由，取出来的就是出口网卡地址。
    拿不到（没插网线、只有回环）就返回空串，调用方自己回落到 location.origin。

    结果缓存 60 秒 —— 管理接口每次请求都要判断「是不是本机」，不缓存的话
    每个请求都开一个 socket。
    """
    now = time.monotonic()
    if _LAN_CACHE["ip"] and now - _LAN_CACHE["ts"] < _LAN_TTL:
        return _LAN_CACHE["ip"]
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
    except OSError:
        ip = ""
    finally:
        s.close()
    if ip:
        _LAN_CACHE["ip"] = ip
        _LAN_CACHE["ts"] = now
    return ip


def log_login(device_id, member_id, request, ok: bool, reason: str = "") -> None:
    try:
        with closing(db()) as c:
            c.execute(
                "INSERT INTO logins(device_id, member_id, ts, ip, ok, reason) VALUES(?,?,?,?,?,?)",
                (device_id, member_id, now_iso(), client_ip(request), int(ok), reason),
            )
            c.commit()
    except sqlite3.Error:
        pass


# ---------------------------------------------------------------------------
# 请求模型
# ---------------------------------------------------------------------------
class EnrollIn(BaseModel):
    code: str
    fingerprint: str
    pubkey: str
    device_name: str = ""
    os: str = ""
    win_user: str = ""


class DeviceIn(BaseModel):
    device_id: str


class LoginIn(BaseModel):
    device_id: str
    nonce: str
    signature: str
    fingerprint: str
    win_user: str = ""


class MemberIn(BaseModel):
    name: str
    email: str
    win_user: str = ""


class RevokeIn(BaseModel):
    device_id: str
    reason: str = ""


class ChatMsg(BaseModel):
    role: str
    content: str


class ChatIn(BaseModel):
    messages: list[ChatMsg]
    model: str | None = None
    conversation_id: str | None = None


# ---------------------------------------------------------------------------
# 身份
# ---------------------------------------------------------------------------
def device_row(device_id: str):
    """只取设备本身，不带成员。成员身份单独解析，因为共享机器上设备和人不是一一对应。"""
    with closing(db()) as c:
        return c.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()


def member_row(member_id: str):
    with closing(db()) as c:
        return c.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()


def current_identity(request: Request):
    """还原 (设备, 成员)，返回一个合并后的 dict —— 保持和旧版同样的键，调用方不用改。

    device 模式：成员由设备归属决定（一人一台）
    winuser 模式：成员由令牌里的 sub 决定（机器共用，按 Windows 账号认人）
    """
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    if not token:
        return None, "no_token"
    try:
        claims = jwt.decode(token, CONF["jwt_secret"], algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        return None, "token_expired"
    except jwt.PyJWTError:
        return None, "token_invalid"

    dev = device_row(claims.get("did", ""))
    if dev is None:
        return None, "device_not_found"
    if dev["status"] != "active":
        return None, f"device_{dev['status']}"

    mem = member_row(claims.get("sub", ""))
    if mem is None:
        return None, "member_not_found"
    if mem["status"] == "pending":
        return None, "member_pending"
    if mem["status"] != "active":
        return None, "member_disabled"

    row = dict(dev)
    row["member_id"] = mem["id"]
    row["member_name"] = mem["name"]
    row["email"] = mem["email"]
    row["member_status"] = mem["status"]
    return row, None


def require_admin(x_admin_token: str = Header(default="")) -> None:
    if not secrets.compare_digest(x_admin_token, CONF["admin_token"]):
        raise HTTPException(status_code=401, detail="管理员令牌无效")


# ---------------------------------------------------------------------------
# 管理接口的两道闸
#
# 1) 来源 IP：默认只放行「网关这台机器自己」。开源之后，任何同学都能看到
#    /gw/api/admin/* 这些路径长什么样，所以不能只靠令牌 —— 令牌一旦被看到
#    （共享屏幕、截图、浏览器历史），人就进去了。默认关在门外，要看就去
#    config.json 里加 IP，这是有意的取舍。
# 2) 令牌错误限流：同一个 IP 10 分钟内错 10 次就停 10 分钟，挡住暴力猜。
#
# 注意：这两道闸都不替代令牌本身 —— 令牌还是 32 位随机串，比对走
# secrets.compare_digest（常数时间，不泄露「前几位对了」这种信息）。
# ---------------------------------------------------------------------------
ADMIN_FAIL_WINDOW = 600      # 秒
ADMIN_FAIL_MAX = 10
_ADMIN_FAILS: dict[str, list[float]] = {}


def _own_ips() -> set[str]:
    """这台机器自己的地址。用 127.0.0.1 或它自己的局域网 IP 打开管理页都算本机。"""
    ips = {"127.0.0.1", "::1"}
    host = lan_ip()
    if host:
        ips.add(host)
    return ips


def admin_ip_ok(ip: str) -> bool:
    if ip in _own_ips():
        return True
    allowed = CONF.get("admin_allow_ips")
    if not allowed:
        return False
    return ip_allowed(ip, allowed)


@app.middleware("http")
async def admin_guard(request: Request, call_next):
    path = request.url.path
    if not path.startswith("/gw/api/admin"):
        return await call_next(request)

    ip = client_ip(request)
    if not admin_ip_ok(ip):
        return JSONResponse(
            status_code=403,
            content={"detail": (
                f"管理接口只允许在网关这台机器上访问（当前来源 {ip}）。"
                "要在别的电脑上管理，把那台机器的 IP 加进 config.json 的 "
                "admin_allow_ips，然后重启网关。")},
        )

    now = time.time()
    fails = [t for t in _ADMIN_FAILS.get(ip, []) if now - t < ADMIN_FAIL_WINDOW]
    # 本机不计数：管理员在自己机器上多敲错几次不该被锁十分钟，
    # 而且能在这台机器上跑代码的人本来就能直接读 config.json。
    if ip not in _own_ips() and len(fails) >= ADMIN_FAIL_MAX:
        wait = int(ADMIN_FAIL_WINDOW - (now - fails[0])) + 1
        return JSONResponse(
            status_code=429,
            content={"detail": f"管理员令牌连续错误太多次，{wait} 秒后再试。"},
        )
    _ADMIN_FAILS[ip] = fails

    resp = await call_next(request)
    if resp.status_code == 401:
        fails.append(now)
        _ADMIN_FAILS[ip] = fails
    return resp


@app.middleware("http")
async def sec_headers(request: Request, call_next):
    """几个便宜的安全头：不给嗅探 MIME、不让被别的站嵌进 iframe、不外传 Referer。

    Referrer 特别说明：管理页的地址里可能带 ?token=…（脚本会立刻 replaceState 抹掉），
    万一没抹干净，no-referrer 也不会把它带到外站去。
    """
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


# ---------------------------------------------------------------------------
# 设备登记 / 登录
# ---------------------------------------------------------------------------
@app.post("/gw/api/enroll")
def enroll(body: EnrollIn, request: Request):
    fp = body.fingerprint.strip().lower()
    if len(fp) != 32 or any(ch not in "0123456789abcdef" for ch in fp):
        raise HTTPException(status_code=400, detail="指纹格式不合法")
    try:
        raw_pub = base64.b64decode(body.pubkey, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="公钥不是合法 base64")
    if len(raw_pub) != 32:
        raise HTTPException(status_code=400, detail="公钥长度不合法")

    now = int(time.time())
    with closing(db()) as c:
        inv = c.execute("SELECT * FROM invites WHERE code = ?", (body.code.strip().upper(),)).fetchone()
        if inv is None:
            raise HTTPException(status_code=403, detail="邀请码无效")
        if inv["used_at"]:
            raise HTTPException(status_code=403, detail="邀请码已被使用")
        if inv["expires_at"] < now:
            raise HTTPException(status_code=403, detail="邀请码已过期")

        member = c.execute("SELECT * FROM members WHERE id = ?", (inv["member_id"],)).fetchone()
        if member is None or member["status"] != "active":
            raise HTTPException(status_code=403, detail="成员状态异常")

        shared = CONF["identity_mode"] == "winuser"

        if shared:
            # 共享机器模式：邀请码的作用是"授权新增一台机器"，设备不归属到个人。
            # 如果该成员登记了 Windows 账号，就要求本机的登录账号与之匹配，防止邀请码转手。
            want = (body.win_user or "").strip().lower()
            expect = (member["win_user"] or "").strip().lower()
            if expect and want != expect:
                raise HTTPException(
                    status_code=403,
                    detail=f"本机的 Windows 账号是 {want or '(未知)'}，与邀请码对应的账号 {expect} 不一致",
                )

        owner = "" if shared else member["id"]

        dup = c.execute(
            "SELECT * FROM devices WHERE fingerprint = ? AND status != 'revoked'", (fp,)
        ).fetchone()
        if dup is not None and not shared and dup["member_id"] != owner:
            raise HTTPException(status_code=403, detail="这台机器已经被别人登记，请让管理员先吊销")
        if dup is not None:
            c.execute(
                "UPDATE devices SET pubkey = ?, name = ?, os = ? WHERE id = ?",
                (body.pubkey, body.device_name[:64], body.os[:32], dup["id"]),
            )
            c.commit()
            log_login(dup["id"], member["id"], request, True, "re-enroll")
            return {
                "device_id": dup["id"], "status": dup["status"],
                "member": {"name": member["name"], "email": member["email"]}, "reused": True,
            }

        device_id = "dev_" + secrets.token_hex(8)
        status = "active" if CONF["auto_approve"] else "pending"
        c.execute(
            "INSERT INTO devices(id, member_id, name, os, fingerprint, pubkey, status, enrolled_at, approved_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (device_id, owner, (body.device_name or "未命名设备")[:64], body.os[:32],
             fp, body.pubkey, status, now_iso(), now_iso() if status == "active" else None),
        )
        c.execute("UPDATE invites SET used_at = ? WHERE code = ?", (now, inv["code"]))
        c.commit()

    log_login(device_id, member["id"], request, True, "enroll")
    return {
        "device_id": device_id, "status": status,
        "member": {"name": member["name"], "email": member["email"]}, "reused": False,
        "identity_mode": CONF["identity_mode"],
    }


@app.post("/gw/api/challenge")
def challenge(body: DeviceIn):
    if device_row(body.device_id) is None:
        raise HTTPException(status_code=404, detail="设备未登记")
    nonce = secrets.token_hex(16)
    _NONCES[nonce] = (body.device_id, time.time() + NONCE_TTL)
    if len(_NONCES) > 2000:
        cutoff = time.time()
        for k in [k for k, v in _NONCES.items() if v[1] < cutoff]:
            _NONCES.pop(k, None)
    return {"nonce": nonce, "expires_in": NONCE_TTL}


@app.post("/gw/api/login")
def login(body: LoginIn, request: Request):
    entry = _NONCES.pop(body.nonce, None)
    if entry is None:
        log_login(body.device_id, None, request, False, "nonce_unknown")
        raise HTTPException(status_code=403, detail="随机数无效或已被使用")
    bound, expire_at = entry
    if bound != body.device_id:
        log_login(body.device_id, None, request, False, "nonce_mismatch")
        raise HTTPException(status_code=403, detail="随机数与设备不匹配")
    if expire_at < time.time():
        log_login(body.device_id, None, request, False, "nonce_expired")
        raise HTTPException(status_code=403, detail="随机数已过期，请重试")

    dev = device_row(body.device_id)
    if dev is None:
        raise HTTPException(status_code=403, detail="设备未登记")
    if dev["status"] != "active":
        log_login(dev["id"], None, request, False, f"device_{dev['status']}")
        raise HTTPException(status_code=403, detail=f"设备状态为 {dev['status']}，无法登录")

    # 谁来用？device 模式看设备归属，winuser 模式看本机 Windows 账号
    if CONF["identity_mode"] == "winuser":
        wu = (body.win_user or "").strip().lower()
        if not wu:
            log_login(dev["id"], None, request, False, "no_win_user")
            raise HTTPException(status_code=403, detail="共享机器模式下必须提供 Windows 账号名，请更新客户端脚本")
        with closing(db()) as c:
            member = c.execute(
                "SELECT * FROM members WHERE lower(win_user) = ?", (wu,)
            ).fetchone()
        if member is None:
            log_login(dev["id"], None, request, False, f"win_user_unknown:{wu}")
            raise HTTPException(status_code=403, detail=f"这个 Windows 账号（{wu}）没有登记，请联系管理员")
    else:
        member = member_row(dev["member_id"])
        if member is None:
            raise HTTPException(status_code=403, detail="设备没有归属人，请重新登记")

    if member["status"] != "active":
        log_login(dev["id"], member["id"], request, False, "member_disabled")
        raise HTTPException(status_code=403, detail="成员已停用")
    if dev["fingerprint"] != body.fingerprint.strip().lower():
        log_login(dev["id"], member["id"], request, False, "fingerprint_mismatch")
        raise HTTPException(status_code=403, detail="设备指纹不匹配，请重新登记本机")

    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(dev["pubkey"]))
        pub.verify(base64.b64decode(body.signature), f"{dev['id']}:{body.nonce}".encode())
    except Exception:
        log_login(dev["id"], member["id"], request, False, "bad_signature")
        raise HTTPException(status_code=403, detail="签名校验失败")

    ttl = int(CONF["token_ttl_hours"]) * 3600
    now_ts = int(time.time())
    token = jwt.encode(
        {"sub": member["id"], "did": dev["id"], "email": member["email"],
         "iat": now_ts, "exp": now_ts + ttl},
        CONF["jwt_secret"], algorithm="HS256",
    )

    with closing(db()) as c:
        c.execute("UPDATE devices SET last_login_at = ? WHERE id = ?", (now_iso(), dev["id"]))
        c.commit()

    log_login(dev["id"], member["id"], request, True, "login")
    return {
        "token": token, "expires_in": ttl,
        "member": {"name": member["name"], "email": member["email"]},
        "device": {"id": dev["id"], "name": dev["name"]},
        "identity_mode": CONF["identity_mode"],
    }


@app.get("/gw/api/me")
def me(request: Request):
    row, reason = current_identity(request)
    if row is None:
        raise HTTPException(status_code=401, detail=reason)
    cost_cap, token_cap = effective_limits(row["member_id"])
    return {
        "member": {"id": row["member_id"], "name": row["member_name"], "email": row["email"]},
        "device": {"id": row["id"], "name": row["name"], "os": row["os"]},
        "models": CONF["models"],
        "default_model": CONF["default_model"],
        "limits": {"monthly_cost": cost_cap, "monthly_tokens": token_cap},
        "identity_mode": CONF["identity_mode"],
    }


# ---------------------------------------------------------------------------
# 学生自助查询门户
#
# 和 DSH 那一套完全分开：这里没有设备令牌、没有 API Key，只有一个邮箱 + 自设密码。
# 登录后只看得到自己的数字（花了多少、还剩多少、什么时候重置），看不到别人，
# 也改不了任何东西 —— 额度还是管理员在管理页调。
#
# 为什么不用「发邮件验证」：实验室没邮件服务，发信也容易进垃圾箱。
# 改成「邮箱必须在 members 表里」+ 管理员能一键重置，出问题两步就能收拾。
# ---------------------------------------------------------------------------
PORTAL_COOKIE = "lab_my"
PORTAL_TTL_DAYS = 30          # 查个用量没必要天天登录
PORTAL_LOCK_FAILS = 5         # 连续错 5 次
PORTAL_LOCK_MINUTES = 10      # 锁 10 分钟


def _portal_secret() -> str:
    """门户令牌用单独派生的密钥。

    这样门户的 cookie 拿去当聊天令牌用不了（那边验的是原始 jwt_secret），
    反过来也不行 —— 两边泄露一个不会连带另一个。
    """
    return CONF["jwt_secret"] + "|portal"


def pw_hash(password: str) -> str:
    """pbkdf2-sha256，标准库实现，不引第三方依赖。

    格式 pbkdf2_sha256$轮数$salt_b64$hash_b64 —— 轮数写进字符串，
    以后想调高成本只影响新密码，老密码照样能验。
    """
    rounds = 260_000
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)
    return "pbkdf2_sha256${}${}${}".format(
        rounds,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(dk).decode("ascii"),
    )


def pw_ok(password: str, stored: str) -> bool:
    try:
        algo, rounds, salt_b64, hash_b64 = (stored or "").split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                 base64.b64decode(salt_b64), int(rounds))
        return secrets.compare_digest(dk, base64.b64decode(hash_b64))
    except Exception:
        return False


def portal_member(request: Request):
    """从门户 cookie 还原成员。失败返回 (None, 原因)。"""
    token = request.cookies.get(PORTAL_COOKIE) or ""
    if not token:
        return None, "no_token"
    try:
        claims = jwt.decode(token, _portal_secret(), algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        return None, "expired"
    except jwt.PyJWTError:
        return None, "invalid"
    if claims.get("scope") != "portal":
        return None, "invalid"
    with closing(db()) as c:
        row = c.execute(
            "SELECT m.id, m.name, m.email, m.status FROM members m "
            "JOIN portal_accounts p ON p.member_id = m.id WHERE m.id = ?",
            (claims.get("sub", ""),),
        ).fetchone()
    if row is None:
        return None, "gone"
    if row["status"] != "active":
        return None, "disabled"
    return row, None


def _portal_set_cookie(member_row, extra: dict | None = None) -> JSONResponse:
    token = jwt.encode(
        {"sub": member_row["id"], "em": member_row["email"], "scope": "portal",
         "exp": datetime.now(timezone.utc) + timedelta(days=PORTAL_TTL_DAYS)},
        _portal_secret(), algorithm="HS256",
    )
    body = {"ok": True,
            "member": {"name": member_row["name"], "email": member_row["email"]}}
    body.update(extra or {})
    resp = JSONResponse(body)
    resp.set_cookie(PORTAL_COOKIE, token, max_age=PORTAL_TTL_DAYS * 86400,
                    httponly=True, secure=bool(CONF["cookie_secure"]),
                    samesite="lax", path="/")
    return resp


def _portal_usage(member_id: str) -> dict:
    """学生能看到的全部数字。口径和 manage 页完全一致（同一个 _usage_block / _cost）。"""
    cost_cap, token_cap = effective_limits(member_id)
    mw = month_window()
    with closing(db()) as c:
        month = _usage_block(c, member_id, mw)
        today_b = _usage_block(c, member_id, day_window())
        total = _usage_block(c, member_id, None)
        rows = c.execute(
            "SELECT date(ts, '+8 hours') AS d, model, peak, COUNT(*) AS calls, "
            "COALESCE(SUM(prompt_tokens),0) AS pin, "
            "COALESCE(SUM(completion_tokens),0) AS pout, "
            "COALESCE(SUM(cache_hit_tokens),0) AS hit, "
            "COALESCE(SUM(cache_miss_tokens),0) AS miss "
            "FROM usage WHERE member_id = ? AND ts >= ? AND ts < ? "
            "GROUP BY d, model, peak", (member_id, *mw),
        ).fetchall()
        recent = c.execute(
            "SELECT ts, model, prompt_tokens, completion_tokens, cache_hit_tokens, peak "
            "FROM usage WHERE member_id = ? ORDER BY id DESC LIMIT 12", (member_id,),
        ).fetchall()

    per_day: dict[str, dict] = {}
    per_model: dict[str, dict] = {}
    for r in rows:
        miss = r["miss"] if r["miss"] else max(r["pin"] - r["hit"], 0)
        cost = _cost(r["pin"], r["pout"], r["model"], hit=r["hit"], miss=miss,
                     peak=bool(r["peak"]) if r["peak"] is not None else None)
        slot = per_day.setdefault(r["d"], {"date": r["d"], "cost": 0.0,
                                           "tokens": 0, "calls": 0})
        slot["cost"] += cost
        slot["tokens"] += r["pin"] + r["pout"]
        slot["calls"] += r["calls"]
        mm = per_model.setdefault(r["model"] or "", {"model": r["model"], "calls": 0,
                                                     "tokens": 0, "cost": 0.0})
        mm["calls"] += r["calls"]
        mm["tokens"] += r["pin"] + r["pout"]
        mm["cost"] += cost

    now = bj_now()
    first = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    nxt = (first + timedelta(days=32)).replace(day=1)
    days_in_month = (nxt - timedelta(days=1)).day

    spent = month["cost"]
    return {
        "member_id": member_id,
        "monthly_cost": cost_cap,
        "monthly_tokens": token_cap,
        "spent": spent,
        "remaining": round(max(cost_cap - spent, 0), 4) if cost_cap > 0 else None,
        "percent": round(spent / cost_cap * 100, 1) if cost_cap > 0 else None,
        "today": today_b,
        "month": month,
        "total": total,
        "daily": [dict(v, cost=round(v["cost"], 4))
                  for v in sorted(per_day.values(), key=lambda x: x["date"])],
        "by_model": [dict(v, cost=round(v["cost"], 4))
                     for v in sorted(per_model.values(), key=lambda x: -x["cost"])],
        "recent": [{
            "ts": r["ts"], "model": r["model"],
            "total_tokens": (r["prompt_tokens"] or 0) + (r["completion_tokens"] or 0),
            "cache_hit_tokens": r["cache_hit_tokens"] or 0,
            "peak": bool(r["peak"]),
        } for r in recent],
        # 「什么时候刷新」：北京时间下月 1 号 0 点。前端拿这个算倒计时。
        "reset_at": nxt.isoformat(timespec="seconds"),
        "reset_label": nxt.strftime("%Y-%m-%d 00:00"),
        "month_key": now.strftime("%Y-%m"),
        "day_of_month": now.day,
        "days_in_month": days_in_month,
        "peak_now": is_peak(),
        "peak_windows": [f"{a}:00-{b}:00" for a, b in PEAK_WINDOWS],
        "as_of": now.isoformat(timespec="seconds"),
    }


class PortalRegisterIn(BaseModel):
    email: str
    password: str


class PortalLoginIn(BaseModel):
    email: str
    password: str


class PortalPwIn(BaseModel):
    old: str
    new: str


class PortalEmailIn(BaseModel):
    email: str


EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def _check_pw(pw: str) -> str:
    pw = pw or ""
    if len(pw) < 6:
        raise HTTPException(status_code=400, detail="密码至少 6 位")
    if len(pw) > 128:
        raise HTTPException(status_code=400, detail="密码太长了，128 位以内")
    return pw


@app.post("/gw/api/my/register")
def portal_register(body: PortalRegisterIn, request: Request):
    """用登记时的邮箱自助开通门户账号。注册成功直接登录，不用再输一遍。"""
    email = (body.email or "").strip().lower()
    pw = _check_pw(body.password)
    if not EMAIL_RE.fullmatch(email):
        raise HTTPException(status_code=400, detail="邮箱格式不对")
    ip = client_ip(request)
    with closing(db()) as c:
        m = c.execute("SELECT id, name, email, status FROM members WHERE lower(email) = ?",
                      (email,)).fetchone()
        if m is None:
            raise HTTPException(
                status_code=404,
                detail="这个邮箱不在实验室名单里。请用当时登记的那个邮箱；"
                       "如果确认没写错，让管理员在管理页把你加进去。")
        if m["status"] != "active":
            raise HTTPException(status_code=403,
                                detail="这个账号还没通过审批或被停用了，先找管理员。")
        dup = c.execute("SELECT 1 FROM portal_accounts WHERE member_id = ?",
                        (m["id"],)).fetchone()
        if dup is not None:
            raise HTTPException(status_code=409,
                                detail="这个邮箱已经注册过了，直接登录就行。忘了密码让管理员重置。")
        now = now_iso()
        c.execute(
            "INSERT INTO portal_accounts(member_id, email, pw_hash, created_at, "
            "last_login_at, reg_ip, last_ip, fail_count) VALUES(?,?,?,?,?,?,?,0)",
            (m["id"], email, pw_hash(pw), now, now, ip, ip),
        )
        c.commit()
    return _portal_set_cookie(m)


@app.post("/gw/api/my/login")
def portal_login(body: PortalLoginIn, request: Request):
    email = (body.email or "").strip().lower()
    ip = client_ip(request)
    with closing(db()) as c:
        acc = c.execute("SELECT * FROM portal_accounts WHERE email = ?", (email,)).fetchone()
        if acc is None:
            # 「查不到账号」有三种完全不同的原因，混在一句话里，用户只能猜。
            # 分开说：不在名单 / 没审批 / 只是还没设密码（点「首次注册」就好）。
            known = c.execute("SELECT status FROM members WHERE lower(email) = ?",
                              (email,)).fetchone()
            if known is None:
                raise HTTPException(
                    status_code=404,
                    detail="这个邮箱不在实验室名单里。请用当时登记的那个邮箱；"
                           "确认没写错就找管理员把你加进去。")
            if known["status"] != "active":
                raise HTTPException(status_code=403,
                                    detail="这个账号还没通过审批或被停用了，先找管理员。")
            raise HTTPException(
                status_code=404,
                detail="这个邮箱还没设过密码。用同一个邮箱先注册一次，设个密码就能进。")
        if acc["locked_until"] and acc["locked_until"] > now_iso():
            try:
                until = datetime.fromisoformat(acc["locked_until"]).astimezone(TZ_CN)
                until_txt = until.strftime("%H:%M")
            except ValueError:
                until_txt = PORTAL_LOCK_MINUTES + " 分钟后"
            raise HTTPException(
                status_code=429,
                detail=f"密码错了太多次，先锁一会儿，{until_txt} 之后再试。"
                       "忘了密码可以让管理员在管理面板点一下重置。")
        if not pw_ok(body.password or "", acc["pw_hash"]):
            fails = int(acc["fail_count"] or 0) + 1
            until = None
            if fails >= PORTAL_LOCK_FAILS:
                until = (datetime.now(timezone.utc)
                         + timedelta(minutes=PORTAL_LOCK_MINUTES)).isoformat(timespec="seconds")
            c.execute(
                "UPDATE portal_accounts SET fail_count = ?, locked_until = ?, last_ip = ? "
                "WHERE member_id = ?",
                (0 if until else fails, until, ip, acc["member_id"]),
            )
            c.commit()
            if until:
                raise HTTPException(status_code=429,
                                    detail=f"密码错了 {fails} 次，锁 {PORTAL_LOCK_MINUTES} 分钟。")
            raise HTTPException(status_code=401,
                                detail=f"密码不对（还能试 {PORTAL_LOCK_FAILS - fails} 次）")
        m = c.execute("SELECT id, name, email, status FROM members WHERE id = ?",
                      (acc["member_id"],)).fetchone()
        c.execute(
            "UPDATE portal_accounts SET fail_count = 0, locked_until = NULL, "
            "last_login_at = ?, last_ip = ? WHERE member_id = ?",
            (now_iso(), ip, acc["member_id"]),
        )
        c.commit()
    if m is None:
        raise HTTPException(status_code=404, detail="账号不存在了，联系管理员。")
    if m["status"] != "active":
        raise HTTPException(status_code=403, detail="这个账号被停用了，联系管理员。")
    return _portal_set_cookie(m)


@app.post("/gw/api/my/logout")
def portal_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(PORTAL_COOKIE, path="/")
    return resp


@app.get("/gw/api/my/usage")
def portal_usage(request: Request):
    row, reason = portal_member(request)
    if row is None:
        raise HTTPException(status_code=401, detail=reason)
    data = _portal_usage(row["id"])
    data["member"] = {"name": row["name"], "email": row["email"]}
    return data


@app.post("/gw/api/my/password")
def portal_password(body: PortalPwIn, request: Request):
    row, reason = portal_member(request)
    if row is None:
        raise HTTPException(status_code=401, detail=reason)
    new = _check_pw(body.new)
    with closing(db()) as c:
        acc = c.execute("SELECT pw_hash FROM portal_accounts WHERE member_id = ?",
                        (row["id"],)).fetchone()
        if acc is None or not pw_ok(body.old or "", acc["pw_hash"]):
            raise HTTPException(status_code=401, detail="原密码不对")
        c.execute("UPDATE portal_accounts SET pw_hash = ? WHERE member_id = ?",
                  (pw_hash(new), row["id"]))
        c.commit()
    return {"ok": True, "note": "密码已更新，下次用新密码登录"}


# ---- 管理员侧：看谁注册了、重置密码 ----------------------------------------
@app.get("/gw/api/admin/portal")
def admin_portal(x_admin_token: str = Header(default="")):
    require_admin(x_admin_token)
    with closing(db()) as c:
        accounts = c.execute(
            "SELECT p.email, p.created_at, p.last_login_at, p.reg_ip, p.last_ip, "
            "m.name, m.id AS member_id, m.status "
            "FROM portal_accounts p LEFT JOIN members m ON m.id = p.member_id "
            "ORDER BY p.created_at DESC").fetchall()
        missing = c.execute(
            "SELECT id, name, email FROM members WHERE status = 'active' "
            "AND id NOT IN (SELECT member_id FROM portal_accounts) ORDER BY name").fetchall()
        total = c.execute("SELECT COUNT(*) FROM members WHERE status = 'active'").fetchone()[0]
    host = lan_ip()
    return {
        "accounts": [dict(r) for r in accounts],
        "unregistered": [dict(r) for r in missing],
        "active_count": total,
        "portal_path": "/my",
        # 管理员在自己机器上打开的是 127.0.0.1，直接把这个地址发给同学是打不开的，
        # 所以另给一个局域网地址（管理员页优先用它）。
        "portal_url": f"http://{host}:{CONF['port']}/my" if host else "",
    }


@app.post("/gw/api/admin/portal/reset")
def admin_portal_reset(body: PortalEmailIn, x_admin_token: str = Header(default="")):
    """清掉门户密码，让本人用同一个邮箱重新注册。不影响他继续用 DSH。"""
    require_admin(x_admin_token)
    email = (body.email or "").strip().lower()
    with closing(db()) as c:
        acc = c.execute("SELECT member_id FROM portal_accounts WHERE email = ?",
                        (email,)).fetchone()
        if acc is None:
            raise HTTPException(status_code=404, detail="这个邮箱还没注册门户")
        c.execute("DELETE FROM portal_accounts WHERE member_id = ?", (acc["member_id"],))
        c.commit()
    return {"ok": True, "email": email,
            "note": "已清掉密码，让本人用同一个邮箱重新注册即可。他的 DSH 不受影响。"}


@app.post("/gw/api/admin/portal/setpw")
def admin_portal_setpw(body: PortalRegisterIn, x_admin_token: str = Header(default="")):
    """管理员直接给某个邮箱设门户密码：没账号就建，有就覆盖。

    用途：本人自己注册总是不成功、或者忘了密码又等不及的时候，
    管理员在管理页设一个临时密码发过去，让他登录后自己改。
    只管「看用量」这个页面，不碰 DSH 的 Key。
    """
    require_admin(x_admin_token)
    email = (body.email or "").strip().lower()
    pw = _check_pw(body.password)
    with closing(db()) as c:
        m = c.execute("SELECT id, name, email, status FROM members WHERE lower(email) = ?",
                      (email,)).fetchone()
        if m is None:
            raise HTTPException(status_code=404, detail="这个邮箱不在成员名单里")
        if m["status"] != "active":
            raise HTTPException(status_code=403,
                                detail="这个成员还不是 active，先在成员管理里通过审批")
        now = now_iso()
        acc = c.execute("SELECT member_id FROM portal_accounts WHERE member_id = ?",
                        (m["id"],)).fetchone()
        if acc is None:
            c.execute(
                "INSERT INTO portal_accounts(member_id, email, pw_hash, created_at, "
                "last_login_at, reg_ip, last_ip, fail_count, locked_until) "
                "VALUES(?,?,?,?,?,?,?,0,NULL)",
                (m["id"], email, pw_hash(pw), now, now, "admin", "admin"),
            )
        else:
            c.execute(
                "UPDATE portal_accounts SET pw_hash = ?, fail_count = 0, "
                "locked_until = NULL, last_ip = ? WHERE member_id = ?",
                (pw_hash(pw), "admin", m["id"]),
            )
        c.commit()
    return {"ok": True, "email": email,
            "note": "密码已设好。让他用这个密码登录，进去后自己改。"}


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------
@app.get("/gw/enter")
def enter(t: str):
    try:
        jwt.decode(t, CONF["jwt_secret"], algorithms=["HS256"])
    except jwt.PyJWTError:
        return RedirectResponse("/login?e=token", status_code=302)
    resp = RedirectResponse("/", status_code=302)
    resp.set_cookie(
        COOKIE_NAME, t, max_age=int(CONF["token_ttl_hours"]) * 3600,
        httponly=True, secure=bool(CONF["cookie_secure"]), samesite="lax", path="/",
    )
    return resp


@app.get("/gw/logout")
def logout():
    resp = RedirectResponse("/login", status_code=302)
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>
*{{box-sizing:border-box}}
body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:#F7F7F5;font-family:-apple-system,"Segoe UI","PingFang SC",sans-serif;color:#2C2C2A}}
.card{{max-width:560px;padding:40px;background:#fff;border:1px solid rgba(0,0,0,.12);border-radius:12px}}
h1{{font-size:18px;font-weight:500;margin:0 0 14px}}
p{{font-size:14px;line-height:1.75;color:#5F5E5A;margin:0 0 12px}}
code{{background:#F1EFE8;padding:2px 6px;border-radius:4px;font-size:13px;
font-family:ui-monospace,Consolas,monospace}}
.err{{color:#A32D2D}}
</style></head><body><div class="card">{body}</div></body></html>"""


@app.get("/login", response_class=HTMLResponse)
def login_page(e: str = ""):
    hint = ""
    if e:
        if e.startswith("device") or e == "member_disabled":
            hint = "设备已被停用或吊销，请联系管理员。"
        else:
            hint = "登录状态无效或已过期，请重新运行登录命令。"
    body = "<h1>这台设备还没有登记</h1>"
    if hint:
        body += f'<p class="err">{hint}</p>'
    body += (
        "<p>请在你自己的电脑上打开终端（PowerShell），运行：</p>"
        "<p><code>python ds.py login</code></p>"
        "<p>会自动验证并跳转回来，不用记密码。</p>"
        "<p>如果提示设备未登记，先向管理员要一个邀请码：</p>"
        "<p><code>python ds.py enroll --code XXXX-XXXX</code></p>"
        "<p style='margin-top:22px;font-size:13px;color:#888780'>"
        f"登录状态 {CONF['token_ttl_hours']} 小时有效，过期后重新运行即可。</p>"
    )
    return PAGE.format(title="需要登记设备", body=body)


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    row, reason = current_identity(request)
    if row is None:
        return RedirectResponse(f"/login?e={reason}", status_code=302)
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(html)


@app.get("/my", response_class=HTMLResponse)
def my_page():
    """学生自助查询页。不登录也能打开 —— 页面自己弹登录/注册框。

    不做服务端重定向，是因为这个地址要能直接发到群里：
    同学点开先看到「用登记邮箱登录」，比看到一个 401 好懂。
    """
    return HTMLResponse((STATIC / "my.html").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 会话
# ---------------------------------------------------------------------------
@app.get("/gw/api/conversations")
def list_conversations(request: Request):
    row, reason = current_identity(request)
    if row is None:
        raise HTTPException(status_code=401, detail=reason)
    with closing(db()) as c:
        rows = c.execute(
            "SELECT id, title, updated_at FROM conversations WHERE member_id = ? "
            "ORDER BY updated_at DESC LIMIT 100", (row["member_id"],),
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@app.get("/gw/api/conversations/{cid}")
def get_conversation(cid: str, request: Request):
    row, reason = current_identity(request)
    if row is None:
        raise HTTPException(status_code=401, detail=reason)
    with closing(db()) as c:
        conv = c.execute(
            "SELECT * FROM conversations WHERE id = ? AND member_id = ?", (cid, row["member_id"])
        ).fetchone()
        if conv is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        msgs = c.execute(
            "SELECT role, content, created_at FROM messages WHERE cid = ? ORDER BY id", (cid,)
        ).fetchall()
    return {"id": cid, "title": conv["title"], "messages": [dict(m) for m in msgs]}


@app.delete("/gw/api/conversations/{cid}")
def del_conversation(cid: str, request: Request):
    row, reason = current_identity(request)
    if row is None:
        raise HTTPException(status_code=401, detail=reason)
    with closing(db()) as c:
        c.execute("DELETE FROM conversations WHERE id = ? AND member_id = ?", (cid, row["member_id"]))
        c.execute("DELETE FROM messages WHERE cid = ?", (cid,))
        c.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# 聊天（流式转发）
# ---------------------------------------------------------------------------
def effective_limits(member_id: str) -> tuple[float, int]:
    """这个人实际生效的额度，返回 (每月最多花多少元, 每月多少 tokens)。

    「不限」的写法：0 或 -1（-1 是管理页更直观的写法，两个都认）。
    优先用 members 表里单独设的值，没设就回落到 config.json：
      monthly_cost   没设 → config.monthly_cost（每人每月多少元）
      monthly_tokens 没设 → 0（个人不限，只受全组总上限约束）
    """
    with closing(db()) as c:
        row = c.execute(
            "SELECT monthly_cost, monthly_tokens FROM members WHERE id = ?", (member_id,)
        ).fetchone()
    cost = row["monthly_cost"] if row is not None else None
    monthly = row["monthly_tokens"] if row is not None else None
    return (
        float(CONF["monthly_cost"]) if cost is None else float(cost),
        0 if monthly is None else int(monthly),
    )


def quota_error(member_id: str) -> str | None:
    """额度用完了就返回一句给人看的话，够用就返回 None。

    每次请求都现查库，所以管理员在管理页改完上限立刻生效，不用重启。
    """
    cost_cap, member_token_cap = effective_limits(member_id)
    with closing(db()) as c:
        # 只有 >0 才是真上限；0 和 -1 都表示不限，直接跳过这一档
        if cost_cap > 0:
            # 本月花了多少钱：复用表格那套按模型分别计价的算法，口径和页面上完全一致
            spent = _usage_block(c, member_id, month_window())["cost"]
            if spent >= cost_cap:
                return (f"你本月的额度用完了（每月 ¥{cost_cap:.2f}，本月已花 ¥{spent:.2f}）。"
                        "下个月再来，或让管理员在管理页把你这条额度调高。")

        if member_token_cap > 0:
            mine = c.execute(
                "SELECT COALESCE(SUM(prompt_tokens + completion_tokens), 0) FROM usage "
                "WHERE member_id = ? AND ts >= ? AND ts < ?", (member_id, *month_window()),
            ).fetchone()[0]
            if mine >= member_token_cap:
                return (f"你本月的额度用完了（{member_token_cap:,} tokens/月）。"
                        "请联系管理员调整上限。")

        # 全组兜底上限默认关掉（monthly_tokens = 0）：额度只按「每人每月多少钱」算，
        # 一个人花超了拦他一个，不该因为他把全组一起停了。想要兜底就填个数。
        group_cap = int(CONF.get("monthly_tokens") or 0)
        if group_cap > 0:
            month_tokens = c.execute(
                "SELECT COALESCE(SUM(prompt_tokens + completion_tokens), 0) FROM usage "
                "WHERE ts >= ? AND ts < ?", month_window(),
            ).fetchone()[0]
            if month_tokens >= group_cap:
                return "全组本月的总用量已达上限，请联系管理员。"
    return None


@app.post("/gw/api/chat")
async def chat(body: ChatIn, request: Request):
    row, reason = current_identity(request)
    if row is None:
        raise HTTPException(status_code=401, detail=reason)

    blocked = quota_error(row["member_id"])
    if blocked:
        raise HTTPException(status_code=429, detail=blocked)

    if not body.messages:
        raise HTTPException(status_code=400, detail="消息为空")
    if len(body.messages) > 60:
        body.messages = body.messages[-60:]

    model = body.model or CONF["default_model"]
    allowed = {m["id"] for m in CONF["models"]}
    if model not in allowed:
        model = CONF["default_model"]

    payload_messages = [
        {"role": m.role, "content": m.content[:32000]}
        for m in body.messages if m.role in ("user", "assistant")
    ]
    if not payload_messages:
        raise HTTPException(status_code=400, detail="消息为空")

    # 会话落库：没有就新建，标题取第一句话
    cid = body.conversation_id
    with closing(db()) as c:
        if cid:
            owned = c.execute(
                "SELECT id FROM conversations WHERE id = ? AND member_id = ?",
                (cid, row["member_id"]),
            ).fetchone()
            if owned is None:
                cid = None
        if not cid:
            cid = "c_" + secrets.token_hex(8)
            title = (payload_messages[-1]["content"][:24] or "新对话").replace("\n", " ")
            c.execute(
                "INSERT INTO conversations(id, member_id, title, created_at, updated_at) VALUES(?,?,?,?,?)",
                (cid, row["member_id"], title, now_iso(), now_iso()),
            )
        else:
            c.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now_iso(), cid))
        c.commit()

    last = payload_messages[-1]
    with closing(db()) as c:
        c.execute(
            "INSERT INTO messages(cid, role, content, created_at) VALUES(?,?,?,?)",
            (cid, "user", last["content"], now_iso()),
        )
        c.commit()

    api_key = CONF["deepseek_api_key"]
    base = CONF["deepseek_base"].rstrip("/")

    async def event_stream():
        yield f"data: {json.dumps({'cid': cid})}\n\n".encode()

        collected: list[str] = []
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "hit": 0, "miss": None}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=20.0)) as client:
                async with client.stream(
                    "POST", f"{base}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={
                        "model": model,
                        "messages": payload_messages,
                        "stream": True,
                        "stream_options": {"include_usage": True},
                    },
                ) as resp:
                    if resp.status_code != 200:
                        raw = (await resp.aread()).decode(errors="replace")[:300]
                        yield f"data: {json.dumps({'error': f'上游返回 {resp.status_code}: {raw}'})}\n\n".encode()
                        return

                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        chunk = line[5:].strip()
                        if chunk == "[DONE]":
                            break
                        try:
                            obj = json.loads(chunk)
                        except json.JSONDecodeError:
                            continue
                        if obj.get("usage"):
                            u = obj["usage"]
                            usage["prompt_tokens"] = u.get("prompt_tokens", 0) or 0
                            usage["completion_tokens"] = u.get("completion_tokens", 0) or 0
                            usage["hit"] = u.get("prompt_cache_hit_tokens", 0) or 0
                            usage["miss"] = u.get("prompt_cache_miss_tokens")
                        choices = obj.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        piece = delta.get("content")
                        if piece:
                            collected.append(piece)
                            yield f"data: {json.dumps({'delta': piece})}\n\n".encode()

            yield b"data: [DONE]\n\n"

        except httpx.HTTPError as exc:
            yield f"data: {json.dumps({'error': f'网络错误: {exc}'})}\n\n".encode()
        finally:
            # 记账放 finally：同学中途关页面、点「停止」、切走标签页，生成器会被
            # 取消（GeneratorExit），根本走不到正常出口。可上游那边已经按 token
            # 扣过钱了 —— 不记这一笔，账就少一块，额度也就永远拦不住人。
            # 全 0 的不写：上游没来得及发 usage 就被切断，写一条 0 只会污染统计。
            pt = int(usage["prompt_tokens"] or 0)
            ct = int(usage["completion_tokens"] or 0)
            if pt or ct:
                hit = int(usage["hit"] or 0)
                miss = usage["miss"]
                miss = pt - hit if miss is None else int(miss)
                try:
                    with closing(db()) as c:
                        answer = "".join(collected)
                        if answer:
                            c.execute(
                                "INSERT INTO messages(cid, role, content, created_at) "
                                "VALUES(?,?,?,?)",
                                (cid, "assistant", answer, now_iso()),
                            )
                        c.execute(
                            "INSERT INTO usage(member_id, device_id, ts, model, prompt_tokens, "
                            "completion_tokens, cache_hit_tokens, cache_miss_tokens, peak) "
                            "VALUES(?,?,?,?,?,?,?,?,?)",
                            (row["member_id"], row["id"], now_iso(), model,
                             pt, ct, hit, max(miss, 0), 1 if is_peak() else 0),
                        )
                        c.commit()
                except sqlite3.Error:
                    pass

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# 兼容 API：学生直接在自己的工具里填 base_url + key
#   POST /v1/chat/completions   OpenAI 格式（Cursor / Cline / Continue / Cherry Studio ...）
#   POST /v1/messages           Anthropic 格式（Claude Code）
#   GET  /v1/models             模型列表
#   GET  /user/balance          余额（部分客户端会查）
#
# 认证：Authorization: Bearer sk-lab-xxx  或  x-api-key: sk-lab-xxx
# 控制：key 绑定允许的源 IP（校内固定 IP），换个地方就是 403
# ---------------------------------------------------------------------------
def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _mark_requested(member_id: str, ip: str, device: str = "", force: bool = False) -> None:
    """记录「同学装好插件、带着 Key 来过了」，管理页据此列出待审批的人。

    force=False 用于 API 身份校验里的兜底（只记第一次）；
    force=True 用于安装脚本主动报到（带上设备名，覆盖兜底记录）。
    """
    try:
        with closing(db()) as c:
            if force:
                c.execute(
                    "UPDATE members SET requested_at = COALESCE(requested_at, ?), "
                    "requested_ip = ?, requested_device = ? "
                    "WHERE id = ? AND status = 'pending'",
                    (now_iso(), ip, (device or "")[:120], member_id),
                )
            else:
                c.execute(
                    "UPDATE members SET requested_at = ?, requested_ip = ?, requested_device = ? "
                    "WHERE id = ? AND status = 'pending' AND requested_at IS NULL",
                    (now_iso(), ip, (device or "")[:120], member_id),
                )
            c.commit()
    except sqlite3.Error:
        pass


def ip_allowed(ip: str, allowed: list[str]) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for item in allowed:
        if item == "*":
            return True
        try:
            if "/" in item:
                if addr in ipaddress.ip_network(item, strict=False):
                    return True
            elif addr == ipaddress.ip_address(item):
                return True
        except ValueError:
            continue
    return False


def api_identity(request: Request, allow_pending: bool = False):
    """校验 API Key + 源 IP，返回 (身份, 失败原因)。

    allow_pending=True 只给 /gw/api/claim 用：待审批成员也能带着 Key 来报到。
    其它接口一律拒绝 pending，避免在管理员点通过之前就能花经费。
    """
    if not CONF.get("api_enabled", True):
        return None, "api_disabled"

    raw = ""
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        raw = auth[7:].strip()
    if not raw:
        raw = request.headers.get("x-api-key", "").strip()
    if not raw:
        return None, "no_key"

    with closing(db()) as c:
        row = c.execute(
            "SELECT * FROM api_keys WHERE key_hash = ?", (hash_key(raw),)
        ).fetchone()
    if row is None:
        return None, "bad_key"
    if row["status"] != "active":
        return None, "key_revoked"

    mem = member_row(row["member_id"])
    if mem is None:
        return None, "member_not_found"
    ip = client_ip(request)
    if mem["status"] == "disabled":
        return None, "member_disabled"
    if mem["status"] != "active":
        # 待审批：顺手登记「这个人已经装好插件来过了」，管理页就能看到他。
        _mark_requested(mem["id"], ip)
        if not allow_pending:
            return None, "member_pending"

    allowed = [s.strip() for s in (row["allowed_ips"] or "").split(",") if s.strip()]
    if not allowed:
        if CONF.get("api_require_ip", True):
            return None, "key_no_ip"
    elif not ip_allowed(ip, allowed):
        return None, f"ip_denied:{ip}"

    return {"key": dict(row), "member": dict(mem), "ip": ip}, None


def api_deny(reason: str) -> JSONResponse:
    msg = {
        "no_key": "缺少 API Key。请在工具里填 Authorization: Bearer sk-lab-...",
        "bad_key": "API Key 无效",
        "key_revoked": "这个 API Key 已被吊销，请联系管理员",
        "key_no_ip": "这个 Key 没有绑定机器 IP，联系管理员重新生成",
        "member_disabled": "账号已停用",
        "member_pending": "已经收到你的申请啦，还在等管理员在管理页点「通过」。通过之后重新打开 DSH 就能用了。",
        "api_disabled": "兼容 API 未开启",
    }.get(reason, "")
    if reason.startswith("ip_denied"):
        ip = reason.split(":", 1)[1]
        msg = (f"这个 Key 不允许从 {ip} 使用。"
               f"每个 Key 只能绑定的那台机器上用，换机器请联系管理员。")
    return JSONResponse(
        {"error": {"message": msg or "未授权", "type": "invalid_request_error",
                   "code": reason}},
        status_code=401 if reason in ("no_key", "bad_key", "key_revoked") else 403,
    )


# 常见别名（含 DeepSeek 的旧模型名：官方已把 deepseek-chat 指向 flash）。
# 计价也要用这张表，否则库里存量的旧名会按默认档算，pro 会被当成 flash 的低价。
MODEL_ALIAS = {
    "gpt-4o": "deepseek-flash", "gpt-4": "deepseek-flash",
    "gpt-3.5-turbo": "deepseek-flash", "claude-3-5-sonnet": "deepseek-flash",
    "deepseek-v3": "deepseek-flash", "deepseek-r1": "deepseek-v4-pro",
    "deepseek-chat": "deepseek-flash", "deepseek-reasoner": "deepseek-v4-pro",
}


def normalize_model(name: str | None) -> str:
    """客户端可能传 deepseek/deepseek-chat、gpt-4o 之类的名字，统一映射。"""
    allowed = [m["id"] for m in CONF["models"]]
    if not name:
        return CONF["default_model"]
    name = str(name).strip()
    if "/" in name:
        tail = name.rsplit("/", 1)[-1]
        if tail in allowed:
            return tail
    if name in allowed:
        return name
    target = MODEL_ALIAS.get(name, CONF["default_model"])
    return target if target in allowed else CONF["default_model"]


def record_api_usage(member_id: str, key_id: str, model: str,
                     prompt_tokens: int, completion_tokens: int,
                     cache_hit: int = 0, cache_miss: int | None = None,
                     at: datetime | None = None) -> None:
    """记一笔用量。

    cache_hit / cache_miss 来自上游 usage 的 prompt_cache_hit_tokens /
    prompt_cache_miss_tokens —— 命中部分便宜 50 倍，不分开记就会把账算高。
    上游没给（老接口 / 兼容层）时按「全未命中」处理。
    """
    pt = int(prompt_tokens or 0)
    hit = int(cache_hit or 0)
    miss = pt - hit if cache_miss is None else int(cache_miss)
    if miss < 0:
        miss = 0
    peak = 1 if is_peak(at) else 0
    if not pt and not int(completion_tokens or 0):
        # 上游没来得及发 usage（客户端中途断开最常见）时是全 0。写进去只会把
        # 「调用次数」撑大、把人均成本摊薄，反而看不出谁在真花钱。跳过。
        return
    try:
        with closing(db()) as c:
            c.execute(
                "INSERT INTO usage(member_id, device_id, ts, model, prompt_tokens, "
                "completion_tokens, cache_hit_tokens, cache_miss_tokens, peak) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (member_id, key_id, now_iso(), model, pt,
                 int(completion_tokens or 0), hit, miss, peak),
            )
            c.execute("UPDATE api_keys SET last_used_at = ? WHERE id = ?", (now_iso(), key_id))
            c.commit()
    except sqlite3.Error:
        pass


def api_quota_block(member_id: str) -> JSONResponse | None:
    blocked = quota_error(member_id)
    if not blocked:
        return None
    return JSONResponse(
        {"error": {"message": blocked, "type": "insufficient_quota", "code": "quota"}},
        status_code=429,
    )


# 上游官方 /v1/models 给的模型元数据（2026-12-14 起的 V4.1-Flash-1214）。
# DSH 侧看的是 cordis.patch.yml 里写的 contextWindow / maxTokens，不读这里；
# 但 Cherry Studio 这类客户端会按这几个字段显示窗口、模态和徽标。
# 官方 API 返回：context_window 1048576，max_output_tokens 393216，effort 支持 low/high/max。
MODEL_META = {
    "deepseek-flash": {
        "name": "DeepSeek-V4.1-Flash-1214",
        "context_window": 1048576,
        "max_output_tokens": 393216,
        "input_modalities": ["text", "image"],
        "output_modalities": ["text"],
        "effort": {"supported_levels": ["low", "high", "max"], "default_level": "high"},
        "client_metadata": {"deepseek-harness": {"badge": {"text": "1214", "tone": "info"}}},
    },
    "deepseek-v4-pro": {
        "name": "DeepSeek-V4-Pro",
        "context_window": 1048576,
        "max_output_tokens": 393216,
        "input_modalities": ["text"],
        "output_modalities": ["text"],
        "effort": {"supported_levels": ["low", "high", "max"], "default_level": "high"},
    },
}


@app.get("/v1/models")
def v1_models(request: Request):
    ident, reason = api_identity(request)
    if ident is None:
        return api_deny(reason)
    data = []
    for m in CONF["models"]:
        item = {"id": m["id"], "object": "model", "created": 0, "owned_by": "lab"}
        meta = MODEL_META.get(m["id"])
        if meta:
            item.update(meta)
        data.append(item)
    return {"object": "list", "data": data}


@app.post("/v1/chat/completions")
async def v1_chat_completions(request: Request):
    ident, reason = api_identity(request)
    if ident is None:
        return api_deny(reason)

    member_id = ident["member"]["id"]
    key_id = ident["key"]["id"]

    blocked = api_quota_block(member_id)
    if blocked:
        return blocked

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": {"message": "请求体不是合法 JSON"}}, status_code=400)

    model = normalize_model(body.get("model"))
    body["model"] = model

    want_stream = bool(body.get("stream"))
    if want_stream and not body.get("stream_options"):
        # 让上游把 usage 一起吐出来，否则流式请求记不到账
        body["stream_options"] = {"include_usage": True}

    base = CONF["deepseek_base"].rstrip("/")
    url = f"{base}/chat/completions"
    headers = {
        "Authorization": f"Bearer {CONF['deepseek_api_key']}",
        "Content-Type": "application/json",
    }

    timeout = httpx.Timeout(600.0, connect=20.0)

    if not want_stream:
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(url, headers=headers, json=body)
        except httpx.HTTPError as exc:
            return JSONResponse(
                {"error": {"message": f"连不上上游：{exc}", "type": "upstream_error"}},
                status_code=502,
            )
        try:
            data = resp.json()
        except Exception:
            return JSONResponse(
                {"error": {"message": f"上游返回非 JSON：{resp.text[:200]}"}},
                status_code=502,
            )
        usage = (data or {}).get("usage") or {}
        record_api_usage(member_id, key_id, model,
                         int(usage.get("prompt_tokens") or 0),
                         int(usage.get("completion_tokens") or 0),
                         cache_hit=int(usage.get("prompt_cache_hit_tokens") or 0),
                         cache_miss=usage.get("prompt_cache_miss_tokens"))
        return JSONResponse(data, status_code=resp.status_code)

    async def gen():
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "hit": 0, "miss": None}
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream("POST", url, headers=headers, json=body) as resp:
                    if resp.status_code != 200:
                        raw = (await resp.aread()).decode(errors="replace")
                        yield raw.encode()
                        return
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        if line.startswith("data:"):
                            chunk = line[5:].strip()
                            if chunk and chunk != "[DONE]":
                                try:
                                    obj = json.loads(chunk)
                                except json.JSONDecodeError:
                                    obj = None
                                if isinstance(obj, dict) and obj.get("usage"):
                                    u = obj["usage"]
                                    usage["prompt_tokens"] = int(u.get("prompt_tokens") or 0)
                                    usage["completion_tokens"] = int(u.get("completion_tokens") or 0)
                                    usage["hit"] = int(u.get("prompt_cache_hit_tokens") or 0)
                                    usage["miss"] = u.get("prompt_cache_miss_tokens")
                        # 原样转发：保住 reasoning_content / tool_calls 等字段
                        yield (line + "\n\n").encode()
        except httpx.HTTPError as exc:
            err = {"error": {"message": f"上游连接中断：{exc}", "type": "upstream_error"}}
            yield f"data: {json.dumps(err, ensure_ascii=False)}\n\n".encode()
            yield b"data: [DONE]\n\n"
        finally:
            record_api_usage(member_id, key_id, model,
                             usage["prompt_tokens"], usage["completion_tokens"],
                             cache_hit=usage["hit"], cache_miss=usage["miss"])

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/v1/messages")
async def v1_messages(request: Request):
    """Anthropic 格式，给 Claude Code 这类工具用。DeepSeek 官方提供 /anthropic 兼容层。"""
    ident, reason = api_identity(request)
    if ident is None:
        return api_deny(reason)

    member_id = ident["member"]["id"]
    key_id = ident["key"]["id"]

    blocked = api_quota_block(member_id)
    if blocked:
        return blocked

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"type": "error", "error": {"message": "请求体不是合法 JSON"}},
                            status_code=400)

    model = normalize_model(body.get("model"))
    body["model"] = model
    want_stream = bool(body.get("stream"))

    base = CONF["deepseek_base"].rstrip("/")
    url = f"{base}/anthropic/v1/messages"
    headers = {
        "x-api-key": CONF["deepseek_api_key"],
        "anthropic-version": request.headers.get("anthropic-version", "2023-06-01"),
        "Content-Type": "application/json",
    }

    timeout = httpx.Timeout(600.0, connect=20.0)

    if not want_stream:
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(url, headers=headers, json=body)
        except httpx.HTTPError as exc:
            return JSONResponse({"type": "error", "error": {"message": f"连不上上游：{exc}"}},
                                status_code=502)
        try:
            data = resp.json()
        except Exception:
            return JSONResponse({"type": "error", "error": {"message": resp.text[:200]}},
                                status_code=502)
        u = (data or {}).get("usage") or {}
        # Anthropic 的 input_tokens 不含缓存命中那部分（跟 OpenAI 的 prompt_tokens
        # 不一样），cache_read_input_tokens 要单独加回去 —— 否则命中缓存的输入
        # 完全不进账，学生看着便宜，实际余额在掉。
        hit = int(u.get("cache_read_input_tokens") or 0)
        miss = int(u.get("input_tokens") or 0)
        record_api_usage(member_id, key_id, model, hit + miss,
                         int(u.get("output_tokens") or 0),
                         cache_hit=hit, cache_miss=miss)
        return JSONResponse(data, status_code=resp.status_code)

    async def gen():
        usage = {"in": 0, "out": 0, "hit": 0}
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream("POST", url, headers=headers, json=body) as resp:
                    if resp.status_code != 200:
                        raw = (await resp.aread()).decode(errors="replace")
                        yield raw.encode()
                        return
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        if line.startswith("data:"):
                            chunk = line[5:].strip()
                            if chunk and chunk != "[DONE]":
                                try:
                                    obj = json.loads(chunk)
                                except json.JSONDecodeError:
                                    obj = None
                                if isinstance(obj, dict):
                                    if obj.get("type") == "message_start":
                                        u = (obj.get("message") or {}).get("usage") or {}
                                        usage["hit"] = int(u.get("cache_read_input_tokens") or 0)
                                        usage["in"] = int(u.get("input_tokens") or 0) + usage["hit"]
                                    elif obj.get("type") == "message_delta":
                                        u = obj.get("usage") or {}
                                        if u.get("output_tokens"):
                                            usage["out"] = int(u["output_tokens"])
                        yield (line + "\n\n").encode()
        except httpx.HTTPError as exc:
            err = {"type": "error", "error": {"type": "api_error", "message": str(exc)}}
            yield f"event: error\ndata: {json.dumps(err, ensure_ascii=False)}\n\n".encode()
        finally:
            record_api_usage(member_id, key_id, model, usage["in"], usage["out"],
                             cache_hit=usage["hit"],
                             cache_miss=max(usage["in"] - usage["hit"], 0))

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/user/balance")
async def user_balance(request: Request):
    """部分客户端会查余额，直接透传 DeepSeek 的结果。"""
    ident, reason = api_identity(request)
    if ident is None:
        return api_deny(reason)
    base = CONF["deepseek_base"].rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(
                f"{base}/user/balance",
                headers={"Authorization": f"Bearer {CONF['deepseek_api_key']}"},
            )
        return JSONResponse(r.json(), status_code=r.status_code)
    except Exception as exc:
        return JSONResponse({"error": {"message": str(exc)}}, status_code=502)


# ---------------------------------------------------------------------------
# 同学侧：装好插件、粘贴 Key 后「报到」，等管理员审批
# ---------------------------------------------------------------------------
@app.api_route("/gw/api/claim", methods=["GET", "POST"])
def claim(request: Request, x_labai_device: str = Header(default="")):
    """用同学自己的 Key 调用：把「我装好了」登记到待审批列表，并返回当前审批状态。

    不是管理接口，所以不带 X-Admin-Token；鉴权靠 Authorization: Bearer sk-lab-…。
    待审批成员在别的所有接口仍然被拦，只有这里能进。
    """
    ident, reason = api_identity(request, allow_pending=True)
    if ident is None:
        return api_deny(reason)
    mem = ident["member"]
    if mem["status"] == "pending":
        _mark_requested(mem["id"], ident["ip"], x_labai_device, force=True)
        return {
            "ok": True, "status": "pending", "name": mem["name"],
            "message": "安装信息已提交，正在等管理员在管理页点「通过」。通过之后重新打开 DSH 就能用了。",
        }
    return {
        "ok": True, "status": "active", "name": mem["name"],
        "message": "已经通过审批，可以正常使用了。",
    }


# ---------------------------------------------------------------------------
# 同学侧：自助申请（还没有 Key 的时候走这条）
#
# 流程：装脚本 → 填姓名邮箱 → 拿到申请码 → 管理员在管理页点「通过」→
#       脚本凭申请码换 Key → 写进 DSH 配置。
# 目的是把「先查 IP 发给管理员、等回 Key、再装」的两趟往返压成一趟。
# ---------------------------------------------------------------------------
class ApplyIn(BaseModel):
    name: str
    email: str
    device: str = ""


@app.post("/gw/api/apply")
def apply_for_key(body: ApplyIn, request: Request, x_labai_device: str = Header(default="")):
    name = (body.name or "").strip()[:40]
    email = (body.email or "").strip().lower()[:120]
    if not name:
        raise HTTPException(status_code=400, detail="姓名不能空")
    if "@" not in email:
        raise HTTPException(status_code=400, detail="邮箱格式不对")

    ip = client_ip(request)
    device = ((body.device or x_labai_device or "")[:120])

    with closing(db()) as c:
        # 同一个人反复点安装：复用还没处理的那条，别刷出一堆申请
        old = c.execute(
            "SELECT code FROM applications WHERE email = ? AND status = 'pending' "
            "ORDER BY created_at DESC LIMIT 1", (email,)).fetchone()
        if old is not None:
            c.execute("UPDATE applications SET ip = ?, device = ? WHERE code = ?",
                      (ip, device, old["code"]))
            c.commit()
            return {"ok": True, "code": old["code"], "status": "pending",
                    "message": "之前提交过，还在等管理员处理。"}

        code = "-".join(secrets.token_hex(2).upper() for _ in range(2))
        c.execute(
            "INSERT INTO applications(code, name, email, device, ip, status, created_at) "
            "VALUES(?,?,?,?,?,'pending',?)",
            (code, name, email, device, ip, now_iso()))
        c.commit()
    return {"ok": True, "code": code, "status": "pending",
            "message": "申请已提交，等管理员在管理页点「通过」。"}


@app.get("/gw/api/apply/{code}")
def apply_status(code: str):
    """凭申请码查进度；批准之后这里会把 Key 交出来。"""
    with closing(db()) as c:
        r = c.execute("SELECT * FROM applications WHERE code = ?",
                      (code.strip().upper(),)).fetchone()
    if r is None:
        raise HTTPException(status_code=404, detail="没有这个申请码，检查有没有打错")

    out = {"ok": True, "code": r["code"], "status": r["status"], "name": r["name"]}
    if r["status"] == "approved" and r["api_key"]:
        out["api_key"] = r["api_key"]
        out["message"] = "已通过，可以装配置了。"
    elif r["status"] == "rejected":
        out["message"] = r["note"] or "申请被拒了，找管理员问一下原因。"
    else:
        out["message"] = "还在等管理员处理，过一会儿再试。"
    return out


@app.get("/gw/api/admin/applications")
def list_applications(x_admin_token: str = Header(default="")):
    require_admin(x_admin_token)
    with closing(db()) as c:
        rows = c.execute(
            "SELECT code, name, email, device, ip, status, member_id, "
            "created_at, decided_at, note FROM applications "
            "ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, created_at DESC LIMIT 60"
        ).fetchall()
    pending = sum(1 for r in rows if r["status"] == "pending")
    return {"pending": pending, "applications": [dict(r) for r in rows]}


@app.post("/gw/api/admin/applications/{code}/approve")
def approve_application(code: str, x_admin_token: str = Header(default="")):
    """批准一条申请：建成员、发 Key、回填，学生那边凭码就能取到。"""
    require_admin(x_admin_token)
    code = code.strip().upper()

    with closing(db()) as c:
        app_row = c.execute("SELECT * FROM applications WHERE code = ?", (code,)).fetchone()
        if app_row is None:
            raise HTTPException(status_code=404, detail="没有这条申请")
        if app_row["status"] == "approved":
            return {"ok": True, "already": True, "code": code,
                    "note": "这条早就批过了，学生凭申请码能拿到同一把 Key"}

        email = app_row["email"]
        mem = c.execute("SELECT * FROM members WHERE email = ?", (email,)).fetchone()
        if mem is None:
            member_id = "mem_" + secrets.token_hex(6)
            c.execute(
                "INSERT INTO members(id, name, email, status, created_at, "
                "requested_at, requested_ip, requested_device, approved_at) "
                "VALUES(?,?,?,'active',?,?,?,?,?)",
                (member_id, app_row["name"], email, now_iso(),
                 app_row["created_at"], app_row["ip"], app_row["device"], now_iso()),
            )
        else:
            member_id = mem["id"]
            c.execute(
                "UPDATE members SET status = 'active', name = ?, requested_at = ?, "
                "requested_ip = ?, requested_device = ?, approved_at = ? WHERE id = ?",
                (app_row["name"], app_row["created_at"], app_row["ip"],
                 app_row["device"], now_iso(), member_id),
            )

        # 绑 /24：学生换台机器、IP 尾数变了也不用重发；跨网段还是用不了
        ip = (app_row["ip"] or "").strip()
        allowed = "*"
        if ip and ip.count(".") == 3 and not ip.startswith("127."):
            allowed = ip.rsplit(".", 1)[0] + ".0/24"

        raw = "sk-lab-" + secrets.token_urlsafe(32)
        key_id = "key_" + secrets.token_hex(6)
        prefix = raw[:14] + "…" + raw[-4:]
        c.execute(
            "INSERT INTO api_keys(id, member_id, key_hash, key_prefix, label, allowed_ips, "
            "status, created_at) VALUES(?,?,?,?,?,?,?,?)",
            (key_id, member_id, hash_key(raw), prefix, "自助申请",
             allowed, "active", now_iso()),
        )
        c.execute(
            "UPDATE applications SET status = 'approved', member_id = ?, api_key = ?, "
            "decided_at = ? WHERE code = ?",
            (member_id, raw, now_iso(), code),
        )
        c.commit()

    return {"ok": True, "code": code, "name": app_row["name"], "email": email,
            "allowed_ips": allowed, "key_prefix": prefix,
            "note": f"已通过。学生那边重跑一次安装脚本（或等它自己轮询）就能拿到 Key。"}


@app.post("/gw/api/admin/applications/{code}/reject")
def reject_application(code: str, x_admin_token: str = Header(default=""),
                       reason: str = ""):
    require_admin(x_admin_token)
    code = code.strip().upper()
    with closing(db()) as c:
        row = c.execute("SELECT name FROM applications WHERE code = ?", (code,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="没有这条申请")
        c.execute("UPDATE applications SET status = 'rejected', decided_at = ?, note = ? "
                  "WHERE code = ?", (now_iso(), (reason or "")[:200], code))
        c.commit()
    return {"ok": True, "code": code, "name": row["name"], "status": "rejected"}


# ---------------------------------------------------------------------------
# 管理接口（和 gateway/main.py 保持一致，admin_cli.py 可直接用）
# ---------------------------------------------------------------------------
@app.post("/gw/api/admin/members")
def create_member(body: MemberIn, x_admin_token: str = Header(default="")):
    require_admin(x_admin_token)
    email = body.email.strip().lower()
    if "@" not in email:
        raise HTTPException(status_code=400, detail="邮箱格式不合法")

    win_user = (body.win_user or "").strip().lower()
    if win_user and not re.fullmatch(r"[a-z0-9._\-]{2,32}", win_user):
        raise HTTPException(status_code=400, detail="Windows 账号名只能包含字母数字和 . _ -，长度 2-32")

    code = "-".join(secrets.token_hex(2).upper() for _ in range(2))
    expires = int(time.time()) + int(CONF["invite_ttl_hours"]) * 3600

    with closing(db()) as c:
        exists = c.execute("SELECT id FROM members WHERE email = ?", (email,)).fetchone()
        member_id = exists["id"] if exists else "mem_" + secrets.token_hex(6)

        if win_user:
            clash = c.execute(
                "SELECT id, name FROM members WHERE lower(win_user) = ? AND id != ?",
                (win_user, member_id),
            ).fetchone()
            if clash is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"Windows 账号 {win_user} 已经绑给 {clash['name']}，请先解绑",
                )

        if exists:
            if win_user:
                c.execute(
                    "UPDATE members SET win_user = ?, name = ? WHERE id = ?",
                    (win_user, body.name.strip(), member_id),
                )
        else:
            c.execute(
                "INSERT INTO members(id, name, email, status, created_at, win_user) VALUES(?,?,?,?,?,?)",
                # 新成员一律「待审批」：管理员发 Key 后，同学还得装好插件报到，
                # 管理员在管理页点通过，成员才变成 active，Key 才真正能用。
                (member_id, body.name.strip(), email, "pending", now_iso(), win_user or None),
            )
        c.execute(
            "INSERT INTO invites(code, member_id, expires_at, created_at) VALUES(?,?,?,?)",
            (code, member_id, expires, now_iso()),
        )
        c.commit()

    return {
        "member_id": member_id, "invite_code": code,
        "expires_in_hours": CONF["invite_ttl_hours"],
        "win_user": win_user, "status": "pending",
        "tip": "成员已创建（待审批）。接着给他签发 Key，等他装好插件报到后在管理页点通过。",
    }


@app.get("/gw/api/admin/devices")
def list_devices(x_admin_token: str = Header(default="")):
    require_admin(x_admin_token)
    with closing(db()) as c:
        rows = c.execute(
            "SELECT d.id, d.name, d.os, d.status, d.enrolled_at, d.last_login_at, "
            "CASE WHEN d.member_id = '' THEN '（共用机器）' ELSE COALESCE(m.name, '') END AS member_name, "
            "COALESCE(m.email, '') AS email "
            "FROM devices d LEFT JOIN members m ON m.id = d.member_id "
            "ORDER BY d.enrolled_at DESC"
        ).fetchall()
    return {"count": len(rows), "devices": [dict(r) for r in rows]}


@app.post("/gw/api/admin/approve")
def approve(body: DeviceIn, x_admin_token: str = Header(default="")):
    require_admin(x_admin_token)
    with closing(db()) as c:
        cur = c.execute(
            "UPDATE devices SET status = 'active', approved_at = ? WHERE id = ? AND status = 'pending'",
            (now_iso(), body.device_id),
        )
        c.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="没有待批准的设备")
    return {"ok": True, "device_id": body.device_id}


@app.post("/gw/api/admin/revoke")
def revoke(body: RevokeIn, x_admin_token: str = Header(default="")):
    require_admin(x_admin_token)
    with closing(db()) as c:
        cur = c.execute(
            "UPDATE devices SET status = 'revoked', note = ? WHERE id = ?",
            (body.reason[:200], body.device_id),
        )
        c.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="设备不存在")
    return {"ok": True, "device_id": body.device_id, "note": "立即生效"}


@app.get("/gw/api/admin/report")
def report(x_admin_token: str = Header(default="")):
    require_admin(x_admin_token)
    with closing(db()) as c:
        members = c.execute(
            "SELECT m.id, m.name, m.email, m.status, m.win_user, "
            "(SELECT COUNT(*) FROM devices d WHERE d.member_id = m.id AND d.status='active') AS active_devices, "
            "(SELECT MAX(l.ts) FROM logins l WHERE l.member_id = m.id AND l.ok = 1) AS last_login "
            "FROM members m ORDER BY m.created_at"
        ).fetchall()
        recent = c.execute(
            "SELECT ts, ip, ok, reason, device_id FROM logins ORDER BY id DESC LIMIT 50"
        ).fetchall()
        monthly = c.execute(
            "SELECT COALESCE(SUM(prompt_tokens),0) AS pin, COALESCE(SUM(completion_tokens),0) AS pout, "
            "COUNT(*) AS calls FROM usage WHERE ts >= ? AND ts < ?", month_window()
        ).fetchone()
    return {
        "members": [dict(r) for r in members],
        "recent_logins": [dict(r) for r in recent],
        "month_usage": {"prompt_tokens": monthly["pin"], "completion_tokens": monthly["pout"],
                        "calls": monthly["calls"]},
    }


# ---------------------------------------------------------------------------
# 按人查用量 / 停用恢复
# ---------------------------------------------------------------------------

# 官方价目表兜底（元 / 百万 tokens）。config.json 里的 pricing 优先，
# 缺项时才用这里，避免升级后 config 还是旧结构就算不出钱。
PRICING_FALLBACK = {
    "deepseek-flash": {
        "cache_hit": {"peak": 0.04, "offpeak": 0.02},
        "cache_miss": {"peak": 2.0, "offpeak": 1.0},
        "output": {"peak": 8.0, "offpeak": 4.0},
    },
    "deepseek-v4-pro": {
        "cache_hit": {"peak": 0.30, "offpeak": 0.15},
        "cache_miss": {"peak": 9.0, "offpeak": 4.5},
        "output": {"peak": 27.0, "offpeak": 13.5},
    },
}


def _rate(price: dict, field: str, peak: bool) -> float:
    """从一档价格里取「高峰 / 空闲」的值。

    兼容两种写法：
      新：cache_hit: {peak: 0.04, offpeak: 0.02}
      旧：input: 2.0      → 当高峰价，空闲按官方规律打 5 折
    """
    v = price.get(field)
    if isinstance(v, dict):
        return float(v.get("peak" if peak else "offpeak") or 0)
    if isinstance(v, (int, float)):
        return float(v) * (1.0 if peak else 0.5)
    return 0.0


def price_of(model: str | None) -> dict:
    """取某个模型的价目档（新结构）。config 里没有就回落到官方兜底。"""
    key = MODEL_ALIAS.get((model or "").strip(), (model or "").strip())
    table = CONF.get("pricing") or {}
    got = table.get(key)
    if isinstance(got, dict) and ("cache_miss" in got or "input" in got):
        # 旧结构 {input, output} 就地转成新结构，省得两套代码
        if "cache_miss" not in got and "input" in got:
            return {
                "cache_hit": {"peak": float(got["input"]) * 0.02, "offpeak": float(got["input"]) * 0.01},
                "cache_miss": got["input"],
                "output": got.get("output", 8.0),
            }
        return got
    if isinstance(table.get("default"), dict):
        return table["default"]
    return PRICING_FALLBACK.get(key) or PRICING_FALLBACK["deepseek-flash"]


def _cost(pin: int, pout: int, model: str | None,
          hit: int = 0, miss: int | None = None, peak: bool | None = None) -> float:
    """按官方定价估算费用（元）。

    三档分别计价，每档再分高峰/空闲：
      输入·缓存命中   最便宜（flash 空闲 0.02 元/百万）
      输入·缓存未命中 贵 50 倍
      输出            最贵

    旧记录没有缓存字段时，prompt_tokens 全按未命中算 —— 宁可略高估，也别漏账。
    """
    pin = int(pin or 0)
    pout = int(pout or 0)
    hit = int(hit or 0)
    if miss is None:
        miss = max(pin - hit, 0)
    miss = int(miss)
    peak = is_peak() if peak is None else bool(peak)

    price = price_of(model)
    c_hit = _rate(price, "cache_hit", peak)
    c_miss = _rate(price, "cache_miss", peak)
    c_out = _rate(price, "output", peak)
    return (hit * c_hit + miss * c_miss + pout * c_out) / 1_000_000


def _usage_block(c: sqlite3.Connection, member_id: str,
                 window: tuple[str, str] | None = None) -> dict:
    """汇总某个人的调用并按 (模型, 峰谷) 分别计价。

    window 是 UTC 半开区间（见 day_window / month_window），None 表示累计。
    """
    sql = ("SELECT model, peak, COUNT(*) AS calls, "
           "COALESCE(SUM(prompt_tokens), 0) AS pin, "
           "COALESCE(SUM(completion_tokens), 0) AS pout, "
           "COALESCE(SUM(cache_hit_tokens), 0) AS hit, "
           "COALESCE(SUM(cache_miss_tokens), 0) AS miss "
           "FROM usage WHERE member_id = ?")
    args: list = [member_id]
    if window:
        sql += " AND ts >= ? AND ts < ?"
        args += [window[0], window[1]]
    sql += " GROUP BY model, peak"
    rows = c.execute(sql, args).fetchall()

    calls = sum(r["calls"] for r in rows)
    pin = sum(r["pin"] for r in rows)
    pout = sum(r["pout"] for r in rows)
    hit = sum(r["hit"] for r in rows)
    cost = 0.0
    for r in rows:
        miss = r["miss"] if r["miss"] else max(r["pin"] - r["hit"], 0)
        cost += _cost(r["pin"], r["pout"], r["model"],
                      hit=r["hit"], miss=miss,
                      peak=bool(r["peak"]) if r["peak"] is not None else None)
    return {
        "calls": calls,
        "prompt_tokens": pin,
        "completion_tokens": pout,
        "total_tokens": pin + pout,
        "cache_hit_tokens": hit,
        "cost": round(cost, 4),
    }


def fetch_balance(save: bool = True, source: str = "auto") -> dict | None:
    """查一次 DeepSeek 账户余额，顺手存一条快照。

    余额接口不实时 —— 实测扣完费几分钟内返回的还是旧值，所以只能靠
    「隔一段时间记一条、用区间差值」来对账，不能拿单次查询当准数。
    查不到就返回 None，不抛异常（网络不通不该影响管理页）。
    """
    try:
        r = httpx.get(f"{CONF['deepseek_base'].rstrip('/')}/user/balance",
                      headers={"Authorization": f"Bearer {CONF['deepseek_api_key']}"},
                      timeout=15)
        r.raise_for_status()
        d = r.json()
    except Exception:
        return None

    bal = None
    for b in d.get("balance_infos") or []:
        if b.get("currency") == "CNY":
            bal = float(b.get("total_balance") or 0)
            break
    if bal is None:
        return None

    ts = now_iso()
    if save:
        try:
            with closing(db()) as c:
                c.execute("INSERT INTO balance_snapshots(ts, balance, source) VALUES(?,?,?)",
                          (ts, bal, source))
                c.commit()
        except sqlite3.Error:
            pass
    return {"balance": bal, "ts": ts, "available": bool(d.get("is_available"))}


def _cost_between(c: sqlite3.Connection, start: str, end: str) -> float:
    """某个 UTC 区间里全组的记账费用。"""
    rows = c.execute(
        "SELECT model, peak, COALESCE(SUM(prompt_tokens),0) AS pin, "
        "COALESCE(SUM(completion_tokens),0) AS pout, "
        "COALESCE(SUM(cache_hit_tokens),0) AS hit, "
        "COALESCE(SUM(cache_miss_tokens),0) AS miss "
        "FROM usage WHERE ts >= ? AND ts < ? GROUP BY model, peak", (start, end),
    ).fetchall()
    total = 0.0
    for r in rows:
        total += _cost(r["pin"], r["pout"], r["model"], hit=r["hit"], miss=r["miss"],
                       peak=bool(r["peak"]) if r["peak"] is not None else None)
    return round(total, 4)


def _reconcile(c: sqlite3.Connection) -> dict:
    """账户余额的实际变化 vs 网关记账，给管理员一个能自己判断的口径。"""
    first = c.execute(
        "SELECT id, ts, balance FROM balance_snapshots ORDER BY id ASC LIMIT 1").fetchone()
    last = c.execute(
        "SELECT id, ts, balance FROM balance_snapshots ORDER BY id DESC LIMIT 1").fetchone()
    out = {"ready": False, "balance": None, "checked_at": None,
           "account_spent": None, "gateway_spent": None, "diff": None,
           "since": None, "note": ""}
    if last:
        out["balance"] = round(float(last["balance"]), 2)
        out["checked_at"] = last["ts"]
    if not first or not last or first["id"] == last["id"]:
        out["note"] = "余额快照还不够：至少要有两次记录才能算差值。点「刷新余额」再来一次。"
        return out
    # 只用本月内的快照，跨月的差值会把上个月的花费算进来
    mstart, _ = month_window()
    first = c.execute(
        "SELECT id, ts, balance FROM balance_snapshots WHERE ts >= ? ORDER BY id ASC LIMIT 1",
        (mstart,)).fetchone() or first
    account = round(float(first["balance"]) - float(last["balance"]), 2)
    gateway = _cost_between(c, first["ts"], last["ts"])
    if abs(account - gateway) <= 0.02:
        note = "两者一致（差额在余额精度 0.01 元以内）。"
    elif gateway == 0 and account > 0:
        note = ("这段区间网关没记账、账户却扣了钱：多半是第一次快照记在请求之后了，"
                "或者有人拿同一把 Key 绕过网关直连。多攒几次快照就能分清。")
    elif account > gateway:
        note = ("账户扣得比网关记的多 → 有请求没走网关（有人拿 Key 直连，或者换了别的 Key）。")
    else:
        note = ("网关记得比账户扣的多 → 余额还没入账，DeepSeek 那边通常延迟几分钟到十几分钟，"
                "过一会儿再刷一次就对上了。")
    out.update({
        "ready": True,
        "account_spent": account,
        "gateway_spent": gateway,
        "diff": round(account - gateway, 2),
        "since": first["ts"],
        "note": note,
    })
    return out


def _maybe_snapshot(min_gap: int = 300) -> None:
    """距上一条快照超过 min_gap 秒才再记一条，免得每刷一次页面就打一次上游。"""
    try:
        with closing(db()) as c:
            row = c.execute(
                "SELECT ts FROM balance_snapshots ORDER BY id DESC LIMIT 1").fetchone()
        if row:
            age = (bj_now() - datetime.fromisoformat(row["ts"])).total_seconds()
            if age < min_gap:
                return
    except Exception:
        pass
    fetch_balance(source="auto")


@app.get("/gw/api/admin/usage")
def admin_usage(email: str = "", x_admin_token: str = Header(default="")):
    """不带 email → 全员用量概览；带 email → 某个人的明细。"""
    require_admin(x_admin_token)
    if not email.strip():
        _maybe_snapshot()
    with closing(db()) as c:
        members = c.execute(
            "SELECT id, name, email, status, created_at, requested_at, requested_ip, "
            "requested_device, approved_at, note, monthly_cost, monthly_tokens "
            "FROM members ORDER BY created_at"
        ).fetchall()

        if not email.strip():
            rows = []
            for m in members:
                last = c.execute(
                    "SELECT MAX(ts) FROM usage WHERE member_id = ?", (m["id"],)
                ).fetchone()[0]
                active_keys = c.execute(
                    "SELECT COUNT(*) FROM api_keys WHERE member_id = ? AND status = 'active'",
                    (m["id"],),
                ).fetchone()[0]
                key_prefix = c.execute(
                    "SELECT key_prefix FROM api_keys WHERE member_id = ? AND status = 'active' "
                    "ORDER BY created_at DESC LIMIT 1", (m["id"],),
                ).fetchone()
                rows.append({
                    "id": m["id"],
                    "name": m["name"], "email": m["email"], "status": m["status"],
                    "created_at": m["created_at"],
                    "requested_at": m["requested_at"], "requested_ip": m["requested_ip"],
                    "requested_device": m["requested_device"],
                    "approved_at": m["approved_at"], "note": m["note"],
                    "today": _usage_block(c, m["id"], day_window()),
                    "month": _usage_block(c, m["id"], month_window()),
                    "total": _usage_block(c, m["id"], None),
                    "last_used_at": last, "active_keys": active_keys,
                    "key_prefix": key_prefix["key_prefix"] if key_prefix else "",
                    # 单独设的额度（None = 没设）和实际生效的值。单位是元 / 月
                    "monthly_cost": m["monthly_cost"],
                    "monthly_tokens": m["monthly_tokens"],
                    "monthly_cap": (float(CONF["monthly_cost"])
                                    if m["monthly_cost"] is None else float(m["monthly_cost"])),
                    "token_cap": 0 if m["monthly_tokens"] is None else int(m["monthly_tokens"]),
                })
            today_all = c.execute(
                "SELECT COUNT(*) FROM usage WHERE ts >= ? AND ts < ?", day_window()
            ).fetchone()[0]
            month_all = c.execute(
                "SELECT COALESCE(SUM(prompt_tokens + completion_tokens), 0) FROM usage "
                "WHERE ts >= ? AND ts < ?", month_window(),
            ).fetchone()[0]
            # 最近 14 天每日用量，按成员拆分，供前端画堆叠柱状图和饼图。
            # 日期用北京时间（ts 存的是 UTC，加 8 小时再取日期），否则凌晨的用量会串天。
            days = [
                (bj_now() - timedelta(days=i)).strftime("%Y-%m-%d")
                for i in range(13, -1, -1)
            ]
            daily_rows = c.execute(
                "SELECT date(ts, '+8 hours') AS d, member_id, model, peak, COUNT(*) AS calls, "
                "COALESCE(SUM(prompt_tokens), 0) AS pin, "
                "COALESCE(SUM(completion_tokens), 0) AS pout, "
                "COALESCE(SUM(cache_hit_tokens), 0) AS hit, "
                "COALESCE(SUM(cache_miss_tokens), 0) AS miss "
                "FROM usage WHERE ts >= ? GROUP BY d, member_id, model, peak ORDER BY d",
                (day_window(bj_now() - timedelta(days=13))[0],),
            ).fetchall()
            name_of = {m["id"]: m["name"] for m in members}
            bucket: dict[str, dict[str, dict]] = {d: {} for d in days}
            for r in daily_rows:
                if r["d"] not in bucket:
                    continue
                slot = bucket[r["d"]].setdefault(
                    r["member_id"], {"tokens": 0, "cost": 0.0, "calls": 0})
                slot["tokens"] += r["pin"] + r["pout"]
                slot["cost"] += _cost(r["pin"], r["pout"], r["model"],
                                      hit=r["hit"], miss=r["miss"],
                                      peak=bool(r["peak"]) if r["peak"] is not None else None)
                slot["calls"] += r["calls"]
            daily = []
            for d in days:
                items = [
                    {"id": mid, "name": name_of.get(mid, mid), "tokens": v["tokens"],
                     "cost": round(v["cost"], 4), "calls": v["calls"]}
                    for mid, v in bucket[d].items()
                ]
                items.sort(key=lambda x: -x["tokens"])
                daily.append({
                    "date": d, "members": items,
                    "tokens": sum(x["tokens"] for x in items),
                    "cost": round(sum(x["cost"] for x in items), 4),
                })

            pending = [r for r in rows if r["status"] == "pending"]
            summary = {
                "member_count": len(rows),
                "pending_count": len(pending),
                "requested_count": sum(1 for r in pending if r["requested_at"]),
                "active_count": sum(1 for r in rows if r["status"] == "active"),
                "disabled_count": sum(1 for r in rows if r["status"] == "disabled"),
                "today_calls": today_all,
                "month_tokens": month_all,
                "monthly_tokens": int(CONF["monthly_tokens"]),
                "monthly_cost": float(CONF["monthly_cost"]),
                "gateway_ok": bool(CONF["deepseek_api_key"]),
                "today_cost": round(sum(r["today"]["cost"] for r in rows), 4),
                "today_tokens": sum(r["today"]["total_tokens"] for r in rows),
                "month_cost": round(sum(r["month"]["cost"] for r in rows), 4),
                "total_cost": round(sum(r["total"]["cost"] for r in rows), 4),
                "pricing": CONF.get("pricing") or {},
                # 现在是不是高峰时段：价格差一倍，页面上要标出来，
                # 否则管理员会拿「空闲价算出来的数」去和官网高峰时段对不上
                "peak_now": is_peak(),
                "peak_windows": [f"{a}:00-{b}:00" for a, b in PEAK_WINDOWS],
                "reconcile": _reconcile(c),
            }
            return {"members": rows, "summary": summary, "daily": daily}

        target = email.strip().lower()
        m = c.execute("SELECT * FROM members WHERE email = ?", (target,)).fetchone()
        if m is None:
            raise HTTPException(status_code=404, detail="没有这个成员，先确认邮箱")

        today_b = _usage_block(c, m["id"], day_window())
        month_b = _usage_block(c, m["id"], month_window())
        total_b = _usage_block(c, m["id"], None)
        by_model = c.execute(
            "SELECT model, peak, COUNT(*) AS calls, COALESCE(SUM(prompt_tokens),0) AS pin, "
            "COALESCE(SUM(completion_tokens),0) AS pout, "
            "COALESCE(SUM(cache_hit_tokens),0) AS hit, "
            "COALESCE(SUM(cache_miss_tokens),0) AS miss FROM usage "
            "WHERE member_id = ? GROUP BY model, peak ORDER BY calls DESC", (m["id"],),
        ).fetchall()
        # 同一个模型可能同时有高峰和空闲两行，合并成一个给前端
        merged: dict[str, dict] = {}
        for r in by_model:
            slot = merged.setdefault(r["model"] or "", {
                "model": r["model"], "calls": 0, "prompt_tokens": 0,
                "completion_tokens": 0, "cache_hit_tokens": 0, "cost": 0.0})
            slot["calls"] += r["calls"]
            slot["prompt_tokens"] += r["pin"]
            slot["completion_tokens"] += r["pout"]
            slot["cache_hit_tokens"] += r["hit"]
            slot["cost"] += _cost(r["pin"], r["pout"], r["model"],
                                  hit=r["hit"], miss=r["miss"],
                                  peak=bool(r["peak"]) if r["peak"] is not None else None)
        by_model_out = sorted(merged.values(), key=lambda x: -x["calls"])
        for x in by_model_out:
            x["total_tokens"] = x["prompt_tokens"] + x["completion_tokens"]
            x["cost"] = round(x["cost"], 4)

        recent = c.execute(
            "SELECT ts, model, prompt_tokens, completion_tokens, cache_hit_tokens, "
            "peak, device_id AS key_id "
            "FROM usage WHERE member_id = ? ORDER BY id DESC LIMIT 20", (m["id"],),
        ).fetchall()
        keys = c.execute(
            "SELECT id, key_prefix, label, allowed_ips, status, created_at, last_used_at "
            "FROM api_keys WHERE member_id = ? ORDER BY created_at DESC", (m["id"],),
        ).fetchall()
        group_month_tokens = c.execute(
            "SELECT COALESCE(SUM(prompt_tokens + completion_tokens), 0) FROM usage "
            "WHERE ts >= ? AND ts < ?", month_window(),
        ).fetchone()[0]

    return {
        "member": {"id": m["id"], "name": m["name"], "email": m["email"],
                   "status": m["status"]},
        "today": today_b,
        "month": month_b,
        "total": total_b,
        "by_model": by_model_out,
        "recent": [
            {"ts": r["ts"], "model": r["model"], "key_id": r["key_id"],
             "total_tokens": r["prompt_tokens"] + r["completion_tokens"],
             "cache_hit_tokens": r["cache_hit_tokens"] or 0,
             "peak": bool(r["peak"])} for r in recent
        ],
        "keys": [dict(r) for r in keys],
        "quota": {
            # 这个人实际生效的额度。单位是元 / 月
            "monthly_cost": (float(CONF["monthly_cost"])
                             if m["monthly_cost"] is None else float(m["monthly_cost"])),
            "member_monthly_tokens": (0 if m["monthly_tokens"] is None
                                      else int(m["monthly_tokens"])),
            # 单独设的值（None = 没单独设）
            "monthly_cost_limit": m["monthly_cost"],
            "monthly_limit": m["monthly_tokens"],
            # 全局默认 / 全组
            "monthly_cost_default": float(CONF["monthly_cost"]),
            "monthly_tokens": int(CONF["monthly_tokens"]),
            "used_today": today_b["calls"],
            "spent_today": today_b["cost"],
            "spent_month": month_b["cost"],
            "member_month_tokens": month_b["total_tokens"],
            "group_month_tokens": group_month_tokens,
        },
    }


class MemberStatusIn(BaseModel):
    email: str
    status: str                 # active | disabled
    reason: str = ""


@app.post("/gw/api/admin/members/status")
def set_member_status(body: MemberStatusIn, x_admin_token: str = Header(default="")):
    """停用 / 恢复某个成员。只改 members.status，不动他的 Key，恢复后原 Key 立即可用。"""
    require_admin(x_admin_token)
    status = body.status.strip().lower()
    if status not in ("active", "disabled"):
        raise HTTPException(status_code=400, detail="status 只能是 active 或 disabled")
    email = body.email.strip().lower()
    with closing(db()) as c:
        m = c.execute(
            "SELECT id, name, email, status FROM members WHERE email = ?", (email,)
        ).fetchone()
        if m is None:
            raise HTTPException(status_code=404, detail="没有这个成员，先确认邮箱")
        if m["status"] == status:
            return {"ok": True, "changed": False, "email": email, "status": status,
                    "name": m["name"], "note": "状态本来就是这样，没改动"}
        was_pending = m["status"] == "pending"
        if status == "active":
            c.execute(
                "UPDATE members SET status = 'active', "
                "approved_at = COALESCE(approved_at, ?), note = '' WHERE id = ?",
                (now_iso(), m["id"]),
            )
        else:
            c.execute(
                "UPDATE members SET status = ?, note = ? WHERE id = ?",
                (status, (body.reason or "")[:200], m["id"]),
            )
        c.commit()

    if status == "disabled":
        tip = ("已停用：这个人的所有请求立即返回 403；原有 Key 保留，点「恢复」后不用重发。"
               if not was_pending else "已拒绝申请：这个人的 Key 不会生效。")
    elif was_pending:
        tip = "已通过审批：这个人的 Key 现在生效了，让他重新打开 DSH 就能用。"
    else:
        tip = "已恢复：原有 Key 立刻继续可用，不用重发。"
    return {"ok": True, "changed": True, "email": email, "status": status,
            "name": m["name"], "reason": (body.reason or "")[:200], "note": tip}


class MemberLimitIn(BaseModel):
    email: str
    monthly_cost: float | None = None   # 元/月。null = 跟随 config 默认；0 或 -1 = 不限
    monthly_tokens: int | None = None   # null / 0 / -1 = 个人不限；>0 = tokens/月

@app.post("/gw/api/admin/balance/refresh")
def refresh_balance(x_admin_token: str = Header(default="")):
    """手动查一次账户余额并存快照，返回最新的对账结果。"""
    require_admin(x_admin_token)
    got = fetch_balance(source="manual")
    if got is None:
        raise HTTPException(status_code=502,
                            detail="查不到余额：确认 config.json 的 API Key 有效、机器能连 api.deepseek.com")
    with closing(db()) as c:
        rec = _reconcile(c)
    return {"ok": True, **got, "reconcile": rec}


@app.post("/gw/api/admin/members/limit")
def set_member_limit(body: MemberLimitIn, x_admin_token: str = Header(default="")):
    """改某个人的额度。两项都传 null 就是恢复默认。

    改完立刻生效（quota_error 每次请求现查库），不用重启网关。
    """
    require_admin(x_admin_token)
    email = body.email.strip().lower()

    def _check(v: float | int | None, label: str, upper: float) -> float | int | None:
        if v is None:
            return None
        # -1 是「不限」的约定写法。允许负数只放这一个值，-2 之类照样拒绝。
        if v == -1:
            return -1
        if v < 0:
            raise HTTPException(status_code=400, detail=f"{label}不能是负数（填 -1 表示不限）")
        if v > upper:
            raise HTTPException(status_code=400, detail=f"{label}太大了，最多 {upper:,.2f}")
        return v

    cost = _check(body.monthly_cost, "每月金额", 100_000)
    if cost is not None:
        cost = round(float(cost), 2)     # 只留两位，页面上也不会出现 ¥60.005
    monthly = _check(body.monthly_tokens, "每月 tokens", 10 ** 12)
    if monthly == 0:            # 0 和「没设」都是不限，统一存 NULL，省得两种空值
        monthly = None

    with closing(db()) as c:
        m = c.execute("SELECT id, name FROM members WHERE email = ?", (email,)).fetchone()
        if m is None:
            raise HTTPException(status_code=404, detail="没有这个成员，先确认邮箱")
        c.execute(
            "UPDATE members SET monthly_cost = ?, monthly_tokens = ? WHERE id = ?",
            (cost, monthly, m["id"]),
        )
        c.commit()
        spent_month = _usage_block(c, m["id"], month_window())["cost"]

    eff_cost, eff_month = effective_limits(m["id"])
    if eff_cost <= 0:           # -1 和 0 都是不限
        cost_txt = "金额不限"
    elif cost is None:
        cost_txt = f"每月跟随默认 ¥{eff_cost:.2f}"
    else:
        cost_txt = f"每月 ¥{eff_cost:.2f}"
    month_txt = "tokens 不限" if eff_month <= 0 else f"每月 {eff_month:,} tokens"

    # 这个人本月已经撞线、但刚被放宽 → 明说一句，省得他以为还要等下个月
    note = f"已设为{cost_txt}、{month_txt}"
    if cost is not None and eff_cost > spent_month >= float(CONF["monthly_cost"]):
        note += f"；他本月已花 ¥{spent_month:.2f}，现在可以接着用了"
    return {"ok": True, "email": email, "name": m["name"],
            "monthly_cost": cost, "monthly_tokens": monthly,
            "monthly_cap": eff_cost, "token_cap": eff_month,
            "spent_month": spent_month, "note": note}


class ApiKeyIn(BaseModel):
    email: str
    label: str = ""
    allowed_ips: str = ""
    rotate: bool = True


class ApiKeyRevokeIn(BaseModel):
    key_id: str = ""
    email: str = ""
    reason: str = ""


@app.post("/gw/api/admin/apikeys")
def create_api_key(body: ApiKeyIn, x_admin_token: str = Header(default="")):
    """签发一个 API Key。完整 Key 只在这里返回一次，之后库里只有哈希。"""
    require_admin(x_admin_token)
    email = body.email.strip().lower()

    with closing(db()) as c:
        mem = c.execute("SELECT * FROM members WHERE email = ?", (email,)).fetchone()
        if mem is None:
            raise HTTPException(status_code=404, detail="没有这个成员，先 add 再签 Key")
        # pending 是正常状态：管理员先把 Key 发下去，同学装好报到、管理员点通过后才生效。
        if mem["status"] == "disabled":
            raise HTTPException(status_code=403, detail="成员已停用，请先在管理页恢复")

        ips = ",".join(s.strip() for s in (body.allowed_ips or "").replace("，", ",").split(",") if s.strip())
        if not ips and CONF.get("api_require_ip", True):
            raise HTTPException(
                status_code=400,
                detail="必须指定允许的 IP（api_require_ip=true）。例如 10.16.35.101 或 10.16.35.0/24",
            )

        revoked = 0
        if body.rotate:
            cur = c.execute(
                "UPDATE api_keys SET status = 'revoked', note = '重新签发' "
                "WHERE member_id = ? AND status = 'active'", (mem["id"],),
            )
            revoked = cur.rowcount

        raw = "sk-lab-" + secrets.token_urlsafe(32)
        key_id = "key_" + secrets.token_hex(6)
        prefix = raw[:14] + "…" + raw[-4:]
        c.execute(
            "INSERT INTO api_keys(id, member_id, key_hash, key_prefix, label, allowed_ips, "
            "status, created_at) VALUES(?,?,?,?,?,?,?,?)",
            (key_id, mem["id"], hash_key(raw), prefix,
             (body.label or "")[:40], ips, "active", now_iso()),
        )
        c.commit()

    return {
        "key_id": key_id,
        "api_key": raw,
        "prefix": prefix,
        "allowed_ips": ips,
        "revoked_previous": revoked,
        "member": {"name": mem["name"], "email": mem["email"], "status": mem["status"]},
        "tip": "完整 Key 只显示这一次，请立刻私聊发给本人；对方装好插件、你在管理页点通过之后才生效。",
    }


@app.get("/gw/api/admin/apikeys")
def list_api_keys(x_admin_token: str = Header(default="")):
    require_admin(x_admin_token)
    with closing(db()) as c:
        rows = c.execute(
            "SELECT k.id, k.key_prefix, k.label, k.allowed_ips, k.status, k.created_at, "
            "k.last_used_at, m.name AS member_name, m.email "
            "FROM api_keys k JOIN members m ON m.id = k.member_id "
            "ORDER BY k.created_at DESC"
        ).fetchall()
    return {"count": len(rows), "keys": [dict(r) for r in rows]}


@app.post("/gw/api/admin/apikeys/revoke")
def revoke_api_key(body: ApiKeyRevokeIn, x_admin_token: str = Header(default="")):
    require_admin(x_admin_token)
    with closing(db()) as c:
        if body.key_id:
            cur = c.execute(
                "UPDATE api_keys SET status = 'revoked', note = ? WHERE id = ?",
                (body.reason[:200], body.key_id),
            )
        elif body.email:
            cur = c.execute(
                "UPDATE api_keys SET status = 'revoked', note = ? "
                "WHERE status = 'active' AND member_id = "
                "(SELECT id FROM members WHERE email = ?)",
                (body.reason[:200], body.email.strip().lower()),
            )
        else:
            raise HTTPException(status_code=400, detail="需要 key_id 或 email")
        c.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="没有找到可吊销的 Key")
    return {"ok": True, "revoked": cur.rowcount, "note": "立即生效"}


@app.get("/healthz")
def healthz():
    # DSH 插件扫网段时靠 lab 字段确认"这是本实验室的网关"，
    # 避免误连到校园网里别人恰好开在 8800 端口上的服务。
    # 该值必须与 dsh-plugin/lib/proxy.mjs 里 DEFAULTS.labId 保持一致。
    return JSONResponse({"ok": True, "ts": now_iso(), "lab": "lab-ai-gateway-v1"})


@app.get("/admin", response_class=HTMLResponse)
def admin_page():
    """管理员可视化面板。admin.bat 会带 token 打开这个地址。"""
    page = BASE / "admin.html"
    if not page.exists():
        return HTMLResponse("<h1>找不到 admin.html</h1>", status_code=500)
    return HTMLResponse(page.read_text(encoding="utf-8"),
                        headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------------------
# 余额看门狗：没人开管理页的时候也按时记余额快照
#
# 快照以前只在 GET /gw/api/admin/usage 里顺手记（_maybe_snapshot），
# 也就是说管理员不刷页面就没有记录。夜里余额被谁花了，第二天根本查不出来。
# 这里起一个后台协程，按 config.balance_watch_minutes 定时记（默认 10 分钟，
# 填 0 关掉）。DeepSeek 的 /user/balance 不计费，查多少次都不要钱。
# ---------------------------------------------------------------------------
@app.on_event("startup")
async def _balance_watchdog():
    async def loop():
        while True:
            gap = int(CONF.get("balance_watch_minutes") or 0)
            if gap <= 0:
                return
            await asyncio.sleep(gap * 60)
            try:
                # _maybe_snapshot 自己会看「距上一条多久」，这里把阈值卡在
                # 略小于间隔的位置，免得因为几秒误差被它跳过。
                await asyncio.to_thread(_maybe_snapshot, max(gap * 60 - 60, 60))
            except Exception:
                pass
    asyncio.create_task(loop())

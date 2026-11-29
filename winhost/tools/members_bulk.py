# -*- coding: utf-8 -*-
"""批量停用 / 恢复成员 —— 做「到底是谁在花这笔钱」的隔离实验用。

    python tools/members_bulk.py status
    python tools/members_bulk.py disable-all     # 先备份，再全部停用
    python tools/members_bulk.py restore         # 用最近一次备份恢复
    python tools/members_bulk.py restore data/members-status-20261129-2330.json
    python tools/members_bulk.py balance 12      # 最近 12 小时的余额变化（默认 12）

停用只改 `members.status`，不删任何东西：Key、用量、门户账号、会话都还在，
恢复后原样可用。停用期间：

- 同学调 /v1/* 或 /gw/api/chat  → 403 member_disabled
- 同学登门户查用量             → 403「这个账号还没通过审批或被停用了」
- 管理接口不受影响（认的是 admin_token，不是成员状态）

想验证「余额还在掉就不是同学花的」，跑 disable-all，等一段时间看余额快照。
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
DB = BASE / "data" / "labai.db"
BACKUP_DIR = BASE / "data"


def connect() -> sqlite3.Connection:
    if not DB.exists():
        raise SystemExit(f"找不到数据库：{DB}")
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def rows() -> list[sqlite3.Row]:
    with connect() as c:
        return list(c.execute(
            "SELECT id, name, email, status FROM members ORDER BY created_at"))


def cmd_status() -> None:
    rs = rows()
    if not rs:
        print("还没有成员。")
        return
    print(f"{'状态':<10} {'姓名':<12} 邮箱")
    print("-" * 60)
    for r in rs:
        mark = "启用" if r["status"] == "active" else r["status"]
        print(f"{mark:<10} {r['name'] or '':<12} {r['email']}")
    n_on = sum(1 for r in rs if r["status"] == "active")
    print("-" * 60)
    print(f"共 {len(rs)} 人，其中启用 {n_on} 人")
    snaps = latest_backup()
    if snaps:
        print(f"最近一次备份：{snaps.name}")


def latest_backup() -> Path | None:
    files = sorted(BACKUP_DIR.glob("members-status-*.json"))
    return files[-1] if files else None


def cmd_disable_all() -> None:
    rs = rows()
    if not rs:
        print("还没有成员，没什么可停的。")
        return
    on = [r for r in rs if r["status"] == "active"]
    if not on:
        print("所有人本来就已经停了。要恢复请跑：python tools/members_bulk.py restore")
        return

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = BACKUP_DIR / f"members-status-{stamp}.json"
    # 备份「停用之前」的完整状态，恢复时按 id 一一对回去。
    # 只存 id + status 就够 —— 姓名邮箱不会因为这个实验变。
    payload = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "reason": "disable-all",
        "members": [{"id": r["id"], "name": r["name"], "email": r["email"],
                     "status": r["status"]} for r in rs],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已备份 {len(rs)} 人的状态 → {path.relative_to(BASE)}")

    with connect() as c:
        c.execute("UPDATE members SET status = 'disabled'")
        c.commit()
    print(f"已停用 {len(rs)} 人（原来启用 {len(on)} 人）。")
    print()
    print("现在同学调接口会拿到 403 member_disabled，门户也登不进去。")
    print("恢复：python tools/members_bulk.py restore")


def cmd_restore(target: str | None = None) -> None:
    path = Path(target) if target else latest_backup()
    if not path or not path.exists():
        raise SystemExit("没有备份文件。可以用 enable-all 全部启用，但那样会把本来就该停的人一起放开。")
    data = json.loads(path.read_text(encoding="utf-8"))
    saved = data.get("members") or []
    if not saved:
        raise SystemExit(f"{path.name} 里没有成员记录")

    with connect() as c:
        changed = 0
        for m in saved:
            cur = c.execute("SELECT status FROM members WHERE id = ?", (m["id"],)).fetchone()
            if cur is None:
                print(f"  跳过 {m.get('email')}（成员已被删）")
                continue
            if cur["status"] != m["status"]:
                c.execute("UPDATE members SET status = ? WHERE id = ?", (m["status"], m["id"]))
                changed += 1
        c.commit()

    print(f"已按 {path.name} 恢复，改动 {changed} 人。")
    print()
    cmd_status()


def cmd_enable_all() -> None:
    with connect() as c:
        n = c.execute("SELECT COUNT(*) FROM members WHERE status != 'active'").fetchone()[0]
        c.execute("UPDATE members SET status = 'active'")
        c.commit()
    print(f"已把 {n} 人全部启用（包括本来就该停用的，慎用）。")


def cmd_balance(hours: int = 12) -> None:
    """最近 N 小时的余额快照，按小时汇总扣了多少钱。

    做隔离实验时用这个看：全停了之后余额还在掉，就说明花的不是同学。
    """
    with connect() as c:
        rows = list(c.execute(
            "SELECT ts, balance FROM balance_snapshots ORDER BY id DESC LIMIT 2000"))
    if len(rows) < 2:
        print("快照还不够（至少两条才能算差值）。")
        return
    rows.reverse()
    cut = datetime.now().astimezone().timestamp() - hours * 3600
    rows = [r for r in rows
            if datetime.fromisoformat(r["ts"]).timestamp() >= cut] or rows[-2:]

    print(f"{'时间(北京)':<18} {'余额':>10} {'这段扣了':>10}")
    print("-" * 42)
    total = 0.0
    for prev, cur in zip(rows, rows[1:]):
        d = round(float(prev["balance"]) - float(cur["balance"]), 2)
        total += d
        t = datetime.fromisoformat(cur["ts"]).astimezone()
        flag = "  ←" if d > 0 else ""
        print(f"{t.strftime('%m-%d %H:%M:%S'):<18} {float(cur['balance']):>10.2f} "
              f"{('%.2f' % d) if d else '—':>10}{flag}")
    print("-" * 42)
    first = datetime.fromisoformat(rows[0]["ts"]).astimezone()
    last = datetime.fromisoformat(rows[-1]["ts"]).astimezone()
    span = (last - first).total_seconds() / 3600
    print(f"近 {span:.1f} 小时共扣 {total:.2f} 元，{len(rows)} 个快照点")
    if total > 0:
        print(f"平均每小时 {total / max(span, 0.01):.2f} 元")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()
    if cmd == "status":
        cmd_status()
    elif cmd == "disable-all":
        cmd_disable_all()
    elif cmd == "restore":
        cmd_restore(sys.argv[2] if len(sys.argv) > 2 else None)
    elif cmd == "enable-all":
        cmd_enable_all()
    elif cmd == "balance":
        cmd_balance(int(sys.argv[2]) if len(sys.argv) > 2 else 12)
    else:
        print(__doc__)
        raise SystemExit(2)


if __name__ == "__main__":
    main()

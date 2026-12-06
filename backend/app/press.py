"""本地印机模拟与可靠停机指令。

印机以固定速率生产（默认 10 份/业务分钟）。每个车间工单对应一条
:class:`production_runs` 记录，承载**单调递增、只增不减**的真实已印计数：

- 计数按虚拟业务时钟（:mod:`app.simclock`）与速率推算，含小数进位，停机点可精确复现；
- 暂停期间不生产，恢复时生产代 ``generation`` +1，用来识别陈旧停机指令；
- 停机指令（:class:`stop_commands`）独立于工单存续，原停止号可查询，回执可迟到/丢失，
  只有“生产代匹配且工单仍在运行”的指令才能真正停机，**绝不允许旧回执停错新生产代的机器**。
"""
from __future__ import annotations

import math
import sqlite3
from typing import Any

from . import simclock
from .audit import add_event
from .db import now_iso, query_all, query_one, transaction
from .errors import ApiError, conflict, not_found

DEFAULT_RATE = 10

PRESS_SEED = [
    ("P-01", "一号模拟印机"),
    ("P-02", "二号模拟印机"),
]


# ---------------------------------------------------------------------------
# 印机
# ---------------------------------------------------------------------------

def ensure_presses(conn: sqlite3.Connection) -> None:
    existing = query_one(conn, "SELECT COUNT(*) AS c FROM presses")["c"]
    if existing:
        return
    now = now_iso()
    for code, name in PRESS_SEED:
        conn.execute(
            "INSERT INTO presses (press_code, name, rate_per_minute, created_at) VALUES (?, ?, ?, ?)",
            (code, name, DEFAULT_RATE, now),
        )


def press_for_station(conn: sqlite3.Connection, station: str) -> dict[str, Any]:
    ensure_presses(conn)
    code = "P-02" if "02" in (station or "") else "P-01"
    press = query_one(conn, "SELECT * FROM presses WHERE press_code=?", (code,))
    return press or query_one(conn, "SELECT * FROM presses ORDER BY id LIMIT 1")


def _project(run: dict[str, Any], sim_now: float) -> dict[str, Any]:
    """纯读推算：给定当前业务分钟，返回（应计已印数, 小数进位, 是否已到量）。"""
    rate = int(run["rate_per_minute"])
    if run["status"] != "running":
        return {"printed": int(run["printed_total"]), "carry": float(run["fractional_carry"]),
                "reached": run["status"] == "completed"}
    elapsed = max(0.0, sim_now - float(run["last_sim_minutes"]))
    gross = elapsed * rate + float(run["fractional_carry"])
    whole = int(math.floor(gross + 1e-9))
    candidate = int(run["printed_total"]) + whole
    target = int(run["target_quantity"])
    if candidate >= target:
        return {"printed": target, "carry": 0.0, "reached": True}
    return {"printed": candidate, "carry": gross - whole, "reached": False}


def projected_count(conn: sqlite3.Connection, run: dict[str, Any]) -> int:
    """只读口径的当前已印数（不落库），供查询接口与界面实时显示。"""
    return _project(run, simclock.now_minutes(conn))["printed"]


def settle_run(conn: sqlite3.Connection, run: dict[str, Any]) -> dict[str, Any]:
    """把到当前业务分钟为止的产量结算入库。必须在调用方事务内执行。"""
    sim_now = simclock.now_minutes(conn)
    proj = _project(run, sim_now)
    if run["status"] == "running":
        if proj["reached"]:
            conn.execute(
                """UPDATE production_runs
                   SET printed_total=?, fractional_carry=0, status='completed',
                       completed_sim_minutes=?, updated_at=?
                   WHERE id=?""",
                (proj["printed"], sim_now, now_iso(), run["id"]),
            )
        else:
            conn.execute(
                "UPDATE production_runs SET printed_total=?, fractional_carry=?, last_sim_minutes=?, updated_at=? WHERE id=?",
                (proj["printed"], proj["carry"], sim_now, now_iso(), run["id"]),
            )
    return query_one(conn, "SELECT * FROM production_runs WHERE id=?", (run["id"],))


def create_run(conn: sqlite3.Connection, *, work_order: dict[str, Any], press: dict[str, Any]) -> dict[str, Any]:
    """车间领取许可、确认开工时建立生产运行（计数从 0 开始）。"""
    import json
    ensure_presses(conn)
    sim_now = simclock.now_minutes(conn)
    run_no = f"RUN-{work_order['id']:06d}"
    order = query_one(conn, "SELECT * FROM orders WHERE id=?", (work_order["order_id"],))
    # 变更后新稿应印数量可能小于订单总数（客户已接受部分旧稿）；优先取冻结快照数量。
    target = int(order["quantity"])
    if order["frozen_spec_json"]:
        frozen_qty = json.loads(order["frozen_spec_json"]).get("quantity")
        if isinstance(frozen_qty, int) and frozen_qty > 0:
            target = frozen_qty
    spec_version = query_one(
        conn, "SELECT spec_version FROM proof_versions WHERE id=?", (work_order["proof_version_id"],))["spec_version"]
    cur = conn.execute(
        """INSERT INTO production_runs
           (run_no, work_order_id, permit_id, order_id, press_id, spec_version, generation, status,
            rate_per_minute, target_quantity, printed_total, fractional_carry, last_sim_minutes,
            started_sim_minutes, wait_minutes, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, 1, 'running', ?, ?, 0, 0, ?, ?, 0, ?, ?)""",
        (run_no, work_order["id"], work_order["permit_id"], work_order["order_id"], press["id"],
         spec_version, int(press["rate_per_minute"]), target, sim_now, sim_now, now_iso(), now_iso()),
    )
    run_id = cur.lastrowid
    conn.execute("UPDATE work_orders SET press_id=? WHERE id=?", (press["id"], work_order["id"]))
    return query_one(conn, "SELECT * FROM production_runs WHERE id=?", (run_id,))


def get_run_by_wo(conn: sqlite3.Connection, work_order_id: int) -> dict[str, Any] | None:
    return query_one(conn, "SELECT * FROM production_runs WHERE work_order_id=?", (work_order_id,))


def pause_run(conn: sqlite3.Connection, run: dict[str, Any]) -> dict[str, Any]:
    run = settle_run(conn, run)
    if run["status"] == "running":
        sim_now = simclock.now_minutes(conn)
        conn.execute(
            "UPDATE production_runs SET status='paused', paused_sim_minutes=?, updated_at=? WHERE id=?",
            (sim_now, now_iso(), run["id"]),
        )
    return query_one(conn, "SELECT * FROM production_runs WHERE id=?", (run["id"],))


def resume_run(conn: sqlite3.Connection, run: dict[str, Any], *, user: dict[str, Any] | None = None,
               reason: str = "") -> dict[str, Any]:
    """恢复生产：累计等待分钟、生产代 +1，使任何在途旧停机指令自动失效。"""
    if run["status"] != "paused":
        raise conflict("RUN_NOT_PAUSED", f"生产运行当前为 {run['status']}，无需恢复")
    sim_now = simclock.now_minutes(conn)
    waited = sim_now - float(run["paused_sim_minutes"]) if run["paused_sim_minutes"] is not None else 0.0
    new_generation = int(run["generation"]) + 1
    conn.execute(
        """UPDATE production_runs
           SET status='running', generation=?, paused_sim_minutes=NULL, last_sim_minutes=?,
               wait_minutes=wait_minutes + ?, updated_at=?
           WHERE id=?""",
        (new_generation, sim_now, max(0.0, waited), now_iso(), run["id"]),
    )
    add_event(conn, "run_resumed", order_id=run["order_id"], user=user,
              detail={"run_no": run["run_no"], "new_generation": new_generation,
                      "wait_minutes_added": round(max(0.0, waited), 3), "reason": reason})
    return query_one(conn, "SELECT * FROM production_runs WHERE id=?", (run["id"],))


def complete_run(conn: sqlite3.Connection, run: dict[str, Any]) -> dict[str, Any]:
    run = settle_run(conn, run)
    if run["status"] != "completed":
        sim_now = simclock.now_minutes(conn)
        conn.execute(
            "UPDATE production_runs SET status='completed', completed_sim_minutes=?, updated_at=? WHERE id=?",
            (sim_now, now_iso(), run["id"]),
        )
    return query_one(conn, "SELECT * FROM production_runs WHERE id=?", (run["id"],))


# ---------------------------------------------------------------------------
# 可靠停机指令
# ---------------------------------------------------------------------------

def issue_stop(conn: sqlite3.Connection, *, work_order: dict[str, Any], revision_order_id: int | None,
               reason: str, user: dict[str, Any] | None = None) -> dict[str, Any]:
    """签发停机指令（不代表机器已停）。先结算当前产量，记录签发时生产代。"""
    run = get_run_by_wo(conn, work_order["id"])
    if not run:
        raise not_found("该工单没有模拟生产运行，无法停机")
    run = settle_run(conn, run)
    sim_now = simclock.now_minutes(conn)
    cur = conn.execute(
        """INSERT INTO stop_commands
           (stop_no, revision_order_id, work_order_id, order_id, press_id, run_generation, reason,
            issued_sim_minutes, status, delivery_attempts, created_at)
           VALUES ('', ?, ?, ?, ?, ?, ?, ?, 'issued', 0, ?)""",
        (revision_order_id, work_order["id"], work_order["order_id"], run["press_id"],
         run["generation"], reason, sim_now, now_iso()),
    )
    sid = cur.lastrowid
    stop_no = f"STP-{sid:06d}"
    conn.execute("UPDATE stop_commands SET stop_no=? WHERE id=?", (stop_no, sid))
    add_event(conn, "stop_issued", order_id=work_order["order_id"], user=user,
              detail={"stop_no": stop_no, "work_order": work_order["wo_no"], "run_generation": run["generation"],
                      "printed_at_issue": run["printed_total"], "reason": reason})
    return query_one(conn, "SELECT * FROM stop_commands WHERE id=?", (sid,))


def deliver_stop(conn: sqlite3.Connection, stop_id: int, *, lost: bool = False,
                 user: dict[str, Any] | None = None) -> dict[str, Any]:
    """模拟停机指令送达印机并尝试停机。

    - ``lost=True``：回执/指令丢失，仅增加投递次数，机器继续运行，指令保持 issued；
    - 生产代不匹配（工单已恢复到新一代）或工单已完工：指令置 obsolete，**不停机**；
    - 生产代匹配且运行中：结算产量后暂停，记录真实停机点 stopped_sequence，置 acked；
    - 重复送达已 acked 的指令：幂等返回原停机点。
    """
    stop = query_one(conn, "SELECT * FROM stop_commands WHERE id=?", (stop_id,))
    if not stop:
        raise not_found("停机指令不存在")
    sim_now = simclock.now_minutes(conn)
    conn.execute("UPDATE stop_commands SET delivery_attempts=delivery_attempts+1 WHERE id=?", (stop_id,))

    if lost:
        add_event(conn, "stop_delivery_lost", order_id=stop["order_id"], user=user,
                  detail={"stop_no": stop["stop_no"], "attempts": stop["delivery_attempts"] + 1})
        return query_one(conn, "SELECT * FROM stop_commands WHERE id=?", (stop_id,))

    if stop["status"] == "obsolete":
        return stop

    run = get_run_by_wo(conn, stop["work_order_id"])
    if not run:
        raise not_found("生产运行不存在")

    # 生产代已推进（机器恢复过）或工单已完工：旧回执一律失效，绝不能停错新一代机器
    if int(run["generation"]) != int(stop["run_generation"]) or run["status"] == "completed":
        conn.execute("UPDATE stop_commands SET status='obsolete' WHERE id=? AND status<>'obsolete'", (stop_id,))
        add_event(conn, "stop_obsolete", order_id=stop["order_id"], user=user,
                  detail={"stop_no": stop["stop_no"], "stop_generation": stop["run_generation"],
                          "current_generation": run["generation"], "run_status": run["status"]})
        return query_one(conn, "SELECT * FROM stop_commands WHERE id=?", (stop_id,))

    # 同生产代内重复送达已 acked 的指令：幂等返回原停机点，不重复停机
    if stop["status"] == "acked":
        return stop

    run = settle_run(conn, run)
    if run["status"] == "running":
        run = pause_run(conn, run)
    conn.execute(
        """UPDATE stop_commands
           SET status='acked', delivered_sim_minutes=?, stopped_sequence=?, acked_by=?, acked_at=?, ack_sim_minutes=?
           WHERE id=?""",
        (sim_now, run["printed_total"], user["id"] if user else None, now_iso(), sim_now, stop_id),
    )
    conn.execute(
        "UPDATE work_orders SET status='stopped', stopped_at=?, stop_reason=? WHERE id=? AND status='active'",
        (now_iso(), stop["reason"] or f"收到停机指令 {stop['stop_no']}", stop["work_order_id"]),
    )
    add_event(conn, "stop_acked", order_id=stop["order_id"], user=user,
              detail={"stop_no": stop["stop_no"], "stopped_sequence": run["printed_total"],
                      "work_order": query_one(conn, "SELECT wo_no FROM work_orders WHERE id=?",
                                              (stop["work_order_id"],))["wo_no"]})
    return query_one(conn, "SELECT * FROM stop_commands WHERE id=?", (stop_id,))


def query_stop(conn: sqlite3.Connection, stop_no: str) -> dict[str, Any]:
    """按原停止号查询指令状态与印机真实计数（指令丢失时用于排查与重投）。"""
    stop = query_one(conn, "SELECT * FROM stop_commands WHERE stop_no=?", (stop_no,))
    if not stop:
        raise not_found("停机指令号不存在")
    run = get_run_by_wo(conn, stop["work_order_id"])
    current_printed = projected_count(conn, run) if run else None
    return {**stop, "run_status": run["status"] if run else None,
            "run_generation_current": run["generation"] if run else None,
            "current_printed": current_printed}


def list_runs(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = query_all(
        conn,
        """SELECT r.*, p.press_code, p.name AS press_name, o.order_no, wo.wo_no
           FROM production_runs r
           JOIN presses p ON p.id=r.press_id
           JOIN orders o ON o.id=r.order_id
           JOIN work_orders wo ON wo.id=r.work_order_id
           ORDER BY r.id DESC""",
    )
    out = []
    for r in rows:
        d = dict(r)
        d["live_printed"] = projected_count(conn, r)
        out.append(d)
    return out


def serialize_run(conn: sqlite3.Connection, run: dict[str, Any]) -> dict[str, Any]:
    press = query_one(conn, "SELECT * FROM presses WHERE id=?", (run["press_id"],))
    return {
        "id": run["id"],
        "run_no": run["run_no"],
        "work_order_id": run["work_order_id"],
        "order_id": run["order_id"],
        "press_code": press["press_code"] if press else None,
        "press_name": press["name"] if press else None,
        "rate_per_minute": run["rate_per_minute"],
        "target_quantity": run["target_quantity"],
        "generation": run["generation"],
        "status": run["status"],
        "printed_total": run["printed_total"],
        "live_printed": projected_count(conn, run),
        "wait_minutes": round(float(run["wait_minutes"]), 3),
        "started_sim_minutes": round(float(run["started_sim_minutes"]), 3),
        "paused_sim_minutes": round(float(run["paused_sim_minutes"]), 3) if run["paused_sim_minutes"] is not None else None,
        "completed_sim_minutes": round(float(run["completed_sim_minutes"]), 3) if run["completed_sim_minutes"] is not None else None,
    }

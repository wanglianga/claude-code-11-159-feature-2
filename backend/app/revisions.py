"""开工后变更单（revision order）状态机。

与既有“规格变更（change_request）”不同，本模块面向**机器已经开印**后的改稿：
客户选择受影响工单、提交新文件与原因，系统保留原签样、原生产许可与真实已印计数，
变更单与原订单关联但**绝不覆盖旧工单**。

开发者在系统级二选一（不是客户按钮，存于 app_settings）：

- ``stop_first``：收到格式有效的变更即停机，再核价；停机点≈受理瞬间已印数。
- ``cap_first``：先给受“当前计数→订单总数”约束的最坏费用上限，客户接受上限才停机；
  估价期间已印数可能继续增长，最终明细按实际停止点核算，超过已接受上限不得开新稿。

两路都支持客户拒绝/撤回、查询停机结果、原稿恢复与新稿再签；未付/未授权部分不发新生产许可。
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from . import press, stock, storage
from .audit import add_event
from .db import now_iso, query_all, query_one, transaction
from .errors import ApiError, bad_request, conflict, forbidden, not_found

STRATEGY_KEY = "revision_stop_strategy"
DEFAULT_STRATEGY = "stop_first"
STRATEGIES = ("stop_first", "cap_first")

# 尚未完成授权、不允许派新稿占工单的中间状态
PRE_AUTH_STATUSES = ("requested", "cap_offered", "cap_accepted", "stopped", "settled")
TERMINAL_STATUSES = ("rejected", "withdrawn", "permitted")


# ---------------------------------------------------------------------------
# 策略设置（开发者/管理员级，非客户可选按钮）
# ---------------------------------------------------------------------------

def get_strategy(conn: sqlite3.Connection) -> str:
    row = query_one(conn, "SELECT value FROM app_settings WHERE key=?", (STRATEGY_KEY,))
    return row["value"] if row and row["value"] in STRATEGIES else DEFAULT_STRATEGY


def set_strategy(conn: sqlite3.Connection, user: dict[str, Any], strategy: str) -> str:
    if user["role"] != "service":
        raise forbidden("停机策略由系统/客服在后台设定，客户无需也不能选择")
    if strategy not in STRATEGIES:
        raise bad_request("BAD_STRATEGY", f"策略必须是 {STRATEGIES} 之一")
    now = now_iso()
    conn.execute(
        "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (STRATEGY_KEY, strategy, now),
    )
    add_event(conn, "revision_strategy_set", user=user, detail={"strategy": strategy})
    return strategy


# ---------------------------------------------------------------------------
# 读取与序列化
# ---------------------------------------------------------------------------

def get_revision(conn: sqlite3.Connection, rev_id: int) -> dict[str, Any]:
    row = query_one(conn, "SELECT * FROM revision_orders WHERE id=?", (rev_id,))
    if not row:
        raise not_found("开工后变更单不存在")
    return row


def _cost_rules(conn: sqlite3.Connection, order: dict[str, Any]) -> dict[str, int]:
    return {
        "unit_cost_fen": int(order["unit_cost_fen"] or 0),
        "plate_change_fee_fen": int(order["plate_change_fee_fen"] or 0),
        "new_unit_cost_fen": int(order["new_unit_cost_fen"] or order["unit_cost_fen"] or 0),
    }


def _active_revision(conn: sqlite3.Connection, order_id: int) -> dict[str, Any] | None:
    return query_one(
        conn,
        "SELECT * FROM revision_orders WHERE order_id=? AND status NOT IN ('rejected','withdrawn','permitted') "
        "ORDER BY id DESC LIMIT 1",
        (order_id,),
    )


def list_for_order(conn: sqlite3.Connection, order_id: int) -> list[dict[str, Any]]:
    return query_all(conn, "SELECT * FROM revision_orders WHERE order_id=? ORDER BY id", (order_id,))


def list_all(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = query_all(
        conn,
        """SELECT r.*, o.order_no, o.title AS order_title
           FROM revision_orders r JOIN orders o ON o.id=r.order_id ORDER BY r.id DESC""",
    )
    return [dict(r) for r in rows]


def serialize_revision(conn: sqlite3.Connection, rev: dict[str, Any]) -> dict[str, Any]:
    stop = query_one(conn, "SELECT * FROM stop_commands WHERE id=?", (rev["stop_command_id"],)) \
        if rev["stop_command_id"] else None
    run = query_one(conn, "SELECT * FROM production_runs WHERE work_order_id=?",
                    (rev["affected_work_order_id"],))
    wo = query_one(conn, "SELECT * FROM work_orders WHERE id=?", (rev["affected_work_order_id"],))
    new_file = query_one(conn, "SELECT * FROM files WHERE id=?", (rev["new_file_id"],)) if rev["new_file_id"] else None
    data = {
        "id": rev["id"],
        "revision_no": rev["revision_no"],
        "order_id": rev["order_id"],
        "customer_id": rev["customer_id"],
        "affected_work_order_id": rev["affected_work_order_id"],
        "wo_no": wo["wo_no"] if wo else None,
        "original_proof_version_id": rev["original_proof_version_id"],
        "reason": rev["reason"],
        "strategy": rev["strategy"],
        "status": rev["status"],
        "printed_at_request": rev["printed_at_request"],
        "stopped_sequence": rev["stopped_sequence"],
        "cost_rules": json.loads(rev["cost_rule_json"] or "{}"),
        "cap_amount_fen": rev["cap_amount_fen"],
        "cap_accepted_at": rev["cap_accepted_at"],
        "quote_id": rev["quote_id"],
        "final_amount_fen": rev["final_amount_fen"],
        "final_old_printed": rev["final_old_printed"],
        "final_new_quantity": rev["final_new_quantity"],
        "service_confirmed_at": rev["service_confirmed_at"],
        "customer_confirmed_at": rev["customer_confirmed_at"],
        "new_spec_version": rev["new_spec_version"],
        "new_proof_version_id": rev["new_proof_version_id"],
        "new_permit_id": rev["new_permit_id"],
        "rejection_note": rev["rejection_note"],
        "withdrawn_at": rev["withdrawn_at"],
        "created_at": rev["created_at"],
        "updated_at": rev["updated_at"],
        "handled_at": rev["handled_at"],
        "new_file": {
            "id": new_file["id"], "original_name": new_file["original_name"],
            "sha256": new_file["sha256"], "size_bytes": new_file["size_bytes"],
            "download_url": f"/api/files/{new_file['id']}/content?download=1",
        } if new_file else None,
        "stop_command": _serialize_stop(stop, run) if stop else None,
        "live_printed": press.projected_count(conn, run) if run else None,
    }
    if rev["quote_id"]:
        q = query_one(conn, "SELECT * FROM quotes WHERE id=?", (rev["quote_id"],))
        if q:
            data["final_quote"] = {
                "id": q["id"], "amount_fen": q["amount_fen"], "status": q["status"],
                "lines": json.loads(q["lines_json"]),
            }
    return data


def _serialize_stop(stop: dict[str, Any] | None, run: dict[str, Any] | None) -> dict[str, Any] | None:
    if not stop:
        return None
    return {
        "id": stop["id"], "stop_no": stop["stop_no"], "status": stop["status"],
        "run_generation": stop["run_generation"], "reason": stop["reason"],
        "stopped_sequence": stop["stopped_sequence"], "delivery_attempts": stop["delivery_attempts"],
        "issued_sim_minutes": round(float(stop["issued_sim_minutes"]), 3),
        "delivered_sim_minutes": round(float(stop["delivered_sim_minutes"]), 3)
        if stop["delivered_sim_minutes"] is not None else None,
        "acked_at": stop["acked_at"],
        "current_run_generation": run["generation"] if run else None,
        "current_run_status": run["status"] if run else None,
    }


# ---------------------------------------------------------------------------
# 客户提交开工后变更
# ---------------------------------------------------------------------------

def create_revision(conn: sqlite3.Connection, user: dict[str, Any], *, order_id: int,
                    work_order_id: int, reason: str, file_bytes: bytes, filename: str,
                    mime: str) -> dict[str, Any]:
    if user["role"] != "customer":
        raise forbidden("只有客户可以发起开工后变更")
    order = query_one(conn, "SELECT * FROM orders WHERE id=?", (order_id,))
    if not order:
        raise not_found("订单不存在")
    if order["customer_id"] != user["id"]:
        raise forbidden("只能对自己的订单发起变更")
    wo = query_one(conn, "SELECT * FROM work_orders WHERE id=?", (work_order_id,))
    if not wo or wo["order_id"] != order_id:
        raise bad_request("REVISION_BAD_WORK_ORDER", "受影响工单不存在或不属于该订单")
    if _active_revision(conn, order_id):
        raise conflict("REVISION_ALREADY_OPEN", "该订单已有进行中的开工后变更单，请先终结后再提")

    run = press.get_run_by_wo(conn, work_order_id)
    if not run:
        raise bad_request("REVISION_NO_RUN", "该工单尚未建立模拟生产运行")
    run = press.settle_run(conn, run)
    if run["status"] == "completed":
        raise conflict(
            "REVISION_RUN_COMPLETED",
            f"原稿已全部印完（实际印数 {run['printed_total']} 份），不能再按开工后变更停机；"
            "如需改稿请作为新订单或完工后另行处理",
            {"printed_total": run["printed_total"], "target_quantity": run["target_quantity"]},
        )
    original_proof = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (wo["proof_version_id"],))
    if not original_proof:
        raise not_found("原签样校样不存在")

    strategy = get_strategy(conn)
    with transaction(conn):
        # 先结算一次，得到“受理瞬间”的真实已印快照（计数只增不减）
        run = press.settle_run(conn, run)
        printed_at_request = int(run["printed_total"])
        now = now_iso()
        stored = storage.save_bytes(file_bytes, filename, mime)
        fcur = conn.execute(
            """INSERT INTO files (order_id, proof_version_id, storage_key, original_name, mime, size_bytes,
                                  sha256, kind, uploaded_by, created_at)
               VALUES (?, NULL, ?, ?, ?, ?, ?, 'proof', ?, ?)""",
            (order_id, stored.storage_key, filename, mime, stored.size_bytes, stored.sha256, user["id"], now),
        )
        file_id = fcur.lastrowid
        cur = conn.execute(
            """INSERT INTO revision_orders
               (revision_no, order_id, customer_id, affected_work_order_id, original_proof_version_id, reason,
                new_file_id, new_filename, new_file_sha, new_file_mime, strategy, status, printed_at_request,
                cost_rule_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("", order_id, user["id"], work_order_id, original_proof["id"], reason.strip(), file_id,
             filename, stored.sha256, mime, strategy, "requested", printed_at_request,
             json.dumps(_cost_rules(conn, order), ensure_ascii=False), now, now),
        )
        rev_id = cur.lastrowid
        revision_no = f"REV-{rev_id:06d}"
        conn.execute("UPDATE revision_orders SET revision_no=? WHERE id=?", (revision_no, rev_id))

        if strategy == "stop_first":
            # 路线一：格式有效即停机（指令可能迟到/丢失，机器状态以回执为准）
            stop = press.issue_stop(
                conn, work_order=wo, revision_order_id=rev_id,
                reason=f"开工后变更 {revision_no}：{reason.strip()}", user=user)
            conn.execute(
                "UPDATE revision_orders SET status='requested', stop_command_id=?, updated_at=? WHERE id=?",
                (stop["id"], now, rev_id))
        else:
            # 路线二：先核最坏费用上限，不立即停机；机器可能继续印
            cap = _compute_cap(conn, order, printed_at_request)
            conn.execute(
                "UPDATE revision_orders SET status='cap_offered', cap_amount_fen=?, updated_at=? WHERE id=?",
                (cap["cap_amount_fen"], now, rev_id))
            add_event(conn, "revision_cap_offered", order_id=order_id, user=user,
                      detail={"revision_no": revision_no, **cap, "printed_at_request": printed_at_request})

        add_event(conn, "revision_created", order_id=order_id, user=user,
                  detail={"revision_no": revision_no, "strategy": strategy, "work_order": wo["wo_no"],
                          "printed_at_request": printed_at_request, "new_file": filename,
                          "new_file_sha": stored.sha256[:16]})
        return serialize_revision(conn, get_revision(conn, rev_id))


def _compute_cap(conn: sqlite3.Connection, order: dict[str, Any], current_printed: int) -> dict[str, Any]:
    """最坏费用上限：在当前计数至订单总数区间内取最不利情形（整数分）。"""
    rules = _cost_rules(conn, order)
    total = int(order["quantity"])
    unit, plate, new_unit = rules["unit_cost_fen"], rules["plate_change_fee_fen"], rules["new_unit_cost_fen"]
    # 最不利：旧稿全部按实际成本计（k=total），且无旧稿可抵、新稿重印 total 份
    worst_old = total * unit
    worst_new = total * new_unit
    cap_amount = worst_old + plate + worst_new
    return {
        "cap_amount_fen": cap_amount,
        "current_printed": current_printed,
        "order_quantity": total,
        "basis": "worst_case: old<=total 按每份实际成本，新稿最多重印 total 份，加一次换版费",
        "components": {
            "worst_old_cost_fen": worst_old,
            "plate_change_fee_fen": plate,
            "worst_new_print_cost_fen": worst_new,
        },
        "rules": rules,
    }


# ---------------------------------------------------------------------------
# 路线二：客户接受最坏费用上限 → 才停机
# ---------------------------------------------------------------------------

def accept_cap(conn: sqlite3.Connection, user: dict[str, Any], rev_id: int) -> dict[str, Any]:
    rev = get_revision(conn, rev_id)
    order = query_one(conn, "SELECT * FROM orders WHERE id=?", (rev["order_id"],))
    if user["role"] != "customer" or order["customer_id"] != user["id"]:
        raise forbidden("只有订单客户本人可以接受费用上限")
    with transaction(conn):
        fresh = get_revision(conn, rev_id)
        if fresh["strategy"] != "cap_first":
            raise conflict("NOT_CAP_FIRST", "该变更单不是先核价上限路线，无需接受上限")
        if fresh["status"] != "cap_offered":
            raise conflict("CAP_NOT_OPEN", f"变更单当前状态 {fresh['status']}，不能接受上限")
        now = now_iso()
        wo = query_one(conn, "SELECT * FROM work_orders WHERE id=?", (fresh["affected_work_order_id"],))
        stop = press.issue_stop(
            conn, work_order=wo, revision_order_id=rev_id,
            reason=f"客户已接受费用上限，开工后变更 {fresh['revision_no']} 停机", user=user)
        conn.execute(
            "UPDATE revision_orders SET status='cap_accepted', cap_accepted_at=?, cap_accepted_by=?, "
            "stop_command_id=?, updated_at=? WHERE id=?",
            (now, user["id"], stop["id"], now, rev_id))
        add_event(conn, "revision_cap_accepted", order_id=order["id"], user=user,
                  detail={"revision_no": fresh["revision_no"], "cap_amount_fen": fresh["cap_amount_fen"],
                          "stop_no": stop["stop_no"]})
        return serialize_revision(conn, get_revision(conn, rev_id))


# ---------------------------------------------------------------------------
# 停机回执：可手动送达（模拟），可丢失；查询原停止号
# ---------------------------------------------------------------------------

def deliver_stop_receipt(conn: sqlite3.Connection, user: dict[str, Any], rev_id: int, *, lost: bool) -> dict[str, Any]:
    rev = get_revision(conn, rev_id)
    if not rev["stop_command_id"]:
        raise conflict("NO_STOP_COMMAND", "该变更单尚未签发停机指令")
    with transaction(conn):
        stop = press.deliver_stop(conn, rev["stop_command_id"], lost=lost, user=user)
        if stop["status"] == "acked":
            _mark_stopped(conn, rev, stop)
        return serialize_revision(conn, get_revision(conn, rev_id))


def deliver_stop_by_no(conn: sqlite3.Connection, user: dict[str, Any], stop_no: str, *, lost: bool) -> dict[str, Any]:
    """按原停止号投递回执（停机未知/丢失时重投），不依赖变更单状态。"""
    with transaction(conn):
        stop = press.query_stop(conn, stop_no)
        stop = press.deliver_stop(conn, stop["id"], lost=lost, user=user)
        if stop["revision_order_id"] and stop["status"] == "acked":
            rev = query_one(conn, "SELECT * FROM revision_orders WHERE id=?", (stop["revision_order_id"],))
            if rev:
                _mark_stopped(conn, rev, stop)
        return press.query_stop(conn, stop_no)


def _mark_stopped(conn: sqlite3.Connection, rev: dict[str, Any], stop: dict[str, Any]) -> None:
    if rev["status"] in ("stopped", "settled", "confirmed", "permitted"):
        return
    conn.execute(
        "UPDATE revision_orders SET status='stopped', stopped_sequence=?, updated_at=? WHERE id=?",
        (stop["stopped_sequence"], now_iso(), rev["id"]))
    add_event(conn, "revision_machine_stopped", order_id=rev["order_id"], user=None,
              detail={"revision_no": rev["revision_no"], "stop_no": stop["stop_no"],
                      "stopped_sequence": stop["stopped_sequence"]})


def query_stop_result(conn: sqlite3.Connection, rev_id: int) -> dict[str, Any]:
    rev = get_revision(conn, rev_id)
    if not rev["stop_command_id"]:
        return {"revision_no": rev["revision_no"], "stop_command": None}
    stop = press.query_stop(conn, query_one(
        conn, "SELECT stop_no FROM stop_commands WHERE id=?", (rev["stop_command_id"],))["stop_no"])
    return {"revision_no": rev["revision_no"], "stop_command": _serialize_stop(
        stop, press.get_run_by_wo(conn, rev["affected_work_order_id"]))}


# ---------------------------------------------------------------------------
# 结算：按实际停止点整数分核算；路线二校验不超已接受上限
# ---------------------------------------------------------------------------

def settle_revision(conn: sqlite3.Connection, user: dict[str, Any], rev_id: int) -> dict[str, Any]:
    if user["role"] != "service":
        raise forbidden("只有客服可以出具变更结算明细")
    rev = get_revision(conn, rev_id)
    order = query_one(conn, "SELECT * FROM orders WHERE id=?", (rev["order_id"],))
    with transaction(conn):
        fresh = get_revision(conn, rev_id)
        if fresh["status"] == "settled":
            # 幂等：双客服并发或重复结算时，不重复生成报价，直接返回既有结算
            return serialize_revision(conn, fresh)
        if fresh["status"] != "stopped":
            raise conflict("REVISION_NOT_STOPPED",
                           f"变更单当前状态 {fresh['status']}：须先确认机器已停机（停机回执 acked）才能结算")
        # 以停机指令记录的真实停止点为最终旧稿印数
        stop = query_one(conn, "SELECT * FROM stop_commands WHERE id=?", (fresh["stop_command_id"],))
        old_printed = int(stop["stopped_sequence"] or 0)
        rules = _cost_rules(conn, order)
        total = int(order["quantity"])
        # 客户已接受的旧稿部分交付可抵新稿（报废/隔离不抵）
        ledger = stock.order_ledger(conn, order["id"])
        accepted_old = int(ledger["old_good_delivered"])
        new_quantity = max(0, total - accepted_old)
        lines, amount = _build_final_lines(rules, old_printed, new_quantity, accepted_old)

        if fresh["strategy"] == "cap_first" and fresh["cap_amount_fen"] is not None:
            if amount > int(fresh["cap_amount_fen"]):
                raise conflict(
                    "FINAL_EXCEEDS_CAP",
                    f"实际停止点核算费用 {amount} 分已超过客户接受的上限 {fresh['cap_amount_fen']} 分；"
                    "不能据此开新稿，须重新与客户协商并取得授权",
                    {"final_amount_fen": amount, "cap_amount_fen": fresh["cap_amount_fen"],
                     "stopped_sequence": old_printed},
                )

        now = now_iso()
        existing_q = fresh["quote_id"]
        if existing_q:
            conn.execute("UPDATE quotes SET status='superseded' WHERE id=?", (existing_q,))
        from datetime import timedelta
        until = (datetime_from(now) + timedelta(days=30)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        qcur = conn.execute(
            """INSERT INTO quotes (order_id, kind, change_request_id, lines_json, amount_fen, status, note,
                                   valid_from, valid_until, created_by, created_at)
               VALUES (?, 'change', ?, ?, ?, 'open', ?, ?, ?, ?, ?)""",
            (order["id"], None, json.dumps(lines, ensure_ascii=False), amount,
             f"开工后变更 {fresh['revision_no']} 按实际停止点结算", now, until, user["id"], now),
        )
        conn.execute(
            """UPDATE revision_orders
               SET status='settled', quote_id=?, final_amount_fen=?, final_old_printed=?, final_new_quantity=?,
                   stopped_sequence=?, updated_at=?, handled_at=?
               WHERE id=?""",
            (qcur.lastrowid, amount, old_printed, new_quantity, old_printed, now, now, rev_id),
        )
        add_event(conn, "revision_settled", order_id=order["id"], user=user,
                  detail={"revision_no": fresh["revision_no"], "final_amount_fen": amount,
                          "old_printed": old_printed, "new_quantity": new_quantity,
                          "accepted_old_delivery": accepted_old, "lines": lines,
                          "within_cap": fresh["cap_amount_fen"] is None or amount <= int(fresh["cap_amount_fen"])})
        return serialize_revision(conn, get_revision(conn, rev_id))


def datetime_from(iso: str):
    from datetime import datetime
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def _build_final_lines(rules: dict[str, int], old_printed: int, new_quantity: int,
                       accepted_old: int) -> tuple[list[dict[str, int]], int]:
    old_cost = old_printed * rules["unit_cost_fen"]
    plate = rules["plate_change_fee_fen"]
    new_cost = new_quantity * rules["new_unit_cost_fen"]
    lines = [
        {"name": f"已印旧稿 {old_printed} 份 × 实际成本 {rules['unit_cost_fen']} 分/份",
         "amount_fen": old_cost},
        {"name": "换版费（一次性）", "amount_fen": plate},
        {"name": f"新稿印制 {new_quantity} 份 × {rules['new_unit_cost_fen']} 分/份"
                 + (f"（已扣客户接受旧稿 {accepted_old} 份）" if accepted_old else ""),
         "amount_fen": new_cost},
    ]
    return lines, old_cost + plate + new_cost


# ---------------------------------------------------------------------------
# 双方确认费用与待处理旧品；未付/未授权不发新生产许可
# ---------------------------------------------------------------------------

def confirm_revision(conn: sqlite3.Connection, user: dict[str, Any], rev_id: int, party: str) -> dict[str, Any]:
    rev = get_revision(conn, rev_id)
    order = query_one(conn, "SELECT * FROM orders WHERE id=?", (rev["order_id"],))
    with transaction(conn):
        fresh = get_revision(conn, rev_id)
        if fresh["status"] not in ("settled", "confirmed"):
            raise conflict("REVISION_NOT_SETTLED", "须先由客服按实际停止点出具结算明细后才能确认")
        now = now_iso()
        if party == "service":
            if user["role"] != "service":
                raise forbidden("客服确认只能由客服办理")
            conn.execute("UPDATE revision_orders SET service_confirmed_at=COALESCE(service_confirmed_at,?), "
                         "service_confirmed_by=?, updated_at=? WHERE id=?",
                         (now, user["id"], now, rev_id))
            add_event(conn, "revision_service_confirmed", order_id=order["id"], user=user,
                      detail={"revision_no": fresh["revision_no"], "final_amount_fen": fresh["final_amount_fen"]})
        elif party == "customer":
            if user["role"] != "customer" or order["customer_id"] != user["id"]:
                raise forbidden("客户确认只能由订单客户本人办理")
            conn.execute("UPDATE revision_orders SET customer_confirmed_at=COALESCE(customer_confirmed_at,?), "
                         "customer_confirmed_by=?, updated_at=? WHERE id=?",
                         (now, user["id"], now, rev_id))
            # 客户确认即接受结算报价
            if fresh["quote_id"]:
                conn.execute("UPDATE quotes SET status='accepted', accepted_at=? WHERE id=? AND status='open'",
                             (now, fresh["quote_id"]))
            add_event(conn, "revision_customer_confirmed", order_id=order["id"], user=user,
                      detail={"revision_no": fresh["revision_no"], "final_amount_fen": fresh["final_amount_fen"]})
        else:
            raise bad_request("BAD_PARTY", "party 必须是 service 或 customer")

        fresh = get_revision(conn, rev_id)
        if fresh["service_confirmed_at"] and fresh["customer_confirmed_at"] and fresh["status"] == "settled":
            _authorize_new_spec(conn, fresh, user)
        return serialize_revision(conn, get_revision(conn, rev_id))


def _authorize_new_spec(conn: sqlite3.Connection, rev: dict[str, Any], actor: dict[str, Any]) -> None:
    """双方齐认后才升级规格、终结旧规格，开放新稿双审与新许可（授权闸门）。"""
    order = query_one(conn, "SELECT * FROM orders WHERE id=?", (rev["order_id"],))
    new_version = int(order["spec_version"]) + 1
    base = json.loads(order["frozen_spec_json"]) if order["frozen_spec_json"] else {}
    new_qty = int(rev["final_new_quantity"])
    original_quantity = base.get("original_quantity", order["quantity"])
    frozen = {
        **base,
        "original_quantity": original_quantity,  # 客户应得总数（不被报废/隔离削减）
        "quantity": new_qty,                     # 新稿还需印制数量（已扣客户接受的旧稿交付）
        "spec_version": new_version,
        "revision_order_id": rev["id"],
        "revision_no": rev["revision_no"],
        "final_amount_fen": rev["final_amount_fen"],
        "final_old_printed": rev["final_old_printed"],
        "authorized_at": now_iso(),
    }
    conn.execute(
        "UPDATE orders SET spec_version=?, quantity=?, frozen_spec_json=?, status='in_review', updated_at=? WHERE id=?",
        (new_version, new_qty, json.dumps(frozen, ensure_ascii=False), now_iso(), order["id"]),
    )
    conn.execute("UPDATE revision_orders SET status='confirmed', new_spec_version=?, updated_at=? WHERE id=?",
                 (new_version, now_iso(), rev["id"]))
    # 终结旧规格的校样/审批/许可/工单（旧工单保留 stopped 记录，不删除）
    from .workflow import _invalidate_old_spec
    _invalidate_old_spec(conn, order["id"], new_version, user=actor,
                         reason=f"开工后变更 {rev['revision_no']} 已双方确认，切换新规格 v{new_version}")
    add_event(conn, "revision_authorized", order_id=order["id"], user=actor,
              detail={"revision_no": rev["revision_no"], "new_spec_version": new_version,
                      "new_quantity": new_qty, "final_amount_fen": rev["final_amount_fen"]})


# ---------------------------------------------------------------------------
# 拒绝 / 撤回：未失效的停机指令作废，已停机则恢复原稿
# ---------------------------------------------------------------------------

def _terminate(conn: sqlite3.Connection, rev: dict[str, Any], *, status: str, user: dict[str, Any],
               note: str) -> dict[str, Any]:
    now = now_iso()
    # 所有未 acked 的停机指令立即作废，避免迟到回执误停仍在运行的原稿机器
    if rev["stop_command_id"]:
        conn.execute(
            "UPDATE stop_commands SET status='obsolete' WHERE id=? AND status IN ('issued','delivered')",
            (rev["stop_command_id"],))
    # 若机器已停（acked/paused），恢复原稿生产，生产代 +1 使任何旧回执失效
    run = press.get_run_by_wo(conn, rev["affected_work_order_id"])
    resumed = False
    wait_minutes = None
    if run and run["status"] == "paused":
        run = press.resume_run(conn, run, user=user, reason=f"变更 {status}，恢复原稿生产")
        resumed = True
        wait_minutes = run["wait_minutes"]
        conn.execute(
            "UPDATE work_orders SET status='active', stopped_at=NULL, stop_reason='' WHERE id=? AND status='stopped'",
            (rev["affected_work_order_id"],))
    if status == "withdrawn":
        conn.execute("UPDATE revision_orders SET status='withdrawn', withdrawn_at=?, updated_at=? WHERE id=?",
                     (now, now, rev["id"]))
    else:
        conn.execute("UPDATE revision_orders SET status='rejected', rejection_note=?, rejected_by=?, "
                     "updated_at=?, handled_at=? WHERE id=?",
                     (note.strip(), user["id"], now, now, rev["id"]))
    add_event(conn, "revision_terminated", order_id=rev["order_id"], user=user,
              detail={"revision_no": rev["revision_no"], "outcome": status, "resumed_original": resumed,
                      "wait_minutes": wait_minutes, "note": note})
    return serialize_revision(conn, get_revision(conn, rev["id"]))


def reject_revision(conn: sqlite3.Connection, user: dict[str, Any], rev_id: int, note: str) -> dict[str, Any]:
    if user["role"] != "service":
        raise forbidden("只有客服可以驳回变更单")
    rev = get_revision(conn, rev_id)
    with transaction(conn):
        fresh = get_revision(conn, rev_id)
        if fresh["status"] not in ("requested", "cap_offered", "cap_accepted", "stopped"):
            raise conflict("REVISION_NOT_OPEN", f"变更单当前状态 {fresh['status']}，不能驳回")
        return _terminate(conn, fresh, status="rejected", user=user, note=note or "客服评估后驳回变更")


def withdraw_revision(conn: sqlite3.Connection, user: dict[str, Any], rev_id: int) -> dict[str, Any]:
    rev = get_revision(conn, rev_id)
    order = query_one(conn, "SELECT * FROM orders WHERE id=?", (rev["order_id"],))
    if user["role"] != "customer" or order["customer_id"] != user["id"]:
        raise forbidden("只有订单客户本人可以撤回变更单")
    with transaction(conn):
        fresh = get_revision(conn, rev_id)
        if fresh["status"] not in ("requested", "cap_offered", "cap_accepted", "stopped"):
            raise conflict("REVISION_NOT_OPEN", f"变更单当前状态 {fresh['status']}，不能撤回")
        return _terminate(conn, fresh, status="withdrawn", user=user, note="客户撤回变更")


def decline_revision(conn: sqlite3.Connection, user: dict[str, Any], rev_id: int, note: str) -> dict[str, Any]:
    """客户拒绝费用/上限：可在 cap_offered/cap_accepted/stopped/settled 阶段发起，终结变更并恢复原稿。"""
    rev = get_revision(conn, rev_id)
    order = query_one(conn, "SELECT * FROM orders WHERE id=?", (rev["order_id"],))
    if user["role"] != "customer" or order["customer_id"] != user["id"]:
        raise forbidden("只有订单客户本人可以拒绝变更费用")
    with transaction(conn):
        fresh = get_revision(conn, rev_id)
        if fresh["status"] not in ("cap_offered", "cap_accepted", "stopped", "settled"):
            raise conflict("REVISION_NOT_OPEN", f"变更单当前状态 {fresh['status']}，不能拒绝费用")
        if fresh["quote_id"]:
            conn.execute("UPDATE quotes SET status='superseded' WHERE id=? AND status='open'", (fresh["quote_id"],))
        return _terminate(conn, fresh, status="rejected", user=user,
                          note=note or "客户拒绝变更费用，恢复原稿")


def restore_original(conn: sqlite3.Connection, user: dict[str, Any], rev_id: int) -> dict[str, Any]:
    """显式恢复原稿生产（针对已停机且变更被拒/撤回的工单）。"""
    rev = get_revision(conn, rev_id)
    if user["role"] not in ("service", "workshop"):
        raise forbidden("只有客服或车间可以恢复原稿生产")
    with transaction(conn):
        run = press.get_run_by_wo(conn, rev["affected_work_order_id"])
        if not run:
            raise not_found("生产运行不存在")
        if run["status"] != "paused":
            raise conflict("RUN_NOT_PAUSED", f"生产运行当前为 {run['status']}，无需恢复")
        run = press.resume_run(conn, run, user=user, reason=f"手动恢复原稿（变更 {rev['revision_no']}）")
        conn.execute(
            "UPDATE work_orders SET status='active', stopped_at=NULL, stop_reason='' WHERE id=? AND status='stopped'",
            (rev["affected_work_order_id"],))
        return serialize_revision(conn, get_revision(conn, rev_id))


# ---------------------------------------------------------------------------
# 新稿再签：新许可签发后回写变更单
# ---------------------------------------------------------------------------

def note_new_permit(conn: sqlite3.Connection, order_id: int, permit: dict[str, Any]) -> None:
    """新规格双审齐签发放许可时回写变更单（在调用方事务内）。"""
    rev = query_one(
        conn,
        "SELECT * FROM revision_orders WHERE order_id=? AND status IN ('confirmed','permitted') ORDER BY id DESC LIMIT 1",
        (order_id,),
    )
    if not rev:
        return
    proof = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (permit["proof_version_id"],))
    conn.execute(
        "UPDATE revision_orders SET status='permitted', new_permit_id=?, new_proof_version_id=?, updated_at=? WHERE id=?",
        (permit["id"], permit["proof_version_id"], now_iso(), rev["id"]),
    )
    add_event(conn, "revision_new_permit", order_id=order_id, user=None,
              detail={"revision_no": rev["revision_no"], "permit_no": permit["permit_no"],
                      "proof_version_id": permit["proof_version_id"],
                      "spec_version": proof["spec_version"] if proof else permit["spec_version"]})


def unauthorized_revision_blocks(conn: sqlite3.Connection, order_id: int) -> dict[str, Any] | None:
    """返回阻止该订单派新稿的未授权变更单（若有）。"""
    rev = _active_revision(conn, order_id)
    if rev and rev["status"] in PRE_AUTH_STATUSES:
        return rev
    return None

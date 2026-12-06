"""旧品处置与订单数量台账。

车间可对停工后真实印出的旧稿件提出三种处置，全部带数量与批准依据：

- ``scrap`` 报废：车间/客服发起，**客服批准**；
- ``partial_delivery`` 客户接受旧稿部分交付：发起后由**客户本人批准**才算数；
- ``quarantine`` 隔离待定：车间/客服发起，**客服批准**。

数量台账把订单总数分列：旧稿合格交付、新稿合格交付、废品、隔离待定、未做。
报废与隔离只登记实物去向，**绝不从客户应得数量中扣减**；客户应得始终等于订单数量，
未做 = 应得 − 旧稿合格交付 − 新稿合格交付。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from .audit import add_event
from .db import now_iso, query_all, query_one, transaction
from .errors import bad_request, conflict, forbidden, not_found

SERVICE_APPROVED_KINDS = ("scrap", "quarantine")
CUSTOMER_APPROVED_KINDS = ("partial_delivery",)
ALL_KINDS = SERVICE_APPROVED_KINDS + CUSTOMER_APPROVED_KINDS

KIND_LABEL = {
    "scrap": "报废",
    "partial_delivery": "客户接受旧稿部分交付",
    "quarantine": "隔离待定",
}


def _load_relations(conn: sqlite3.Connection, order_id: int, work_order_id: int,
                    proof_version_id: int) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    order = query_one(conn, "SELECT * FROM orders WHERE id=?", (order_id,))
    if not order:
        raise not_found("订单不存在")
    wo = query_one(conn, "SELECT * FROM work_orders WHERE id=?", (work_order_id,))
    if not wo or wo["order_id"] != order_id:
        raise bad_request("DISPOSITION_BAD_WORK_ORDER", "工单与订单不匹配")
    proof = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (proof_version_id,))
    if not proof or proof["order_id"] != order_id:
        raise bad_request("DISPOSITION_BAD_PROOF", "校样与订单不匹配")
    return order, wo, proof


def propose_disposition(conn: sqlite3.Connection, user: dict[str, Any], *, order_id: int,
                        work_order_id: int, proof_version_id: int, revision_order_id: int | None,
                        kind: str, quantity: int, note: str) -> dict[str, Any]:
    if kind not in ALL_KINDS:
        raise bad_request("DISPOSITION_BAD_KIND", f"处置类型必须是 {ALL_KINDS} 之一")
    if user["role"] not in ("workshop", "service"):
        raise forbidden("只有车间或客服可以发起旧品处置")
    quantity = int(quantity)
    if quantity <= 0:
        raise bad_request("DISPOSITION_BAD_QTY", "处置数量必须大于 0")
    order, wo, proof = _load_relations(conn, order_id, work_order_id, proof_version_id)

    with transaction(conn):
        # 数量依据：该工单（该版校样）真实印出且尚未被处置的份数
        run = query_one(conn, "SELECT * FROM production_runs WHERE work_order_id=?", (work_order_id,))
        printed = int(run["printed_total"]) if run else 0
        used = query_one(
            conn,
            "SELECT COALESCE(SUM(quantity),0) AS s FROM stock_dispositions "
            "WHERE work_order_id=? AND status IN ('proposed','approved')",
            (work_order_id,),
        )["s"]
        available = printed - int(used)
        if quantity > available:
            raise conflict(
                "DISPOSITION_EXCEEDS_PRINTED",
                f"该工单真实印出 {printed} 份，已登记处置 {int(used)} 份，可处置 {max(0, available)} 份，"
                "不能登记超过真实印数的处置",
                {"printed": printed, "already_in_disposition": int(used), "available": max(0, available)},
            )
        now = now_iso()
        cur = conn.execute(
            """INSERT INTO stock_dispositions
               (order_id, revision_order_id, work_order_id, proof_version_id, kind, quantity, status,
                requested_by, approver_role, note, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 'proposed', ?, ?, ?, ?)""",
            (order_id, revision_order_id, work_order_id, proof_version_id, kind, quantity,
             user["id"], "customer" if kind in CUSTOMER_APPROVED_KINDS else "service", note.strip(), now),
        )
        disp_id = cur.lastrowid
        add_event(conn, "disposition_proposed", order_id=order_id, user=user,
                  detail={"disposition_id": disp_id, "kind": kind, "quantity": quantity,
                          "work_order": wo["wo_no"], "note": note.strip()})
        return query_one(conn, "SELECT * FROM stock_dispositions WHERE id=?", (disp_id,))


def decide_disposition(conn: sqlite3.Connection, user: dict[str, Any], disp_id: int,
                       decision: str, note: str) -> dict[str, Any]:
    disp = query_one(conn, "SELECT * FROM stock_dispositions WHERE id=?", (disp_id,))
    if not disp:
        raise not_found("处置记录不存在")
    if disp["status"] != "proposed":
        raise conflict("DISPOSITION_HANDLED", f"该处置已为 {disp['status']} 状态")
    order = query_one(conn, "SELECT * FROM orders WHERE id=?", (disp["order_id"],))
    kind = disp["kind"]
    if kind in CUSTOMER_APPROVED_KINDS:
        if user["role"] != "customer" or order["customer_id"] != user["id"]:
            raise forbidden("旧稿部分交付必须由订单客户本人接受或拒绝")
    else:
        if user["role"] != "service":
            raise forbidden("报废与隔离待定必须由客服批准")
    if decision not in ("approve", "reject"):
        raise bad_request("DISPOSITION_BAD_DECISION", "decision 必须是 approve 或 reject")

    with transaction(conn):
        now = now_iso()
        new_status = "approved" if decision == "approve" else "rejected"
        conn.execute(
            "UPDATE stock_dispositions SET status=?, approved_by=?, approver_role=?, note=?, handled_at=? WHERE id=?",
            (new_status, user["id"], user["role"],
             (disp["note"] + ("｜" + note.strip() if note.strip() else "")).strip("｜"), now, disp_id),
        )
        add_event(conn, "disposition_decided", order_id=order["id"], user=user,
                  detail={"disposition_id": disp_id, "kind": kind, "quantity": disp["quantity"],
                          "decision": new_status, "note": note.strip()})
        return query_one(conn, "SELECT * FROM stock_dispositions WHERE id=?", (disp_id,))


def list_dispositions(conn: sqlite3.Connection, order_id: int) -> list[dict[str, Any]]:
    return query_all(
        conn,
        """SELECT d.*, u.display_name AS approver_name, ru.display_name AS requester_name, wo.wo_no
           FROM stock_dispositions d
           LEFT JOIN users u ON u.id=d.approved_by
           LEFT JOIN users ru ON ru.id=d.requested_by
           JOIN work_orders wo ON wo.id=d.work_order_id
           WHERE d.order_id=? ORDER BY d.id""",
        (order_id,),
    )


def order_ledger(conn: sqlite3.Connection, order_id: int) -> dict[str, Any]:
    """订单数量台账：旧稿/新稿合格交付、废品、隔离、未做分列；报废不减客户应得。"""
    order = query_one(conn, "SELECT * FROM orders WHERE id=?", (order_id,))
    if not order:
        raise not_found("订单不存在")
    current_spec = int(order["spec_version"])
    # 客户应得总数：优先取冻结快照里的原始总数（变更后 orders.quantity 变为新稿待印数）
    owed = int(order["quantity"])
    if order["frozen_spec_json"]:
        import json as _json
        original = _json.loads(order["frozen_spec_json"]).get("original_quantity")
        if isinstance(original, int) and original > 0:
            owed = original

    # 旧工单：被任一开工后变更单关联的工单，或规格版本早于当前版本的工单
    old_wo_ids = {r["affected_work_order_id"] for r in query_all(
        conn, "SELECT affected_work_order_id FROM revision_orders WHERE order_id=?", (order_id,))}
    # 旧校样：旧工单上的校样，或规格版本早于当前版本的校样（结算时规格尚未升级也能正确识别）
    if old_wo_ids:
        placeholders = ",".join("?" for _ in old_wo_ids)
        old_rows = query_all(
            conn,
            f"""SELECT DISTINCT pv.id FROM proof_versions pv
                WHERE pv.order_id=? AND (
                  pv.spec_version < ?
                  OR pv.id IN (SELECT proof_version_id FROM work_orders WHERE id IN ({placeholders}))
                )""",
            (order_id, current_spec, *old_wo_ids),
        )
    else:
        old_rows = query_all(
            conn, "SELECT id FROM proof_versions WHERE order_id=? AND spec_version<?",
            (order_id, current_spec))
    old_proof_ids = {p["id"] for p in old_rows}
    all_proof_ids = {p["id"] for p in query_all(
        conn, "SELECT id FROM proof_versions WHERE order_id=?", (order_id,))}
    new_proof_ids = all_proof_ids - old_proof_ids

    runs = query_all(conn, "SELECT * FROM production_runs WHERE order_id=? ORDER BY id", (order_id,))
    old_printed = sum(
        int(r["printed_total"]) for r in runs
        if r["work_order_id"] in old_wo_ids or int(r["spec_version"]) < current_spec)
    new_printed = sum(
        int(r["printed_total"]) for r in runs
        if r["work_order_id"] not in old_wo_ids and int(r["spec_version"]) >= current_spec)

    disps = query_all(conn, "SELECT * FROM stock_dispositions WHERE order_id=? AND status='approved'", (order_id,))
    scrap = sum(int(d["quantity"]) for d in disps if d["kind"] == "scrap")
    quarantine = sum(int(d["quantity"]) for d in disps if d["kind"] == "quarantine")
    old_delivered = sum(int(d["quantity"]) for d in disps
                        if d["kind"] == "partial_delivery" and d["proof_version_id"] in old_proof_ids)
    new_delivered = sum(int(d["quantity"]) for d in disps
                        if d["kind"] == "partial_delivery" and d["proof_version_id"] in new_proof_ids)
    # 新稿完工后其印出即视为合格新稿（若已显式登记交付则取较大值，避免重复减）
    new_good = max(new_printed, new_delivered)
    pending_disposition = max(0, old_printed - scrap - quarantine - old_delivered)
    delivered_total = old_delivered + new_good
    not_made = max(0, owed - delivered_total)
    return {
        "order_id": order_id,
        "owed_quantity": owed,
        "old_printed": old_printed,
        "old_good_delivered": old_delivered,
        "new_printed": new_printed,
        "new_good_delivered": new_good,
        "scrap": scrap,
        "quarantine": quarantine,
        "old_pending_disposition": pending_disposition,
        "delivered_total": delivered_total,
        "not_made": not_made,
        "scrap_does_not_reduce_owed": True,
    }


def serialize_disposition(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "order_id": row["order_id"],
        "revision_order_id": row["revision_order_id"],
        "work_order_id": row["work_order_id"],
        "wo_no": row.get("wo_no"),
        "proof_version_id": row["proof_version_id"],
        "kind": row["kind"],
        "kind_label": KIND_LABEL.get(row["kind"], row["kind"]),
        "quantity": row["quantity"],
        "status": row["status"],
        "approver_role": row["approver_role"],
        "approver_name": row.get("approver_name"),
        "requester_name": row.get("requester_name"),
        "note": row["note"],
        "created_at": row["created_at"],
        "handled_at": row["handled_at"],
    }

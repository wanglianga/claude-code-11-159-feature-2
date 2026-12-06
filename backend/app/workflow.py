"""印刷订单业务工作流：所有跨表状态变更都在显式写事务内完成。

核心不变量：
1. 报价以整数分保存，客户接受后订单规格冻结；改规格必须走变更申请并接受变更报价，
   接受瞬间 spec_version +1，旧规格的许可/工单/批准全部失效或停工。
2. 每个校样版本有独立身份（proof_uuid + version_no）与内容摘要；同名新上传也是新版本。
3. 内审与客户审批是两条独立任务；只有“同一当前版本 + 两条任务均 approved 且 valid=1”
   才在事务内生成唯一生产许可。“已查看”只写 viewed_at，永不构成批准。
4. 新版本取代旧版本时：未完成请求撤回（withdrawn），旧批准置 valid=0。
5. 车间领取用条件 UPDATE 保证一个许可只能被一个工作站领取一次；领取即记录操作者与开工时刻。
6. 已开工工单不允许直接换稿；规格变更/取消经受理后自动停工旧工单，新稿走全新双审与领取。
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from . import storage
from . import press
from .audit import add_event
from .db import now_iso, query_all, query_one, transaction
from .errors import ApiError, bad_request, conflict, forbidden, not_found
from .serializers import canonical_spec_hash, serialize_order, serialize_proof


# ---------------------------------------------------------------------------
# 通用辅助
# ---------------------------------------------------------------------------

def get_user(conn: sqlite3.Connection, user_id: int) -> dict[str, Any]:
    u = query_one(conn, "SELECT * FROM users WHERE id=?", (user_id,))
    if not u:
        raise not_found("用户不存在")
    return u


def get_order(conn: sqlite3.Connection, order_id: int) -> dict[str, Any]:
    o = query_one(conn, "SELECT * FROM orders WHERE id=?", (order_id,))
    if not o:
        raise not_found("订单不存在")
    return o


def require_order_access(user: dict[str, Any], order: dict[str, Any]) -> None:
    if user["role"] == "customer" and order["customer_id"] != user["id"]:
        raise forbidden("只能访问自己的订单")


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def quote_valid_until(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _mark_quote_expired_if_needed(conn: sqlite3.Connection, quote: dict[str, Any]) -> None:
    if quote["status"] == "open" and quote["valid_until"] < now_iso():
        conn.execute("UPDATE quotes SET status='expired' WHERE id=? AND status='open'", (quote["id"],))
        quote["status"] = "expired"


# ---------------------------------------------------------------------------
# 订单创建
# ---------------------------------------------------------------------------

def create_order(conn: sqlite3.Connection, user: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    if user["role"] != "customer":
        raise forbidden("只有客户可以提交订单需求")
    now = now_iso()
    with transaction(conn):
        cur = conn.execute(
            """INSERT INTO orders
               (order_no, customer_id, title, paper, size_label, size_mm, sides, quantity,
                delivery_date, notes, status, spec_version, created_at, updated_at)
               VALUES ('', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_quote', 1, ?, ?)""",
            (user["id"], payload["title"].strip(), payload["paper"].strip(), payload["size_label"].strip(),
             payload["size_mm"].strip(), payload["sides"], int(payload["quantity"]),
             payload["delivery_date"], payload.get("notes", "").strip(), now, now),
        )
        oid = cur.lastrowid
        order_no = f"ORD-{oid:06d}"
        conn.execute("UPDATE orders SET order_no=? WHERE id=?", (order_no, oid))
        add_event(conn, "order_created", order_id=oid, user=user,
                  detail={"title": payload["title"], "paper": payload["paper"], "size": payload["size_label"],
                          "sides": payload["sides"], "quantity": payload["quantity"],
                          "delivery_date": payload["delivery_date"]})
        order = get_order(conn, oid)
    return serialize_order(conn, order)


def list_orders(conn: sqlite3.Connection, user: dict[str, Any], status: str | None = None) -> list[dict[str, Any]]:
    if user["role"] == "customer":
        rows = query_all(conn, "SELECT * FROM orders WHERE customer_id=? ORDER BY id DESC", (user["id"],))
    else:
        sql = "SELECT * FROM orders"
        params: tuple[Any, ...] = ()
        if status:
            sql += " WHERE status=?"
            params = (status,)
        sql += " ORDER BY id DESC"
        rows = query_all(conn, sql, params)
    if status and user["role"] == "customer":
        rows = [r for r in rows if r["status"] == status]
    return [serialize_order(conn, r, detailed=False) for r in rows]


def order_detail(conn: sqlite3.Connection, user: dict[str, Any], order_id: int) -> dict[str, Any]:
    order = get_order(conn, order_id)
    require_order_access(user, order)
    return serialize_order(conn, order)


# ---------------------------------------------------------------------------
# 报价
# ---------------------------------------------------------------------------

def create_initial_quote(conn: sqlite3.Connection, user: dict[str, Any], order_id: int,
                        lines: list[dict[str, Any]], note: str, valid_days: int,
                        cost_rules: dict[str, int] | None = None) -> dict[str, Any]:
    if user["role"] != "service":
        raise forbidden("只有客服可以报价")
    order = get_order(conn, order_id)
    if order["status"] not in ("pending_quote", "quoted"):
        raise conflict("ORDER_NOT_QUOTABLE",
                        "规格已冻结或订单已进入生产，初始报价已关闭；修改规格请提交变更申请")
    total = sum(int(line["amount_fen"]) for line in lines)
    if total <= 0:
        raise bad_request("QUOTE_AMOUNT_INVALID", "报价合计必须大于 0（单位：分）")
    cost_rules = cost_rules or {}
    qty = max(1, int(order["quantity"]))
    derived_unit = int(total // qty)
    unit_cost = int(cost_rules.get("unit_cost_fen") or derived_unit)
    plate_fee = int(cost_rules.get("plate_change_fee_fen") or 0)
    new_unit = int(cost_rules.get("new_unit_cost_fen") or unit_cost)
    now = now_iso()
    until = quote_valid_until(valid_days)
    with transaction(conn):
        conn.execute("UPDATE quotes SET status='superseded' WHERE order_id=? AND kind='initial' AND status='open'",
                     (order_id,))
        cur = conn.execute(
            """INSERT INTO quotes (order_id, kind, change_request_id, lines_json, amount_fen, status,
                                   note, valid_from, valid_until, created_by, created_at)
               VALUES (?, 'initial', NULL, ?, ?, 'open', ?, ?, ?, ?, ?)""",
            (order_id, json.dumps(lines, ensure_ascii=False), total, note.strip(), now, until, user["id"], now),
        )
        qid = cur.lastrowid
        # 订单预先列明开工后变更费用规则（整数分）：旧稿每份实际成本 / 一次换版费 / 新印每份成本
        conn.execute(
            "UPDATE orders SET unit_cost_fen=?, plate_change_fee_fen=?, new_unit_cost_fen=? WHERE id=?",
            (unit_cost, plate_fee, new_unit, order_id),
        )
        conn.execute("UPDATE orders SET status='quoted', updated_at=? WHERE id=?", (now, order_id))
        add_event(conn, "quote_created", order_id=order_id, user=user,
                  detail={"quote_id": qid, "amount_fen": total, "lines": lines, "valid_until": until,
                          "cost_rules": {"unit_cost_fen": unit_cost, "plate_change_fee_fen": plate_fee,
                                         "new_unit_cost_fen": new_unit}})
        quote = query_one(conn, "SELECT * FROM quotes WHERE id=?", (qid,))
    return _serialize_quote_safe(conn, quote)


def _serialize_quote_safe(conn: sqlite3.Connection, quote: dict[str, Any]) -> dict[str, Any]:
    from .serializers import serialize_quote
    return serialize_quote(quote)


def accept_quote(conn: sqlite3.Connection, user: dict[str, Any], quote_id: int) -> dict[str, Any]:
    quote = query_one(conn, "SELECT * FROM quotes WHERE id=?", (quote_id,))
    if not quote:
        raise not_found("报价不存在")
    order = get_order(conn, quote["order_id"])
    require_order_access(user, order)
    if user["role"] != "customer":
        raise forbidden("只有客户可以接受报价")

    with transaction(conn):
        fresh = query_one(conn, "SELECT * FROM quotes WHERE id=?", (quote_id,))
        _mark_quote_expired_if_needed(conn, fresh)
        if fresh["status"] == "accepted":
            # 幂等：重复接受返回当前订单
            return serialize_order(conn, get_order(conn, order["id"]))
        if fresh["status"] == "superseded":
            raise conflict("QUOTE_SUPERSEDED", "该报价已被更新的报价行取代，请接受最新报价")
        if fresh["status"] == "expired" or fresh["valid_until"] < now_iso():
            conn.execute("UPDATE quotes SET status='expired' WHERE id=?", (quote_id,))
            add_event(conn, "quote_expired", order_id=order["id"], user=user, detail={"quote_id": quote_id})
            raise conflict("QUOTE_EXPIRED", "报价已超过有效期，请联系客服重新报价")
        if order["status"] == "cancelled":
            raise conflict("ORDER_CANCELLED", "订单已取消，不能接受报价")

        now = now_iso()
        conn.execute("UPDATE quotes SET status='accepted', accepted_at=? WHERE id=?", (now, quote_id))

        if fresh["kind"] == "initial":
            frozen = {
                "title": order["title"], "paper": order["paper"], "size_label": order["size_label"],
                "size_mm": order["size_mm"], "sides": order["sides"], "quantity": order["quantity"],
                "delivery_date": order["delivery_date"], "notes": order["notes"],
                "quote_id": quote_id, "amount_fen": fresh["amount_fen"],
                "lines": json.loads(fresh["lines_json"]), "accepted_at": now,
            }
            conn.execute(
                "UPDATE orders SET frozen_spec_json=?, accepted_quote_id=?, status='frozen', updated_at=? WHERE id=?",
                (json.dumps(frozen, ensure_ascii=False), quote_id, now, order["id"]),
            )
            add_event(conn, "quote_accepted", order_id=order["id"], user=user,
                      detail={"quote_id": quote_id, "amount_fen": fresh["amount_fen"], "spec_version": 1})
        else:
            cr = query_one(conn, "SELECT * FROM change_requests WHERE id=?", (fresh["change_request_id"],))
            if not cr or cr["status"] != "quoted":
                raise conflict("CHANGE_NOT_READY", "变更申请状态不允许接受变更报价")
            new_spec = json.loads(cr["new_spec_json"])
            new_version = order["spec_version"] + 1
            frozen = {
                "title": order["title"], "paper": new_spec["paper"], "size_label": new_spec["size_label"],
                "size_mm": new_spec["size_mm"], "sides": new_spec["sides"], "quantity": new_spec["quantity"],
                "delivery_date": new_spec["delivery_date"], "notes": new_spec.get("notes", ""),
                "change_request_id": cr["id"], "quote_id": quote_id, "amount_fen": fresh["amount_fen"],
                "lines": json.loads(fresh["lines_json"]), "accepted_at": now, "spec_version": new_version,
                "change_reason": cr["reason"],
            }
            conn.execute(
                """UPDATE orders SET paper=?, size_label=?, size_mm=?, sides=?, quantity=?, delivery_date=?,
                   notes=?, spec_version=?, frozen_spec_json=?, accepted_quote_id=?, status='in_review', updated_at=?
                   WHERE id=?""",
                (new_spec["paper"].strip(), new_spec["size_label"].strip(), new_spec["size_mm"].strip(),
                 new_spec["sides"], int(new_spec["quantity"]), new_spec["delivery_date"],
                 new_spec.get("notes", "").strip(), new_version,
                 json.dumps(frozen, ensure_ascii=False), quote_id, now, order["id"]),
            )
            conn.execute("UPDATE change_requests SET status='accepted', handled_at=? WHERE id=?", (now, cr["id"]))
            add_event(conn, "change_accepted", order_id=order["id"], user=user,
                      detail={"change_request_id": cr["id"], "quote_id": quote_id,
                              "new_spec_version": new_version, "reason": cr["reason"],
                              "new_quantity": new_spec["quantity"]})
            # 规格切换：旧版校样审批失效、旧许可撤销/旧工单停工
            _invalidate_old_spec(conn, order["id"], new_version, user=user,
                                reason=f"规格变更 v{new_version} 已接受：{cr['reason']}")
        return serialize_order(conn, get_order(conn, order["id"]))


def _invalidate_old_spec(conn: sqlite3.Connection, order_id: int, new_version: int, *,
                         user: dict[str, Any] | None, reason: str) -> None:
    """规格升级后，把旧 spec_version 的校样/审批/许可/工单全部终结。"""
    old_proofs = query_all(conn, "SELECT * FROM proof_versions WHERE order_id=? AND spec_version<?",
                           (order_id, new_version))
    withdrawn = 0
    invalidated = 0
    for p in old_proofs:
        conn.execute("UPDATE proof_versions SET is_current=0 WHERE id=?", (p["id"],))
        for t in query_all(conn, "SELECT * FROM review_tasks WHERE proof_version_id=?", (p["id"],)):
            if t["status"] == "pending":
                conn.execute("UPDATE review_tasks SET status='withdrawn' WHERE id=?", (t["id"],))
                withdrawn += 1
            elif t["status"] == "approved" and t["valid"] == 1:
                conn.execute("UPDATE review_tasks SET valid=0 WHERE id=?", (t["id"],))
                invalidated += 1
        permit = query_one(conn, "SELECT * FROM permits WHERE proof_version_id=?", (p["id"],))
        if permit:
            if permit["status"] == "issued":
                conn.execute("UPDATE permits SET status='revoked' WHERE id=?", (permit["id"],))
            elif permit["status"] == "claimed":
                conn.execute("UPDATE permits SET status='stopped' WHERE id=?", (permit["id"],))
                wo = query_one(conn, "SELECT * FROM work_orders WHERE permit_id=?", (permit["id"],))
                if wo and wo["status"] == "active":
                    conn.execute(
                        "UPDATE work_orders SET status='stopped', stopped_at=?, stop_reason=? WHERE id=?",
                        (now_iso(), reason, wo["id"]),
                    )
    stopped_wo = query_all(conn,
                           "SELECT * FROM work_orders WHERE order_id=? AND status='active' "
                           "AND permit_id IN (SELECT id FROM permits WHERE spec_version<?)",
                           (order_id, new_version))
    for wo in stopped_wo:
        conn.execute("UPDATE work_orders SET status='stopped', stopped_at=?, stop_reason=? WHERE id=?",
                     (now_iso(), reason, wo["id"]))
        conn.execute("UPDATE permits SET status='stopped' WHERE id=?", (wo["permit_id"],))
    add_event(conn, "spec_invalidated", order_id=order_id, user=user,
              detail={"new_spec_version": new_version, "reason": reason,
                      "withdrawn_tasks": withdrawn, "invalidated_approvals": invalidated,
                      "stopped_work_orders": len(stopped_wo)})


# ---------------------------------------------------------------------------
# 变更申请 / 取消申请
# ---------------------------------------------------------------------------

def create_change_request(conn: sqlite3.Connection, user: dict[str, Any], order_id: int,
                          reason: str, new_spec: dict[str, Any]) -> dict[str, Any]:
    order = get_order(conn, order_id)
    require_order_access(user, order)
    if user["role"] != "customer":
        raise forbidden("只有客户可以发起变更申请")
    if order["status"] in ("pending_quote", "quoted"):
        raise conflict("SPEC_NOT_FROZEN", "报价尚未接受、规格未冻结；请先接受报价，之后的修改走变更申请")
    if order["status"] == "cancelled":
        raise conflict("ORDER_CANCELLED", "订单已取消")
    if order["status"] == "completed":
        raise conflict("ORDER_COMPLETED", "订单已完工，不能再发起规格变更")
    open_cr = query_one(
        conn,
        "SELECT id FROM change_requests WHERE order_id=? AND status IN ('requested','quoted')",
        (order_id,),
    )
    if open_cr:
        raise conflict("CHANGE_ALREADY_OPEN", "该订单已有进行中的变更申请，请等待客服报价或处理结果")
    now = now_iso()
    with transaction(conn):
        cur = conn.execute(
            """INSERT INTO change_requests (order_id, customer_id, reason, new_spec_json, status, created_at)
               VALUES (?, ?, ?, ?, 'requested', ?)""",
            (order_id, user["id"], reason.strip(), json.dumps(new_spec, ensure_ascii=False), now),
        )
        crid = cur.lastrowid
        add_event(conn, "change_requested", order_id=order_id, user=user,
                  detail={"change_request_id": crid, "reason": reason, "new_spec": new_spec})
        cr = query_one(conn, "SELECT * FROM change_requests WHERE id=?", (crid,))
        from .serializers import serialize_change_request
        result = serialize_change_request(conn, cr)
    return result


def quote_change_request(conn: sqlite3.Connection, user: dict[str, Any], cr_id: int,
                         lines: list[dict[str, Any]], note: str, valid_days: int) -> dict[str, Any]:
    if user["role"] != "service":
        raise forbidden("只有客服可以对变更申请报价")
    cr = query_one(conn, "SELECT * FROM change_requests WHERE id=?", (cr_id,))
    if not cr:
        raise not_found("变更申请不存在")
    if cr["status"] not in ("requested", "quoted"):
        raise conflict("CHANGE_NOT_OPEN", f"变更申请当前状态为 {cr['status']}，不能报价")
    total = sum(int(line["amount_fen"]) for line in lines)
    if total < 0:
        raise bad_request("QUOTE_AMOUNT_INVALID", "报价金额无效")
    now = now_iso()
    until = quote_valid_until(valid_days)
    with transaction(conn):
        if cr["quote_id"]:
            conn.execute("UPDATE quotes SET status='superseded' WHERE id=?", (cr["quote_id"],))
        cur = conn.execute(
            """INSERT INTO quotes (order_id, kind, change_request_id, lines_json, amount_fen, status,
                                   note, valid_from, valid_until, created_by, created_at)
               VALUES (?, 'change', ?, ?, ?, 'open', ?, ?, ?, ?, ?)""",
            (cr["order_id"], cr_id, json.dumps(lines, ensure_ascii=False), total, note.strip(),
             now, until, user["id"], now),
        )
        qid = cur.lastrowid
        conn.execute("UPDATE change_requests SET status='quoted', quote_id=? WHERE id=?", (qid, cr_id))
        add_event(conn, "change_quote_created", order_id=cr["order_id"], user=user,
                  detail={"change_request_id": cr_id, "quote_id": qid, "amount_fen": total, "valid_until": until})
        cr = query_one(conn, "SELECT * FROM change_requests WHERE id=?", (cr_id,))
        from .serializers import serialize_change_request
        return serialize_change_request(conn, cr)


def reject_change_request(conn: sqlite3.Connection, user: dict[str, Any], cr_id: int, note: str) -> dict[str, Any]:
    if user["role"] != "service":
        raise forbidden("只有客服可以驳回变更申请")
    cr = query_one(conn, "SELECT * FROM change_requests WHERE id=?", (cr_id,))
    if not cr:
        raise not_found("变更申请不存在")
    if cr["status"] not in ("requested", "quoted"):
        raise conflict("CHANGE_NOT_OPEN", "变更申请已终结")
    with transaction(conn):
        conn.execute("UPDATE change_requests SET status='rejected', response_note=?, handled_at=? WHERE id=?",
                     (note.strip(), now_iso(), cr_id))
        if cr["quote_id"]:
            conn.execute("UPDATE quotes SET status='superseded' WHERE id=? AND status='open'", (cr["quote_id"],))
        add_event(conn, "change_rejected", order_id=cr["order_id"], user=user,
                  detail={"change_request_id": cr_id, "note": note})
        cr = query_one(conn, "SELECT * FROM change_requests WHERE id=?", (cr_id,))
        from .serializers import serialize_change_request
        return serialize_change_request(conn, cr)


def withdraw_change_request(conn: sqlite3.Connection, user: dict[str, Any], cr_id: int) -> dict[str, Any]:
    cr = query_one(conn, "SELECT * FROM change_requests WHERE id=?", (cr_id,))
    if not cr:
        raise not_found("变更申请不存在")
    if user["role"] != "customer" or cr["customer_id"] != user["id"]:
        raise forbidden("只能撤回自己的变更申请")
    if cr["status"] not in ("requested", "quoted"):
        raise conflict("CHANGE_NOT_OPEN", "变更申请已终结，不能撤回")
    with transaction(conn):
        conn.execute("UPDATE change_requests SET status='withdrawn', handled_at=? WHERE id=?", (now_iso(), cr_id))
        if cr["quote_id"]:
            conn.execute("UPDATE quotes SET status='superseded' WHERE id=? AND status='open'", (cr["quote_id"],))
        add_event(conn, "change_withdrawn", order_id=cr["order_id"], user=user, detail={"change_request_id": cr_id})
        cr = query_one(conn, "SELECT * FROM change_requests WHERE id=?", (cr_id,))
        from .serializers import serialize_change_request
        return serialize_change_request(conn, cr)


def create_cancel_request(conn: sqlite3.Connection, user: dict[str, Any], order_id: int, reason: str) -> dict[str, Any]:
    order = get_order(conn, order_id)
    require_order_access(user, order)
    if user["role"] != "customer":
        raise forbidden("只有客户可以申请取消订单")
    if order["status"] == "cancelled":
        raise conflict("ORDER_CANCELLED", "订单已取消")
    if order["status"] == "completed":
        raise conflict("ORDER_COMPLETED", "订单已完工，不能取消")
    open_c = query_one(conn, "SELECT id FROM cancel_requests WHERE order_id=? AND status='requested'", (order_id,))
    if open_c:
        raise conflict("CANCEL_ALREADY_OPEN", "该订单已有待受理的取消申请")
    now = now_iso()
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO cancel_requests (order_id, customer_id, reason, status, created_at) VALUES (?, ?, ?, 'requested', ?)",
            (order_id, user["id"], reason.strip(), now),
        )
        cid = cur.lastrowid
        add_event(conn, "cancel_requested", order_id=order_id, user=user,
                  detail={"cancel_request_id": cid, "reason": reason, "order_status": order["status"]})
        row = query_one(conn, "SELECT * FROM cancel_requests WHERE id=?", (cid,))
        from .serializers import serialize_cancel_request
        return serialize_cancel_request(row)


def handle_cancel_request(conn: sqlite3.Connection, user: dict[str, Any], cid: int,
                          decision: str, note: str) -> dict[str, Any]:
    if user["role"] != "service":
        raise forbidden("只有客服可以受理取消申请")
    cr = query_one(conn, "SELECT * FROM cancel_requests WHERE id=?", (cid,))
    if not cr:
        raise not_found("取消申请不存在")
    if cr["status"] != "requested":
        raise conflict("CANCEL_HANDLED", "该取消申请已受理")
    order = get_order(conn, cr["order_id"])
    now = now_iso()
    new_status = "approved" if decision == "approve" else "rejected"
    with transaction(conn):
        conn.execute("UPDATE cancel_requests SET status=?, decision_note=?, handled_by=?, handled_at=? WHERE id=?",
                     (new_status, note.strip(), user["id"], now, cid))
        add_event(conn, "cancel_handled", order_id=order["id"], user=user,
                  detail={"cancel_request_id": cid, "decision": new_status, "note": note})
        if new_status == "approved":
            conn.execute("UPDATE orders SET status='cancelled', cancelled_at=?, cancel_reason=? WHERE id=?",
                         (now, f"客户申请取消：{cr['reason']}；客服受理：{note.strip()}", order["id"]))
            # 撤回所有未完成审批
            for p in query_all(conn, "SELECT id FROM proof_versions WHERE order_id=?", (order["id"],)):
                for t in query_all(conn, "SELECT id, status FROM review_tasks WHERE proof_version_id=? AND status='pending'",
                                   (p["id"],)):
                    conn.execute("UPDATE review_tasks SET status='withdrawn' WHERE id=?", (t["id"],))
            # 处置许可与工单
            for pm in query_all(conn, "SELECT * FROM permits WHERE order_id=?", (order["id"],)):
                if pm["status"] == "issued":
                    conn.execute("UPDATE permits SET status='revoked' WHERE id=?", (pm["id"],))
                elif pm["status"] == "claimed":
                    conn.execute("UPDATE permits SET status='stopped' WHERE id=?", (pm["id"],))
                    wo = query_one(conn, "SELECT * FROM work_orders WHERE permit_id=?", (pm["id"],))
                    if wo and wo["status"] == "active":
                        conn.execute(
                            "UPDATE work_orders SET status='stopped', stopped_at=?, stop_reason=? WHERE id=?",
                            (now, f"订单取消已受理：{cr['reason']}", wo["id"]),
                        )
                        add_event(conn, "work_stopped", order_id=order["id"], user=user,
                                  detail={"work_order_id": wo["id"], "wo_no": wo["wo_no"],
                                          "reason": "订单取消"})
            add_event(conn, "order_cancelled", order_id=order["id"], user=user,
                      detail={"cancel_request_id": cid, "reason": cr["reason"]})
        row = query_one(conn, "SELECT * FROM cancel_requests WHERE id=?", (cid,))
        from .serializers import serialize_cancel_request
        return serialize_cancel_request(row)


# ---------------------------------------------------------------------------
# 校样上传与双审
# ---------------------------------------------------------------------------

def upload_proof(conn: sqlite3.Connection, user: dict[str, Any], *, order_id: int,
                 proof_bytes: bytes, proof_name: str, proof_mime: str,
                 attachments: list[dict[str, Any]], note: str = "",
                 idem_key: str | None = None, idem_fingerprint: str = "") -> dict[str, Any]:
    if user["role"] != "prepress":
        raise forbidden("只有印前人员可以上传校样")
    order = get_order(conn, order_id)
    if order["status"] == "cancelled":
        raise conflict("ORDER_CANCELLED", "订单已取消，不能上传校样")
    if not order["frozen_spec_json"]:
        raise conflict("SPEC_NOT_FROZEN", "订单规格尚未冻结（报价未接受），不能上传校样")
    # 已开工工单禁止直接换稿
    active_wo = query_one(conn,
                          "SELECT id, wo_no FROM work_orders WHERE order_id=? AND status='active'", (order_id,))
    if active_wo:
        raise conflict("ACTIVE_WORK_ORDER",
                        f"工单 {active_wo['wo_no']} 已开工，校样文件不能直接替换；客户改稿请走变更申请与停工办理",
                        {"work_order_id": active_wo["id"]})

    proof_digest = storage.sha256_bytes(proof_bytes)
    attachment_meta: list[dict[str, Any]] = []
    stored_attachments: list[storage.StoredFile] = []
    for att in attachments:
        sf = storage.save_bytes(att["bytes"], att["filename"], att["mime"])
        stored_attachments.append(sf)
        attachment_meta.append({"filename": att["filename"], "mime": att["mime"],
                                "size_bytes": sf.size_bytes, "sha256": sf.sha256})

    with transaction(conn):
        # 幂等键：同一用户同一键重放返回同一校样身份
        if idem_key:
            existing = query_one(
                conn,
                "SELECT response_json, fingerprint FROM idempotency_keys WHERE key=? AND user_id=? AND scope='proof_upload'",
                (idem_key, user["id"]),
            )
            if existing:
                if existing["fingerprint"] != idem_fingerprint:
                    raise conflict("IDEMPOTENCY_CONFLICT", "同一幂等键对应不同上传内容，已拒绝")
                return json.loads(existing["response_json"])

        now = now_iso()
        version_no = int(query_one(conn,
                                  "SELECT COALESCE(MAX(version_no),0) AS m FROM proof_versions WHERE order_id=?",
                                  (order_id,))["m"]) + 1
        proof_uuid = uuid.uuid4().hex

        # 主校样文件（PNG/JPEG，浏览器可直接预览；预览复用同一受控文件记录）
        pf = storage.save_bytes(proof_bytes, proof_name, proof_mime)
        cur = conn.execute(
            """INSERT INTO files (order_id, proof_version_id, storage_key, original_name, mime, size_bytes,
                                  sha256, kind, uploaded_by, created_at)
               VALUES (?, NULL, ?, ?, ?, ?, ?, 'proof', ?, ?)""",
            (order_id, pf.storage_key, proof_name, proof_mime, pf.size_bytes, pf.sha256, user["id"], now),
        )
        proof_file_id = cur.lastrowid

        att_file_ids: list[int] = []
        for meta, sf in zip(attachment_meta, stored_attachments):
            cur = conn.execute(
                """INSERT INTO files (order_id, proof_version_id, storage_key, original_name, mime, size_bytes,
                                      sha256, kind, uploaded_by, created_at)
                   VALUES (?, NULL, ?, ?, ?, ?, ?, 'attachment', ?, ?)""",
                (order_id, sf.storage_key, meta["filename"], meta["mime"], sf.size_bytes, sf.sha256, user["id"], now),
            )
            att_file_ids.append(cur.lastrowid)
            meta["file_id"] = cur.lastrowid

        manifest = [{"file_id": fid, **meta} for fid, meta in zip(att_file_ids, attachment_meta)]

        cur = conn.execute(
            """INSERT INTO proof_versions (proof_uuid, order_id, spec_version, version_no, file_id, preview_file_id,
                                           manifest_json, content_sha256, note, uploaded_by, is_current, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
            (proof_uuid, order_id, order["spec_version"], version_no, proof_file_id, proof_file_id,
             json.dumps(manifest, ensure_ascii=False), proof_digest, note.strip(), user["id"], now),
        )
        proof_id = cur.lastrowid
        conn.execute("UPDATE files SET proof_version_id=? WHERE id=?", (proof_id, proof_file_id))
        for fid in att_file_ids:
            conn.execute("UPDATE files SET proof_version_id=? WHERE id=?", (proof_id, fid))

        # 同规格旧版本被取代：撤回未完成请求、旧批准失效、旧许可撤销
        old_rows = query_all(
            conn,
            "SELECT id FROM proof_versions WHERE order_id=? AND spec_version=? AND is_current=1 AND id<>?",
            (order_id, order["spec_version"], proof_id),
        )
        withdrawn = invalidated = revoked = 0
        for old in old_rows:
            old_id = old["id"]
            conn.execute("UPDATE proof_versions SET is_current=0, superseded_by_id=? WHERE id=?", (proof_id, old_id))
            for t in query_all(conn, "SELECT * FROM review_tasks WHERE proof_version_id=?", (old_id,)):
                if t["status"] == "pending":
                    conn.execute("UPDATE review_tasks SET status='withdrawn' WHERE id=?", (t["id"],))
                    withdrawn += 1
                elif t["status"] == "approved" and t["valid"] == 1:
                    conn.execute("UPDATE review_tasks SET valid=0 WHERE id=?", (t["id"],))
                    invalidated += 1
            old_pm = query_one(conn, "SELECT * FROM permits WHERE proof_version_id=?", (old_id,))
            if old_pm and old_pm["status"] == "issued":
                conn.execute("UPDATE permits SET status='revoked' WHERE id=?", (old_pm["id"],))
                revoked += 1

        # 两条评审任务：内审随上传建立（真实请求时刻）；客户任务待“送客户”激活
        conn.execute(
            """INSERT INTO review_tasks (proof_version_id, track, status, valid, requested_at, created_at)
               VALUES (?, 'internal', 'pending', 1, ?, ?)""",
            (proof_id, now, now),
        )
        conn.execute(
            """INSERT INTO review_tasks (proof_version_id, track, status, valid, requested_at, created_at)
               VALUES (?, 'customer', 'pending', 1, NULL, ?)""",
            (proof_id, now),
        )

        if order["status"] in ("frozen", "permitted"):
            conn.execute("UPDATE orders SET status='in_review', updated_at=? WHERE id=?", (now, order_id))

        add_event(conn, "proof_uploaded", order_id=order_id, user=user,
                  detail={"proof_version_id": proof_id, "proof_uuid": proof_uuid, "version_no": version_no,
                          "content_sha256": proof_digest, "filename": proof_name,
                          "attachment_count": len(manifest),
                          "superseded_versions": len(old_rows), "withdrawn_tasks": withdrawn,
                          "invalidated_approvals": invalidated, "revoked_permits": revoked})

        proof = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (proof_id,))
        result = serialize_proof(conn, proof)
        if idem_key:
            conn.execute(
                """INSERT INTO idempotency_keys (key, user_id, scope, fingerprint, response_json, created_at)
                   VALUES (?, ?, 'proof_upload', ?, ?, ?)""",
                (idem_key, user["id"], idem_fingerprint, json.dumps(result, ensure_ascii=False), now),
            )
        return result


def send_to_customer(conn: sqlite3.Connection, user: dict[str, Any], proof_id: int) -> dict[str, Any]:
    if user["role"] != "prepress":
        raise forbidden("只有印前人员可以送客户审阅")
    proof = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (proof_id,))
    if not proof:
        raise not_found("校样版本不存在")
    order = get_order(conn, proof["order_id"])
    if order["status"] == "cancelled":
        raise conflict("ORDER_CANCELLED", "订单已取消")
    with transaction(conn):
        task = query_one(conn, "SELECT * FROM review_tasks WHERE proof_version_id=? AND track='customer'", (proof_id,))
        if not task:
            raise not_found("客户评审任务不存在")
        if task["requested_at"] is None:
            now = now_iso()
            conn.execute("UPDATE review_tasks SET requested_at=?, activated_by=? WHERE id=?",
                          (now, user["id"], task["id"]))
            add_event(conn, "customer_review_sent", order_id=proof["order_id"], user=user,
                      detail={"proof_version_id": proof_id, "version_no": proof["version_no"], "requested_at": now})
        proof = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (proof_id,))
        return serialize_proof(conn, proof)


def mark_proof_viewed(conn: sqlite3.Connection, user: dict[str, Any], proof_id: int) -> dict[str, Any]:
    proof = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (proof_id,))
    if not proof:
        raise not_found("校样版本不存在")
    order = get_order(conn, proof["order_id"])
    require_order_access(user, order)
    if user["role"] != "customer":
        raise forbidden("只有客户可以记录查看")
    with transaction(conn):
        task = query_one(conn, "SELECT * FROM review_tasks WHERE proof_version_id=? AND track='customer'", (proof_id,))
        if task and task["viewed_at"] is None:
            now = now_iso()
            conn.execute("UPDATE review_tasks SET viewed_at=? WHERE id=?", (now, task["id"]))
            add_event(conn, "customer_viewed_proof", order_id=order["id"], user=user,
                      detail={"proof_version_id": proof_id, "version_no": proof["version_no"], "viewed_at": now})
        proof = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (proof_id,))
        return serialize_proof(conn, proof)


def decide_review(conn: sqlite3.Connection, user: dict[str, Any], task_id: int,
                   decision: str, note: str) -> dict[str, Any]:
    task = query_one(conn, "SELECT * FROM review_tasks WHERE id=?", (task_id,))
    if not task:
        raise not_found("评审任务不存在")
    proof = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (task["proof_version_id"],))
    order = get_order(conn, proof["order_id"])

    if task["track"] == "internal":
        if user["role"] != "prepress":
            raise forbidden("内审只能由印前人员办理")
    else:
        if user["role"] != "customer" or order["customer_id"] != user["id"]:
            raise forbidden("客户审批只能由订单客户本人办理")

    if decision == "reject" and not note.strip():
        raise bad_request("NOTE_REQUIRED", "退改必须填写具体修改意见")

    with transaction(conn):
        fresh = query_one(conn, "SELECT * FROM review_tasks WHERE id=?", (task_id,))
        if fresh["status"] != "pending":
            raise conflict("REVIEW_NOT_PENDING",
                           f"该评审请求已为 {fresh['status']} 状态，不能重复办理")
        if fresh["track"] == "customer" and not fresh["requested_at"]:
            raise conflict("NOT_SENT_TO_CUSTOMER", "该版本尚未送客户审阅")
        if order["status"] == "cancelled":
            raise conflict("ORDER_CANCELLED", "订单已取消，评审终止")

        # 审批前强制核对真实字节：附件缺失或字节被改一律阻止
        report = _integrity_for_proof(conn, proof)
        if not report["ok"]:
            add_event(conn, "review_blocked_integrity", order_id=order["id"], user=user,
                      detail={"task_id": task_id, "proof_version_id": proof["id"], "problems": report["problems"]})
            raise ApiError(409, "FILE_INTEGRITY_FAILED",
                           "校样附件缺失或文件字节已被改动，已阻止本次审批，请重新上传完整校样",
                           {"integrity": report})

        now = now_iso()
        new_status = "approved" if decision == "approve" else "rejected"
        conn.execute(
            "UPDATE review_tasks SET status=?, acted_at=?, actor_id=?, actor_name=?, note=? WHERE id=?",
            (new_status, now, user["id"], user["display_name"], note.strip(), task_id),
        )
        action = "internal_review_" + decision if task["track"] == "internal" else "customer_review_" + decision
        add_event(conn, action, order_id=order["id"], user=user,
                  detail={"task_id": task_id, "proof_version_id": proof["id"],
                          "version_no": proof["version_no"], "note": note.strip()})

        permit = maybe_issue_permit(conn, proof["id"], actor=user)
        proof_row = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (proof["id"],))
        result = serialize_proof(conn, proof_row)
        result["permit_issued"] = bool(permit)
        return result


def _integrity_for_proof(conn: sqlite3.Connection, proof: dict[str, Any]) -> dict[str, Any]:
    from .serializers import proof_integrity
    return proof_integrity(conn, proof)


def maybe_issue_permit(conn: sqlite3.Connection, proof_id: int, *, actor: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """两方同版且当前有效时，生成唯一生产许可。必须在调用方事务内执行。"""
    proof = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (proof_id,))
    if not proof or not proof["is_current"]:
        return None
    order = get_order(conn, proof["order_id"])
    if order["status"] == "cancelled":
        return None
    if proof["spec_version"] != order["spec_version"] or not order["frozen_spec_json"]:
        return None
    report = _integrity_for_proof(conn, proof)
    if not report["ok"]:
        return None
    internal = query_one(conn, "SELECT * FROM review_tasks WHERE proof_version_id=? AND track='internal'", (proof_id,))
    customer = query_one(conn, "SELECT * FROM review_tasks WHERE proof_version_id=? AND track='customer'", (proof_id,))
    if not internal or not customer:
        return None
    if internal["status"] != "approved" or not internal["valid"]:
        return None
    if customer["status"] != "approved" or not customer["valid"] or not customer["requested_at"]:
        return None

    existing = query_one(conn, "SELECT * FROM permits WHERE proof_version_id=?", (proof_id,))
    if existing:
        return existing

    # 授权闸门：存在未完成双方确认的开工后变更单时，禁止派新稿生成新许可（不得占同一工单）
    from . import revisions
    blocking = revisions.unauthorized_revision_blocks(conn, order["id"])
    if blocking:
        add_event(conn, "permit_blocked_revision", order_id=order["id"], user=actor,
                  detail={"revision_no": blocking["revision_no"], "revision_status": blocking["status"]})
        return None

    frozen = json.loads(order["frozen_spec_json"])
    spec_hash = canonical_spec_hash(frozen)
    now = now_iso()
    permit_no = f"PMT-{proof_id:06d}"
    cur = conn.execute(
        """INSERT INTO permits (permit_no, order_id, proof_version_id, spec_version, spec_hash, status, issued_at)
           VALUES (?, ?, ?, ?, ?, 'issued', ?)""",
        (permit_no, order["id"], proof_id, proof["spec_version"], spec_hash, now),
    )
    pid = cur.lastrowid
    conn.execute("UPDATE orders SET status='permitted', updated_at=? WHERE id=?", (now, order["id"]))
    add_event(conn, "permit_issued", order_id=order["id"], user=actor,
              detail={"permit_id": pid, "permit_no": permit_no, "proof_version_id": proof_id,
                      "version_no": proof["version_no"], "spec_version": proof["spec_version"],
                      "spec_hash": spec_hash[:16]})
    permit = query_one(conn, "SELECT * FROM permits WHERE id=?", (pid,))
    # 回写开工后变更单：新稿已完成双审并取得新生产许可
    revisions.note_new_permit(conn, order["id"], permit)
    return permit


# ---------------------------------------------------------------------------
# 车间领取 / 开工 / 完工
# ---------------------------------------------------------------------------

def service_queues(conn: sqlite3.Connection) -> dict[str, Any]:
    """客服工作台队列：待报价订单、进行中的变更申请、待受理取消申请。"""
    from .serializers import serialize_cancel_request, serialize_change_request
    quote_orders = query_all(
        conn,
        "SELECT * FROM orders WHERE status IN ('pending_quote','quoted') ORDER BY id",
    )
    quote_order_dicts = [serialize_order(conn, o, detailed=False) for o in quote_orders]

    change_rows = query_all(
        conn,
        """SELECT cr.*, o.order_no AS order_no, o.title AS order_title
           FROM change_requests cr JOIN orders o ON o.id=cr.order_id
           WHERE cr.status IN ('requested','quoted') ORDER BY cr.id""",
    )
    changes = []
    for r in change_rows:
        d = serialize_change_request(conn, dict(r))
        d["order_no"] = r["order_no"]
        d["order_title"] = r["order_title"]
        changes.append(d)

    cancel_rows = query_all(
        conn,
        """SELECT cr.*, o.order_no AS order_no, o.title AS order_title, o.status AS order_status
           FROM cancel_requests cr JOIN orders o ON o.id=cr.order_id
           WHERE cr.status='requested' ORDER BY cr.id""",
    )
    cancels = []
    for r in cancel_rows:
        d = serialize_cancel_request(dict(r))
        d["order_no"] = r["order_no"]
        d["order_title"] = r["order_title"]
        d["order_status"] = r["order_status"]
        cancels.append(d)
    return {"quote_orders": quote_order_dicts, "changes": changes, "cancels": cancels}


def list_claimable_permits(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = query_all(
        conn,
        """SELECT pm.*, o.order_no, o.title, o.customer_id, o.paper, o.size_label, o.size_mm,
                  o.sides, o.quantity, o.delivery_date, o.status AS order_status
           FROM permits pm JOIN orders o ON o.id=pm.order_id
           WHERE pm.status='issued' ORDER BY pm.issued_at""",
    )
    out = []
    for r in rows:
        proof = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (r["proof_version_id"],))
        d = dict(r)
        d["order"] = {k: r[k] for k in ("order_no", "title", "customer_id", "paper", "size_label", "size_mm",
                                        "sides", "quantity", "delivery_date", "order_status")}
        d["proof"] = serialize_proof(conn, proof, with_integrity=False) if proof else None
        out.append(d)
    return out


def list_work_orders(conn: sqlite3.Connection, user: dict[str, Any], *, mine: bool = False) -> list[dict[str, Any]]:
    sql = """SELECT wo.*, o.order_no, o.title, o.paper, o.size_label, o.size_mm, o.sides, o.quantity,
                    o.delivery_date, pm.permit_no, p.version_no
             FROM work_orders wo
             JOIN orders o ON o.id=wo.order_id
             JOIN permits pm ON pm.id=wo.permit_id
             JOIN proof_versions p ON p.id=wo.proof_version_id"""
    params: tuple[Any, ...] = ()
    if mine:
        sql += " WHERE wo.claimed_by_id=?"
        params = (user["id"],)
    sql += " ORDER BY wo.id DESC"
    rows = query_all(conn, sql, params)
    out = []
    for r in rows:
        d = dict(r)
        proof = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (r["proof_version_id"],))
        d["proof"] = serialize_proof(conn, proof, with_integrity=False) if proof else None
        out.append(d)
    return out


def claim_permit(conn: sqlite3.Connection, user: dict[str, Any], permit_id: int, station: str) -> dict[str, Any]:
    if user["role"] != "workshop":
        raise forbidden("只有车间账号可以领取生产许可")
    permit = query_one(conn, "SELECT * FROM permits WHERE id=?", (permit_id,))
    if not permit:
        raise not_found("生产许可不存在")
    order = get_order(conn, permit["order_id"])

    with transaction(conn):
        fresh = query_one(conn, "SELECT * FROM permits WHERE id=?", (permit_id,))
        if order["status"] == "cancelled" or fresh["status"] == "revoked":
            raise conflict("ORDER_CANCELLED", "订单已取消或许可已撤销，不能领取")
        if fresh["status"] == "claimed":
            wo = query_one(conn, "SELECT * FROM work_orders WHERE permit_id=?", (permit_id,))
            raise conflict("ALREADY_CLAIMED",
                           f"该许可已由 {fresh['claimed_by_name'] or '其他工作站'} 于 {fresh['claimed_at']} 领取",
                           {"claimed_by_name": fresh["claimed_by_name"], "claimed_at": fresh["claimed_at"],
                            "station": fresh["station"], "work_order_id": wo["id"] if wo else None})
        if fresh["status"] == "stopped":
            raise conflict("PERMIT_STOPPED", "该许可对应的工单已停工（规格变更或取消），不能领取")
        if fresh["status"] != "issued":
            raise conflict("PERMIT_NOT_CLAIMABLE", f"许可状态为 {fresh['status']}，不可领取")

        # 领取前再次核对：规格仍是当前冻结版本、同版双审仍有效、字节完整
        if fresh["spec_version"] != order["spec_version"] or not order["frozen_spec_json"]:
            raise conflict("SPEC_MISMATCH", "订单规格已变更，该许可不再有效")
        frozen = json.loads(order["frozen_spec_json"])
        if canonical_spec_hash(frozen) != fresh["spec_hash"]:
            raise conflict("SPEC_MISMATCH", "冻结规格摘要不一致，许可失效")
        proof = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (fresh["proof_version_id"],))
        if not proof or not proof["is_current"]:
            raise conflict("PROOF_NOT_CURRENT", "校样已被新版本取代，许可失效")
        report = _integrity_for_proof(conn, proof)
        if not report["ok"]:
            raise ApiError(409, "FILE_INTEGRITY_FAILED", "校样文件完整性校验失败，禁止领取", {"integrity": report})
        it = query_one(conn, "SELECT * FROM review_tasks WHERE proof_version_id=? AND track='internal'", (proof["id"],))
        ct = query_one(conn, "SELECT * FROM review_tasks WHERE proof_version_id=? AND track='customer'", (proof["id"],))
        if not (it and ct and it["status"] == "approved" and it["valid"] == 1
                and ct["status"] == "approved" and ct["valid"] == 1):
            raise conflict("APPROVAL_NOT_CURRENT", "两方审批未在同版当前状态齐备，许可不可领取")
        active = query_one(conn, "SELECT id FROM work_orders WHERE order_id=? AND status='active'", (order["id"],))
        if active:
            raise conflict("WORK_ALREADY_ACTIVE", "该订单已有进行中的工单")

        now = now_iso()
        station_name = station.strip() or user.get("station") or ""
        # 条件更新是争领的最终裁决：只有 status='issued' 时 rowcount=1
        cur = conn.execute(
            """UPDATE permits SET status='claimed', claimed_at=?, claimed_by_id=?, claimed_by_name=?,
                                   station=?, started_at=?
               WHERE id=? AND status='issued'""",
            (now, user["id"], user["display_name"], station_name, now, permit_id),
        )
        if cur.rowcount != 1:
            raise conflict("ALREADY_CLAIMED", "该许可在并发争夺中已被其他工作站领取")

        wo_no = f"WO-{permit_id:06d}"
        cur = conn.execute(
            """INSERT INTO work_orders (wo_no, permit_id, order_id, proof_version_id, claimed_by_id,
                                        operator_name, station, claimed_at, started_at, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')""",
            (wo_no, permit_id, order["id"], fresh["proof_version_id"], user["id"],
             user["display_name"], station_name, now, now),
        )
        wo_id = cur.lastrowid
        conn.execute("UPDATE permits SET work_order_id=? WHERE id=?", (wo_id, permit_id))
        conn.execute("UPDATE orders SET status='claimed', updated_at=? WHERE id=?", (now, order["id"]))
        # 建立本地模拟印机生产运行（计数从 0 开始，速率 10 份/业务分钟）
        wo_row = query_one(conn, "SELECT * FROM work_orders WHERE id=?", (wo_id,))
        press_row = press.press_for_station(conn, station_name)
        run = press.create_run(conn, work_order=wo_row, press=press_row)
        add_event(conn, "work_claimed", order_id=order["id"], user=user,
                  detail={"permit_no": fresh["permit_no"], "wo_no": wo_no, "work_order_id": wo_id,
                          "operator": user["display_name"], "station": station_name,
                          "claimed_at": now, "started_at": now, "run_no": run["run_no"],
                          "press_code": press_row["press_code"], "rate_per_minute": press_row["rate_per_minute"]})
        wo = query_one(conn, "SELECT * FROM work_orders WHERE id=?", (wo_id,))
        return {"work_order": _wo_dict(conn, wo), "permit": query_one(conn, "SELECT * FROM permits WHERE id=?", (permit_id,))}


def complete_work_order(conn: sqlite3.Connection, user: dict[str, Any], wo_id: int) -> dict[str, Any]:
    if user["role"] != "workshop":
        raise forbidden("只有车间账号可以完工上报")
    wo = query_one(conn, "SELECT * FROM work_orders WHERE id=?", (wo_id,))
    if not wo:
        raise not_found("工单不存在")
    with transaction(conn):
        fresh = query_one(conn, "SELECT * FROM work_orders WHERE id=?", (wo_id,))
        if fresh["status"] != "active":
            raise conflict("WO_NOT_ACTIVE", f"工单当前状态为 {fresh['status']}")
        now = now_iso()
        run = press.get_run_by_wo(conn, wo_id)
        final_printed = None
        if run:
            run = press.complete_run(conn, run)
            final_printed = run["printed_total"]
        conn.execute("UPDATE work_orders SET status='completed', completed_at=? WHERE id=?", (now, wo_id))
        conn.execute("UPDATE orders SET status='completed', updated_at=? WHERE id=?", (now, wo["order_id"]))
        add_event(conn, "work_completed", order_id=wo["order_id"], user=user,
                  detail={"work_order_id": wo_id, "wo_no": wo["wo_no"], "completed_at": now,
                          "final_printed": final_printed, "target_quantity": run["target_quantity"] if run else None})
        wo = query_one(conn, "SELECT * FROM work_orders WHERE id=?", (wo_id,))
    return _wo_dict(conn, wo)


def _wo_dict(conn: sqlite3.Connection, wo: dict[str, Any]) -> dict[str, Any]:
    from .serializers import serialize_work_order
    return serialize_work_order(wo)

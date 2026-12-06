"""审计事件与按角色派生的真实待办（不依赖前端默认值）。"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from .db import now_iso, query_all, query_one


def add_event(
    conn: sqlite3.Connection,
    action: str,
    *,
    order_id: int | None = None,
    user: dict[str, Any] | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        "INSERT INTO audit_events (order_id, actor_id, actor_name, actor_role, action, detail, created_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (
            order_id,
            user["id"] if user else None,
            user["display_name"] if user else None,
            user["role"] if user else None,
            action,
            json.dumps(detail or {}, ensure_ascii=False),
            now_iso(),
        ),
    )


def list_timeline(conn: sqlite3.Connection, order_id: int, limit: int = 200) -> list[dict[str, Any]]:
    rows = query_all(
        conn,
        "SELECT * FROM audit_events WHERE order_id=? ORDER BY id DESC LIMIT ?",
        (order_id, limit),
    )
    for r in rows:
        try:
            r["detail"] = json.loads(r.get("detail") or "{}")
        except json.JSONDecodeError:
            r["detail"] = {}
    return rows


def _todo(kind: str, title: str, *, order_id: int, order_no: str, ref_id: int | None = None,
          ref_type: str = "", detail: str = "", created_at: str | None = None) -> dict[str, Any]:
    return {
        "kind": kind,
        "title": title,
        "order_id": order_id,
        "order_no": order_no,
        "ref_id": ref_id,
        "ref_type": ref_type,
        "detail": detail,
        "created_at": created_at,
    }


def todos_for_user(conn: sqlite3.Connection, user: dict[str, Any]) -> list[dict[str, Any]]:
    """所有待办均由数据库中的真实请求/任务状态派生。"""
    role = user["role"]
    uid = user["id"]
    todos: list[dict[str, Any]] = []

    if role == "customer":
        orders = query_all(conn, "SELECT * FROM orders WHERE customer_id=? ORDER BY id DESC", (uid,))
        for o in orders:
            if o["status"] in ("cancelled", "completed"):
                continue
            # 待接受的报价（取最新 open）
            q = query_one(
                conn,
                "SELECT * FROM quotes WHERE order_id=? AND status='open' ORDER BY id DESC LIMIT 1",
                (o["id"],),
            )
            if q:
                expired = q["valid_until"] < now_iso()
                todos.append(_todo(
                    "quote_accept",
                    f"报价待接受：{q['amount_fen'] / 100:.2f} 元" + ("（已过有效期，需客服重新报价）" if expired else ""),
                    order_id=o["id"], order_no=o["order_no"], ref_id=q["id"], ref_type="quote",
                    detail=f"报价行 {len(json.loads(q['lines_json']))} 项，有效期至 {q['valid_until']}",
                    created_at=q["created_at"],
                ))
            # 待客户审批的校样
            tasks = query_all(
                conn,
                """SELECT t.*, p.version_no, p.proof_uuid FROM review_tasks t
                   JOIN proof_versions p ON p.id=t.proof_version_id
                   WHERE p.order_id=? AND t.track='customer' AND t.status='pending'
                     AND t.valid=1 AND t.requested_at IS NOT NULL AND p.is_current=1
                   ORDER BY t.requested_at""",
                (o["id"],),
            )
            for t in tasks:
                todos.append(_todo(
                    "customer_review",
                    f"校样 v{t['version_no']} 待您明确批准或退改",
                    order_id=o["id"], order_no=o["order_no"], ref_id=t["proof_version_id"],
                    ref_type="proof", detail=f"请求于 {t['requested_at']} 送出；“已查看”不能替代批准",
                    created_at=t["requested_at"],
                ))
            # 待客户接受的变更报价
            cr = query_one(
                conn,
                "SELECT * FROM change_requests WHERE order_id=? AND status='quoted' ORDER BY id DESC LIMIT 1",
                (o["id"],),
            )
            if cr:
                cq = query_one(conn, "SELECT * FROM quotes WHERE id=?", (cr["quote_id"],))
                todos.append(_todo(
                    "change_quote_accept",
                    f"变更报价待接受：{cq['amount_fen'] / 100:.2f} 元" if cq else "变更报价待接受",
                    order_id=o["id"], order_no=o["order_no"], ref_id=cr["id"], ref_type="change_request",
                    detail="接受后规格才会冻结为新版本，旧工单将停工", created_at=cr["handled_at"] or cr["created_at"],
                ))
            # 取消申请处理中
            crc = query_one(
                conn,
                "SELECT * FROM cancel_requests WHERE order_id=? AND status='requested' ORDER BY id DESC LIMIT 1",
                (o["id"],),
            )
            if crc:
                todos.append(_todo(
                    "cancel_pending", "取消申请等待客服受理",
                    order_id=o["id"], order_no=o["order_no"], ref_id=crc["id"], ref_type="cancel_request",
                    detail=crc["reason"], created_at=crc["created_at"],
                ))
            # 开工后变更：接受费用上限 / 确认最终费用与旧品
            for rv in query_all(conn, "SELECT * FROM revision_orders WHERE order_id=? ORDER BY id", (o["id"],)):
                if rv["status"] == "cap_offered":
                    todos.append(_todo(
                        "revision_cap", f"变更 {rv['revision_no']} 待您接受最坏费用上限",
                        order_id=o["id"], order_no=o["order_no"], ref_id=rv["id"], ref_type="revision",
                        detail=f"上限 {rv['cap_amount_fen']} 分；接受后才停机，最终按实际停止点核算",
                        created_at=rv["updated_at"]))
                elif rv["status"] == "settled" and not rv["customer_confirmed_at"]:
                    todos.append(_todo(
                        "revision_confirm", f"变更 {rv['revision_no']} 最终费用待您确认",
                        order_id=o["id"], order_no=o["order_no"], ref_id=rv["id"], ref_type="revision",
                        detail=f"最终 {rv['final_amount_fen']} 分；未确认不会发放新生产许可",
                        created_at=rv["updated_at"]))
            # 旧稿部分交付待客户接受
            for d in query_all(
                conn,
                "SELECT * FROM stock_dispositions WHERE order_id=? AND kind='partial_delivery' AND status='proposed'",
                (o["id"],),
            ):
                todos.append(_todo(
                    "partial_delivery_due", f"待您决定是否接受 {d['quantity']} 份旧稿部分交付",
                    order_id=o["id"], order_no=o["order_no"], ref_id=d["id"], ref_type="disposition",
                    detail=d["note"], created_at=d["created_at"]))

    elif role == "service":
        for o in query_all(conn, "SELECT * FROM orders WHERE status IN ('pending_quote','quoted') ORDER BY id"):
            open_q = query_one(conn, "SELECT id FROM quotes WHERE order_id=? AND kind='initial' AND status='open'", (o["id"],))
            if not open_q:
                todos.append(_todo("quote_due", f"新需求待报价：{o['title']}", order_id=o["id"], order_no=o["order_no"],
                                   ref_id=o["id"], ref_type="order", detail=f"{o['paper']} / {o['size_label']} / {o['quantity']} 份",
                                   created_at=o["created_at"]))
        for cr in query_all(conn, "SELECT * FROM change_requests WHERE status IN ('requested','quoted') ORDER BY id"):
            o = query_one(conn, "SELECT order_no FROM orders WHERE id=?", (cr["order_id"],))
            todos.append(_todo(
                "change_quote_due",
                f"变更申请待报价/更新报价：{cr['reason'][:30]}",
                order_id=cr["order_id"], order_no=o["order_no"] if o else "", ref_id=cr["id"], ref_type="change_request",
                detail=cr["status"], created_at=cr["created_at"],
            ))
        for crc in query_all(conn, "SELECT * FROM cancel_requests WHERE status='requested' ORDER BY id"):
            o = query_one(conn, "SELECT order_no FROM orders WHERE id=?", (crc["order_id"],))
            todos.append(_todo(
                "cancel_handle_due", f"取消申请待受理：{crc['reason'][:30]}",
                order_id=crc["order_id"], order_no=o["order_no"] if o else "", ref_id=crc["id"], ref_type="cancel_request",
                created_at=crc["created_at"],
            ))
        # 开工后变更待办
        for rv in query_all(conn, "SELECT * FROM revision_orders ORDER BY id"):
            o = query_one(conn, "SELECT order_no FROM orders WHERE id=?", (rv["order_id"],))
            if rv["status"] == "requested":
                todos.append(_todo(
                    "revision_stop_due", f"变更 {rv['revision_no']} 已受理停机，待查停机回执并结算",
                    order_id=rv["order_id"], order_no=o["order_no"] if o else "", ref_id=rv["id"], ref_type="revision",
                    detail=f"策略 {rv['strategy']}；受理时已印 {rv['printed_at_request']} 份", created_at=rv["created_at"]))
            elif rv["status"] in ("cap_offered", "cap_accepted"):
                todos.append(_todo(
                    "revision_cap_due", f"变更 {rv['revision_no']} 费用上限流程中（{rv['status']}）",
                    order_id=rv["order_id"], order_no=o["order_no"] if o else "", ref_id=rv["id"], ref_type="revision",
                    detail="等待客户接受上限或停机回执", created_at=rv["updated_at"]))
            elif rv["status"] == "stopped":
                todos.append(_todo(
                    "revision_settle_due", f"变更 {rv['revision_no']} 已停机（停在第 {rv['stopped_sequence']} 份），待按实结算",
                    order_id=rv["order_id"], order_no=o["order_no"] if o else "", ref_id=rv["id"], ref_type="revision",
                    created_at=rv["updated_at"]))
            elif rv["status"] == "settled" and not rv["service_confirmed_at"]:
                todos.append(_todo(
                    "revision_service_confirm_due", f"变更 {rv['revision_no']} 结算明细待客服确认",
                    order_id=rv["order_id"], order_no=o["order_no"] if o else "", ref_id=rv["id"], ref_type="revision",
                    detail=f"最终 {rv['final_amount_fen']} 分", created_at=rv["updated_at"]))
        for d in query_all(
            conn,
            "SELECT * FROM stock_dispositions WHERE status='proposed' AND kind IN ('scrap','quarantine') ORDER BY id",
        ):
            o = query_one(conn, "SELECT order_no FROM orders WHERE id=?", (d["order_id"],))
            todos.append(_todo(
                "disposition_approve_due", f"旧品处置待客服批准：{d['kind']} {d['quantity']} 份",
                order_id=d["order_id"], order_no=o["order_no"] if o else "", ref_id=d["id"], ref_type="disposition",
                detail=d["note"], created_at=d["created_at"]))

    elif role == "prepress":
        # 内审待办
        for t in query_all(
            conn,
            """SELECT t.*, p.order_id, p.version_no, o.order_no FROM review_tasks t
               JOIN proof_versions p ON p.id=t.proof_version_id
               JOIN orders o ON o.id=p.order_id
               WHERE t.track='internal' AND t.status='pending' AND t.valid=1
               ORDER BY t.created_at""",
        ):
            todos.append(_todo("internal_review", f"内审待办理：{t['order_no']} 校样 v{t['version_no']}",
                               order_id=t["order_id"], order_no=t["order_no"], ref_id=t["proof_version_id"],
                               ref_type="proof", created_at=t["created_at"]))
        # 内审已过、尚未送客户
        for p in query_all(
            conn,
            """SELECT p.*, o.order_no FROM proof_versions p JOIN orders o ON o.id=p.order_id
               WHERE p.is_current=1 AND p.spec_version=o.spec_version""",
        ):
            ct = query_one(conn, "SELECT * FROM review_tasks WHERE proof_version_id=? AND track='customer'", (p["id"],))
            it = query_one(conn, "SELECT * FROM review_tasks WHERE proof_version_id=? AND track='internal'", (p["id"],))
            if it and it["status"] == "approved" and it["valid"] == 1 and ct and ct["requested_at"] is None:
                todos.append(_todo("send_customer", f"内审已通过，待送客户：{p['order_no']} v{p['version_no']}",
                                   order_id=p["order_id"], order_no=p["order_no"], ref_id=p["id"], ref_type="proof",
                                   created_at=it["acted_at"]))
            # 任一轨退改 → 待上传新稿
            rejected = query_all(
                conn,
                "SELECT track, note, acted_at FROM review_tasks WHERE proof_version_id=? AND status='rejected'",
                (p["id"],),
            )
            if rejected:
                tracks = "、".join("内审" if r["track"] == "internal" else "客户" for r in rejected)
                todos.append(_todo("rework_due", f"{tracks}退改，待上传新版校样：{p['order_no']} v{p['version_no']}",
                                   order_id=p["order_id"], order_no=p["order_no"], ref_id=p["id"], ref_type="proof",
                                   detail="；".join(r["note"] for r in rejected if r["note"])[:200],
                                   created_at=max(r["acted_at"] or p["created_at"] for r in rejected)))

    elif role == "workshop":
        for p in query_all(
            conn,
            """SELECT pm.*, o.order_no, o.title FROM permits pm JOIN orders o ON o.id=pm.order_id
               WHERE pm.status='issued' ORDER BY pm.issued_at""",
        ):
            todos.append(_todo("claim_due", f"生产许可待领取：{p['permit_no']}（{p['order_no']} {p['title']}）",
                               order_id=p["order_id"], order_no=p["order_no"], ref_id=p["id"], ref_type="permit",
                               created_at=p["issued_at"]))
        for wo in query_all(
            conn,
            """SELECT wo.*, o.order_no FROM work_orders wo JOIN orders o ON o.id=wo.order_id
               WHERE wo.status='active' ORDER BY wo.started_at DESC""",
        ):
            todos.append(_todo("work_active", f"进行中工单 {wo['wo_no']}：{wo['order_no']}（{wo['operator_name']}）",
                               order_id=wo["order_id"], order_no=wo["order_no"], ref_id=wo["id"], ref_type="work_order",
                               detail=f"工位 {wo['station'] or '未填'}，开工 {wo['started_at']}", created_at=wo["started_at"]))
        for wo in query_all(
            conn,
            """SELECT wo.*, o.order_no FROM work_orders wo JOIN orders o ON o.id=wo.order_id
               WHERE wo.status='stopped' ORDER BY wo.stopped_at DESC LIMIT 10""",
        ):
            todos.append(_todo("work_stopped", f"已停工工单 {wo['wo_no']}：{wo['stop_reason'][:40]}",
                               order_id=wo["order_id"], order_no=wo["order_no"], ref_id=wo["id"], ref_type="work_order",
                               detail=wo["stop_reason"], created_at=wo["stopped_at"]))
        # 停机指令已签发但回执未确认（可能丢失/迟到），提醒车间按原停止号核对
        for s in query_all(
            conn,
            """SELECT s.*, o.order_no FROM stop_commands s JOIN orders o ON o.id=s.order_id
               WHERE s.status IN ('issued','delivered') ORDER BY s.id""",
        ):
            todos.append(_todo("stop_receipt_due", f"停机指令 {s['stop_no']} 回执待确认（可丢失/迟到）",
                               order_id=s["order_id"], order_no=s["order_no"], ref_id=s["id"], ref_type="stop_command",
                               detail=f"生产代 {s['run_generation']}；可按停止号查询或重投", created_at=s["created_at"]))
        # 已暂停（停机）的生产运行，等待旧品处置或恢复
        for r in query_all(
            conn,
            """SELECT r.*, o.order_no FROM production_runs r JOIN orders o ON o.id=r.order_id
               WHERE r.status='paused' ORDER BY r.id""",
        ):
            todos.append(_todo("run_paused_due", f"印机已暂停：{r['run_no']} 已印 {r['printed_total']} 份，待处置旧品",
                               order_id=r["order_id"], order_no=r["order_no"], ref_id=r["id"], ref_type="production_run",
                               detail="报废/部分交付/隔离后再恢复或开新稿", created_at=r["paused_sim_minutes"]))

    return todos

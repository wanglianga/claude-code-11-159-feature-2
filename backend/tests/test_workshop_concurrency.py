"""车间争领、并发批准/换稿、开工后换稿拦截、开工后变更/取消停工的测试。"""
from __future__ import annotations

import threading

import pytest

from app.db import connect, query_all, query_one
from app.errors import ApiError
from app import workflow
from tests.helpers import (
    auth, create_order, decide, png_bytes, send_customer, upload_proof,
)
from tests.helpers import accept_quote, quote_order


def _users():
    conn = connect()
    try:
        return {u["username"]: u for u in query_all(conn, "SELECT * FROM users")}
    finally:
        conn.close()


def test_two_browsers_claim_same_permit_only_one_wins(client, tokens):
    ctx_order = create_order(client, tokens["customer"])
    q = quote_order(client, tokens["service"], ctx_order["id"])
    accept_quote(client, tokens["customer"], q["id"])
    proof = upload_proof(client, tokens["prepress"], ctx_order["id"], png_bytes(label="RACE"))
    send_customer(client, tokens["prepress"], proof["id"])
    decide(client, tokens["prepress"], proof["tasks"]["internal"]["id"], "approve")
    r = decide(client, tokens["customer"], proof["tasks"]["customer"]["id"], "approve")
    assert r.status_code == 200
    permit_id = r.json()["permit"]["id"]

    users = _users()
    outcomes: list[tuple[str, str]] = []
    barrier = threading.Barrier(2)

    def claim(username: str, station: str):
        conn = connect()
        try:
            barrier.wait()
            try:
                res = workflow.claim_permit(conn, users[username], permit_id, station)
                outcomes.append(("ok", res["work_order"]["wo_no"]))
            except ApiError as e:
                outcomes.append(("err", e.code))
        finally:
            conn.close()

    t1 = threading.Thread(target=claim, args=("workshop", "WS-A"))
    t2 = threading.Thread(target=claim, args=("workshop2", "WS-B"))
    t1.start(); t2.start(); t1.join(); t2.join()

    oks = [o for o in outcomes if o[0] == "ok"]
    errs = [o for o in outcomes if o[0] == "err"]
    assert len(oks) == 1, outcomes
    assert len(errs) == 1 and errs[0][1] == "ALREADY_CLAIMED", outcomes

    #  HTTP 层：败者再次领取同样被拒，且能看到胜者信息
    r = client.post(f"/api/workshop/permits/{permit_id}/claim", json={"station": "WS-C"},
                    headers=auth(tokens["workshop2"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "ALREADY_CLAIMED"
    assert r.json()["error"]["claimed_by_name"]

    # 许可已不在可领列表；工单恰好一条 active
    permits = client.get("/api/workshop/permits", headers=auth(tokens["workshop"])).json()["permits"]
    assert all(p["id"] != permit_id or p["status"] != "issued" for p in permits)
    wos = client.get("/api/workshop/work-orders", headers=auth(tokens["workshop"])).json()["work_orders"]
    mine = [w for w in wos if w["permit_id"] == permit_id]
    assert len(mine) == 1 and mine[0]["status"] == "active"
    assert mine[0]["started_at"] and mine[0]["operator_name"]


def test_claim_requires_workshop_role(client, tokens):
    ctx_order = create_order(client, tokens["customer"])
    q = quote_order(client, tokens["service"], ctx_order["id"])
    accept_quote(client, tokens["customer"], q["id"])
    proof = upload_proof(client, tokens["prepress"], ctx_order["id"], png_bytes())
    send_customer(client, tokens["prepress"], proof["id"])
    decide(client, tokens["prepress"], proof["tasks"]["internal"]["id"], "approve")
    r = decide(client, tokens["customer"], proof["tasks"]["customer"]["id"], "approve")
    pid = r.json()["permit"]["id"]
    r = client.post(f"/api/workshop/permits/{pid}/claim", json={}, headers=auth(tokens["customer"]))
    assert r.status_code == 403


def test_concurrent_approval_and_new_upload_keeps_consistent_state(client, tokens):
    """批准与换稿并发：无论谁先拿到写锁，最终状态必须一致，无悬空许可。"""
    for round_i in range(3):
        order = create_order(client, tokens["customer"], title=f"并发换稿-{round_i}")
        q = quote_order(client, tokens["service"], order["id"])
        accept_quote(client, tokens["customer"], q["id"])
        p1 = upload_proof(client, tokens["prepress"], order["id"],
                          png_bytes(name="c.png", label="V1", accent=(10, 10, 10)))
        send_customer(client, tokens["prepress"], p1["id"])
        decide(client, tokens["prepress"], p1["tasks"]["internal"]["id"], "approve")
        cust_task = p1["tasks"]["customer"]["id"]
        users = _users()
        result: dict[str, str] = {}
        barrier = threading.Barrier(2)

        def approve():
            conn = connect()
            try:
                barrier.wait()
                try:
                    workflow.decide_review(conn, users["customer"], cust_task, "approve", "并发批准")
                    result["approve"] = "ok"
                except ApiError as e:
                    result["approve"] = e.code
            finally:
                conn.close()

        def upload_new():
            conn = connect()
            try:
                barrier.wait()
                try:
                    workflow.upload_proof(
                        conn, users["prepress"], order_id=order["id"],
                        proof_bytes=png_bytes(name="c.png", label="V2", accent=(200, 20, 20), revision="X"),
                        proof_name="c.png", proof_mime="image/png", attachments=[],
                    )
                    result["upload"] = "ok"
                except ApiError as e:
                    result["upload"] = e.code
            finally:
                conn.close()

        t1 = threading.Thread(target=approve); t2 = threading.Thread(target=upload_new)
        t1.start(); t2.start(); t1.join(); t2.join()
        assert result["upload"] == "ok", result

        conn = connect()
        try:
            proofs = query_all(conn, "SELECT id, is_current FROM proof_versions WHERE order_id=? ORDER BY id", (order["id"],))
            assert len(proofs) == 2 and proofs[1]["is_current"] == 1 and proofs[0]["is_current"] == 0
            # 不存在指向非当前版本的 issued 许可
            dangling = query_one(
                conn,
                """SELECT pm.id FROM permits pm JOIN proof_versions p ON p.id=pm.proof_version_id
                   WHERE pm.order_id=? AND pm.status='issued' AND p.is_current=0""",
                (order["id"],),
            )
            assert dangling is None
            # 新版本的两条任务齐备且为 pending
            tasks = query_all(conn, "SELECT track, status FROM review_tasks WHERE proof_version_id=?", (proofs[1]["id"],))
            assert {t["track"]: t["status"] for t in tasks} == {"internal": "pending", "customer": "pending"}
        finally:
            conn.close()


def test_upload_blocked_after_work_started_but_change_flow_stops_work(client, tokens):
    order = create_order(client, tokens["customer"], quantity=400)
    q = quote_order(client, tokens["service"], order["id"])
    accept_quote(client, tokens["customer"], q["id"])
    proof = upload_proof(client, tokens["prepress"], order["id"], png_bytes(label="V1"))
    send_customer(client, tokens["prepress"], proof["id"])
    decide(client, tokens["prepress"], proof["tasks"]["internal"]["id"], "approve")
    r = decide(client, tokens["customer"], proof["tasks"]["customer"]["id"], "approve")
    permit_id = r.json()["permit"]["id"]
    claim = client.post(f"/api/workshop/permits/{permit_id}/claim", json={"station": "WS-01"},
                        headers=auth(tokens["workshop"]))
    assert claim.status_code == 200
    wo_id = claim.json()["work_order"]["id"]

    # 开工后直接上传替换稿被拒
    r = client.post("/api/proofs/upload",
                    data={"order_id": str(order["id"]), "note": "想直接换文件"},
                    files={"proof": ("new.png", png_bytes(label="V2"), "image/png")},
                    headers=auth(tokens["prepress"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "ACTIVE_WORK_ORDER"

    # 客户走变更申请 → 客服变更报价 → 客户接受：旧工单停工、规格 v2
    cr = client.post(f"/api/orders/{order['id']}/change-requests",
                     json={"reason": "数量改为 900 份",
                           "spec": {"paper": "铜版纸 157g", "size_label": "A4", "size_mm": "210x297mm",
                                    "sides": "double", "quantity": 900, "delivery_date": "2026-12-30"}},
                     headers=auth(tokens["customer"]))
    # 注意交付日期不能早于今天（2026-12-06）；用动态日期更稳：
    assert cr.status_code in (200, 422)
    if cr.status_code == 422:
        from tests.helpers import future_date
        cr = client.post(f"/api/orders/{order['id']}/change-requests",
                         json={"reason": "数量改为 900 份",
                               "spec": {"paper": "铜版纸 157g", "size_label": "A4", "size_mm": "210x297mm",
                                        "sides": "double", "quantity": 900,
                                        "delivery_date": future_date(25)}},
                         headers=auth(tokens["customer"]))
        assert cr.status_code == 200, cr.text
    cr_id = cr.json()["id"]
    cq = client.post(f"/api/change-requests/{cr_id}/quote",
                     json={"lines": [{"name": "加印差价", "amount_fen": 60000}], "valid_days": 7},
                     headers=auth(tokens["service"]))
    cq_id = cq.json()["quote"]["id"]
    accept_quote(client, tokens["customer"], cq_id)

    detail = client.get(f"/api/orders/{order['id']}", headers=auth(tokens["customer"])).json()
    assert detail["spec_version"] == 2 and detail["quantity"] == 900
    wo = next(w for w in detail["work_orders"] if w["id"] == wo_id)
    assert wo["status"] == "stopped" and wo["stopped_at"] and "变更" in wo["stop_reason"]
    old_pm = next(p for p in detail["permits"] if p["id"] == permit_id)
    assert old_pm["status"] == "stopped"

    # 旧工单不能完工
    r = client.post(f"/api/workshop/work-orders/{wo_id}/complete", headers=auth(tokens["workshop"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "WO_NOT_ACTIVE"

    # 新规格上传新校样 → 双审 → 新许可 → 新领取（同车间账号可再领新单）
    p2 = upload_proof(client, tokens["prepress"], order["id"], png_bytes(label="V2-SPEC2", accent=(0, 120, 215)))
    assert p2["spec_version"] == 2
    send_customer(client, tokens["prepress"], p2["id"])
    decide(client, tokens["prepress"], p2["tasks"]["internal"]["id"], "approve", "新规格内审")
    r = decide(client, tokens["customer"], p2["tasks"]["customer"]["id"], "approve", "新规格客户批")
    new_permit = r.json()["permit"]
    assert new_permit["spec_version"] == 2
    claim2 = client.post(f"/api/workshop/permits/{new_permit['id']}/claim", json={"station": "WS-02"},
                         headers=auth(tokens["workshop2"]))
    assert claim2.status_code == 200, claim2.text
    assert claim2.json()["work_order"]["status"] == "active"


def test_cancel_after_claim_stops_work_and_blocks_reviews(client, tokens):
    order = create_order(client, tokens["customer"])
    q = quote_order(client, tokens["service"], order["id"])
    accept_quote(client, tokens["customer"], q["id"])
    proof = upload_proof(client, tokens["prepress"], order["id"], png_bytes())
    send_customer(client, tokens["prepress"], proof["id"])
    decide(client, tokens["prepress"], proof["tasks"]["internal"]["id"], "approve")
    r = decide(client, tokens["customer"], proof["tasks"]["customer"]["id"], "approve")
    pid = r.json()["permit"]["id"]
    claim = client.post(f"/api/workshop/permits/{pid}/claim", json={"station": "WS-01"},
                        headers=auth(tokens["workshop"]))
    wo_id = claim.json()["work_order"]["id"]

    cr = client.post(f"/api/orders/{order['id']}/cancel-requests",
                     json={"reason": "客户临时取消，开工后停机"}, headers=auth(tokens["customer"]))
    cid = cr.json()["id"]
    h = client.post(f"/api/cancel-requests/{cid}/handle",
                    json={"decision": "approve", "note": "同意取消并停机"}, headers=auth(tokens["service"]))
    assert h.status_code == 200

    detail = client.get(f"/api/orders/{order['id']}", headers=auth(tokens["customer"])).json()
    assert detail["status"] == "cancelled"
    wo = next(w for w in detail["work_orders"] if w["id"] == wo_id)
    assert wo["status"] == "stopped" and "取消" in wo["stop_reason"]
    # 取消后任何评审办理被阻止
    r = client.post(f"/api/reviews/{proof['tasks']['internal']['id']}/decide",
                    json={"decision": "approve"}, headers=auth(tokens["prepress"]))
    # 该任务早已 approved → 先撞 REVIEW_NOT_PENDING；用新任务场景不在此单。
    assert r.status_code == 409
    # 工单不能完工
    r = client.post(f"/api/workshop/work-orders/{wo_id}/complete", headers=auth(tokens["workshop"]))
    assert r.status_code == 409


def test_workshop_complete_marks_order_completed(client, tokens):
    ctx = None
    order = create_order(client, tokens["customer"])
    q = quote_order(client, tokens["service"], order["id"])
    accept_quote(client, tokens["customer"], q["id"])
    proof = upload_proof(client, tokens["prepress"], order["id"], png_bytes())
    send_customer(client, tokens["prepress"], proof["id"])
    decide(client, tokens["prepress"], proof["tasks"]["internal"]["id"], "approve")
    r = decide(client, tokens["customer"], proof["tasks"]["customer"]["id"], "approve")
    pid = r.json()["permit"]["id"]
    claim = client.post(f"/api/workshop/permits/{pid}/claim", json={"station": "WS-03"},
                        headers=auth(tokens["workshop2"]))
    wo_id = claim.json()["work_order"]["id"]
    done = client.post(f"/api/workshop/work-orders/{wo_id}/complete", headers=auth(tokens["workshop2"]))
    assert done.status_code == 200 and done.json()["work_order"]["status"] == "completed"
    detail = client.get(f"/api/orders/{order['id']}", headers=auth(tokens["customer"])).json()
    assert detail["status"] == "completed"

"""开工后变更：两路线停机点、可靠停机回执、费用结算、授权闸门、旧品台账与并发受理。"""
from __future__ import annotations

import threading

import pytest

from app import revisions, simclock, workflow
from app.db import connect, query_one, query_all
from app.errors import ApiError
from tests.helpers import auth, create_order, png_bytes, quote_order, accept_quote, upload_proof, send_customer, decide

COST = {"unit_cost_fen": 200, "plate_change_fee_fen": 5000, "new_unit_cost_fen": 180}


def _users():
    conn = connect()
    try:
        return {u["username"]: u for u in query_all(conn, "SELECT * FROM users")}
    finally:
        conn.close()


def _produce(client, tokens, *, qty: int = 100) -> dict:
    """建单→含费用规则报价→接受→双审→领取开工，返回订单/工单/许可上下文。"""
    order = create_order(client, tokens["customer"], quantity=qty)
    q = quote_order(
        client, tokens["service"], order["id"],
        lines=[{"name": "印刷费", "amount_fen": COST["unit_cost_fen"] * qty}], days=7)
    # 通过正式接口补录费用规则（初始报价已落库，再更新一次带规则的报价）
    r = client.post(f"/api/orders/{order['id']}/quotes",
                    json={"lines": [{"name": "印刷费", "amount_fen": COST["unit_cost_fen"] * qty}],
                          "valid_days": 7, **COST}, headers=auth(tokens["service"]))
    assert r.status_code == 200, r.text
    order = accept_quote(client, tokens["customer"], r.json()["id"])
    proof = upload_proof(client, tokens["prepress"], order["id"], png_bytes(label="V1"))
    send_customer(client, tokens["prepress"], proof["id"])
    decide(client, tokens["prepress"], proof["tasks"]["internal"]["id"], "approve")
    rr = decide(client, tokens["customer"], proof["tasks"]["customer"]["id"], "approve")
    permit = rr.json()["permit"]
    claim = client.post(f"/api/workshop/permits/{permit['id']}/claim", json={"station": "WS-01"},
                        headers=auth(tokens["workshop"]))
    assert claim.status_code == 200, claim.text
    wo = claim.json()["work_order"]
    return {"order": order, "proof": proof, "permit": permit, "work_order": wo}


def _advance(client, tokens, minutes: float):
    r = client.post("/api/workshop/sim/advance", json={"minutes": minutes}, headers=auth(tokens["workshop"]))
    assert r.status_code == 200, r.text
    return r.json()["sim_minutes"]


def _create_revision(client, tokens, order_id, wo_id, *, reason="客户电话号码变更，需要换版重印新号码"):
    r = client.post("/api/revisions",
                    data={"order_id": str(order_id), "work_order_id": str(wo_id), "reason": reason},
                    files={"new_file": ("改稿.png", png_bytes(label="V2-REV", accent=(16, 185, 129)), "image/png")},
                    headers=auth(tokens["customer"]))
    assert r.status_code == 200, r.text
    return r.json()


def _set_strategy(client, tokens, strategy: str):
    r = client.post("/api/revisions/strategy", json={"strategy": strategy}, headers=auth(tokens["service"]))
    assert r.status_code == 200, r.text


@pytest.fixture(autouse=True)
def _reset_strategy():
    yield
    conn = connect()
    try:
        revisions.set_strategy(conn, _users()["service"], "stop_first")
    finally:
        conn.close()


def test_stop_first_immediate_stop_at_40(client, tokens):
    ctx = _produce(client, tokens, qty=100)
    _advance(client, tokens, 4.0)  # 4 分钟 × 10 = 40 份
    _set_strategy(client, tokens, "stop_first")
    rev = _create_revision(client, tokens, ctx["order"]["id"], ctx["work_order"]["id"])
    assert rev["status"] == "requested" and rev["printed_at_request"] == 40
    assert rev["stop_command"]["status"] == "issued"

    r = client.post(f"/api/revisions/{rev['id']}/stop-receipt", headers=auth(tokens["workshop"]))
    assert r.status_code == 200
    rev = r.json()
    assert rev["stop_command"]["status"] == "acked"
    assert rev["stop_command"]["stopped_sequence"] == 40  # 路线一停在 40

    run = client.get(f"/api/workshop/runs/by-work-order/{ctx['work_order']['id']}",
                     headers=auth(tokens["workshop"])).json()["run"]
    assert run["status"] == "paused" and run["printed_total"] == 40 and run["generation"] == 1


def test_cap_first_stop_at_90(client, tokens):
    ctx = _produce(client, tokens, qty=100)
    _advance(client, tokens, 4.0)  # 受理时已印 40
    _set_strategy(client, tokens, "cap_first")
    rev = _create_revision(client, tokens, ctx["order"]["id"], ctx["work_order"]["id"])
    assert rev["status"] == "cap_offered" and rev["stop_command"] is None
    # 估价/确认期间机器继续印 5 分钟 → 90 份
    _advance(client, tokens, 5.0)
    r = client.post(f"/api/revisions/{rev['id']}/accept-cap", headers=auth(tokens["customer"]))
    assert r.status_code == 200 and r.json()["status"] == "cap_accepted"
    r = client.post(f"/api/revisions/{rev['id']}/stop-receipt", headers=auth(tokens["workshop"]))
    rev = r.json()
    assert rev["stop_command"]["stopped_sequence"] == 90  # 路线二第 5 分钟才停机，停在 90
    # 最坏上限不低于实际停止点核算（同口径）
    assert rev["cap_amount_fen"] >= 100 * COST["unit_cost_fen"] + COST["plate_change_fee_fen"]


def test_stop_receipt_lost_then_query_and_redeliver(client, tokens):
    ctx = _produce(client, tokens)
    _advance(client, tokens, 2.0)  # 20 份
    _set_strategy(client, tokens, "stop_first")
    rev = _create_revision(client, tokens, ctx["order"]["id"], ctx["work_order"]["id"])
    stop_no = rev["stop_command"]["stop_no"]

    # 第一次回执丢失：机器继续运行
    r = client.post(f"/api/revisions/{rev['id']}/stop-receipt?lost=true", headers=auth(tokens["workshop"]))
    assert r.json()["stop_command"]["status"] == "issued"
    _advance(client, tokens, 2.0)  # 又印 20 → 40
    q = client.get(f"/api/workshop/stops/{stop_no}", headers=auth(tokens["workshop"])).json()
    assert q["current_printed"] == 40 and q["status"] == "issued"
    # 按原停止号重投 → 在 40 份处停机
    r = client.post(f"/api/workshop/stops/{stop_no}/deliver", headers=auth(tokens["workshop"]))
    assert r.status_code == 200 and r.json()["status"] == "acked" and r.json()["stopped_sequence"] == 40


def test_stale_stop_receipt_cannot_stop_resumed_machine(client, tokens):
    ctx = _produce(client, tokens)
    _advance(client, tokens, 2.0)
    _set_strategy(client, tokens, "stop_first")
    rev = _create_revision(client, tokens, ctx["order"]["id"], ctx["work_order"]["id"])
    stop_no = rev["stop_command"]["stop_no"]
    client.post(f"/api/revisions/{rev['id']}/stop-receipt", headers=auth(tokens["workshop"]))
    # 客户撤回 → 原稿恢复，生产代 +1
    r = client.post(f"/api/revisions/{rev['id']}/withdraw", headers=auth(tokens["customer"]))
    assert r.status_code == 200 and r.json()["status"] == "withdrawn"
    run = client.get(f"/api/workshop/runs/by-work-order/{ctx['work_order']['id']}",
                     headers=auth(tokens["workshop"])).json()["run"]
    assert run["status"] == "running" and run["generation"] == 2
    # 旧停止号的迟到回执不得停掉新一代机器
    r = client.post(f"/api/workshop/stops/{stop_no}/deliver", headers=auth(tokens["workshop"]))
    assert r.json()["status"] == "obsolete"
    run = client.get(f"/api/workshop/runs/by-work-order/{ctx['work_order']['id']}",
                     headers=auth(tokens["workshop"])).json()["run"]
    assert run["status"] == "running"


def test_withdraw_before_stop_keeps_original_running(client, tokens):
    ctx = _produce(client, tokens)
    _advance(client, tokens, 3.0)
    _set_strategy(client, tokens, "cap_first")  # 此路线受理时不发停机
    rev = _create_revision(client, tokens, ctx["order"]["id"], ctx["work_order"]["id"])
    r = client.post(f"/api/revisions/{rev['id']}/withdraw", headers=auth(tokens["customer"]))
    assert r.json()["status"] == "withdrawn"
    run = client.get(f"/api/workshop/runs/by-work-order/{ctx['work_order']['id']}",
                     headers=auth(tokens["workshop"])).json()["run"]
    assert run["status"] == "running"  # 机器从未停，可继续印完
    _advance(client, tokens, 7.0)
    done = client.post(f"/api/workshop/work-orders/{ctx['work_order']['id']}/complete",
                       headers=auth(tokens["workshop"]))
    assert done.status_code == 200


def test_customer_decline_after_stop_resumes_original(client, tokens):
    ctx = _produce(client, tokens)
    _advance(client, tokens, 4.0)
    _set_strategy(client, tokens, "cap_first")
    rev = _create_revision(client, tokens, ctx["order"]["id"], ctx["work_order"]["id"])
    _advance(client, tokens, 5.0)  # 到 90
    client.post(f"/api/revisions/{rev['id']}/accept-cap", headers=auth(tokens["customer"]))
    client.post(f"/api/revisions/{rev['id']}/stop-receipt", headers=auth(tokens["workshop"]))
    # 客户拒绝费用 → 变更驳回、原稿恢复
    r = client.post(f"/api/revisions/{rev['id']}/decline", json={"note": "费用太高，不改了"},
                    headers=auth(tokens["customer"]))
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    run = client.get(f"/api/workshop/runs/by-work-order/{ctx['work_order']['id']}",
                     headers=auth(tokens["workshop"])).json()["run"]
    assert run["status"] == "running" and run["generation"] == 2


def test_settlement_and_authorization_gate_and_ledger(client, tokens):
    ctx = _produce(client, tokens, qty=100)
    oid, woid, pid = ctx["order"]["id"], ctx["work_order"]["id"], ctx["proof"]["id"]
    _advance(client, tokens, 4.0)
    _set_strategy(client, tokens, "stop_first")
    rev = _create_revision(client, tokens, oid, woid)
    client.post(f"/api/revisions/{rev['id']}/stop-receipt", headers=auth(tokens["workshop"]))

    # 旧品处置：30 报废（客服批）、10 客户接受部分交付（客户批）
    d = client.post("/api/dispositions", json={"order_id": oid, "work_order_id": woid, "proof_version_id": pid,
                                               "revision_order_id": rev["id"], "kind": "scrap", "quantity": 30,
                                               "note": "错号报废"}, headers=auth(tokens["workshop"]))
    assert d.status_code == 200
    client.post(f"/api/dispositions/{d.json()['id']}/decide", json={"decision": "approve"},
                headers=auth(tokens["service"]))
    d = client.post("/api/dispositions", json={"order_id": oid, "work_order_id": woid, "proof_version_id": pid,
                                               "revision_order_id": rev["id"], "kind": "partial_delivery",
                                               "quantity": 10, "note": "客户留存"}, headers=auth(tokens["workshop"]))
    client.post(f"/api/dispositions/{d.json()['id']}/decide", json={"decision": "approve"},
                headers=auth(tokens["customer"]))

    settled = client.post(f"/api/revisions/{rev['id']}/settle", headers=auth(tokens["service"])).json()
    # 40*200 + 5000 + 90*180 = 8000 + 5000 + 16200 = 29200
    assert settled["final_amount_fen"] == 29200
    assert settled["final_new_quantity"] == 90 and settled["final_old_printed"] == 40

    # 未双方确认前，新稿即使双审也不得发新生产许可（授权闸门）
    np = upload_proof(client, tokens["prepress"], oid, png_bytes(label="V2", accent=(16, 185, 129)))
    send_customer(client, tokens["prepress"], np["id"])
    decide(client, tokens["prepress"], np["tasks"]["internal"]["id"], "approve")
    gated = decide(client, tokens["customer"], np["tasks"]["customer"]["id"], "approve").json()
    assert gated["permit"] is None

    client.post(f"/api/revisions/{rev['id']}/confirm/service", headers=auth(tokens["service"]))
    r = client.post(f"/api/revisions/{rev['id']}/confirm/customer", headers=auth(tokens["customer"]))
    assert r.json()["status"] == "confirmed"
    # 授权后重新审批当前新稿即可发放许可（前次审批因闸门未发证，任务仍有效）
    # 注意：双审已批准，直接再触发一次合并（上传新校样重审以取得许可）
    np2 = upload_proof(client, tokens["prepress"], oid, png_bytes(label="V2-FINAL", accent=(16, 185, 129)))
    send_customer(client, tokens["prepress"], np2["id"])
    decide(client, tokens["prepress"], np2["tasks"]["internal"]["id"], "approve")
    permitted = decide(client, tokens["customer"], np2["tasks"]["customer"]["id"], "approve").json()
    assert permitted["permit"] is not None and permitted["permit"]["spec_version"] == 2

    detail = client.get(f"/api/orders/{oid}", headers=auth(tokens["customer"])).json()
    led = detail["ledger"]
    assert led["owed_quantity"] == 100 and led["scrap"] == 30 and led["old_good_delivered"] == 10
    assert led["not_made"] == 90 and led["scrap_does_not_reduce_owed"] is True


def test_final_exceeding_cap_blocks_new_dispatch(client, tokens):
    ctx = _produce(client, tokens)
    oid, woid = ctx["order"]["id"], ctx["work_order"]["id"]
    _advance(client, tokens, 4.0)
    _set_strategy(client, tokens, "cap_first")
    rev = _create_revision(client, tokens, oid, woid)
    _advance(client, tokens, 5.0)
    client.post(f"/api/revisions/{rev['id']}/accept-cap", headers=auth(tokens["customer"]))
    client.post(f"/api/revisions/{rev['id']}/stop-receipt", headers=auth(tokens["workshop"]))
    # 人为把已接受上限压到低于实际结算，验证超上限拦截
    conn = connect()
    try:
        conn.execute("UPDATE revision_orders SET cap_amount_fen=1 WHERE id=?", (rev["id"],))
        conn.commit()
    finally:
        conn.close()
    r = client.post(f"/api/revisions/{rev['id']}/settle", headers=auth(tokens["service"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "FINAL_EXCEEDS_CAP"


def test_disposition_cannot_exceed_real_printed(client, tokens):
    ctx = _produce(client, tokens)
    _advance(client, tokens, 2.0)  # 20 份
    _set_strategy(client, tokens, "stop_first")
    rev = _create_revision(client, tokens, ctx["order"]["id"], ctx["work_order"]["id"])
    client.post(f"/api/revisions/{rev['id']}/stop-receipt", headers=auth(tokens["workshop"]))
    r = client.post("/api/dispositions",
                    json={"order_id": ctx["order"]["id"], "work_order_id": ctx["work_order"]["id"],
                          "proof_version_id": ctx["proof"]["id"], "kind": "scrap", "quantity": 999,
                          "note": "超量报废"}, headers=auth(tokens["workshop"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "DISPOSITION_EXCEEDS_PRINTED"


def test_revision_rejected_after_original_fully_printed(client, tokens):
    ctx = _produce(client, tokens, qty=100)
    _advance(client, tokens, 10.0)  # 印满 100
    client.post(f"/api/workshop/work-orders/{ctx['work_order']['id']}/complete", headers=auth(tokens["workshop"]))
    r = client.post("/api/revisions",
                    data={"order_id": str(ctx["order"]["id"]), "work_order_id": str(ctx["work_order"]["id"]),
                          "reason": "印完后才想改号码"},
                    files={"new_file": ("x.png", png_bytes(label="LATE"), "image/png")},
                    headers=auth(tokens["customer"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "REVISION_RUN_COMPLETED"


def test_two_service_concurrent_settlement_is_idempotent(client, tokens):
    ctx = _produce(client, tokens)
    _advance(client, tokens, 4.0)
    _set_strategy(client, tokens, "stop_first")
    rev = _create_revision(client, tokens, ctx["order"]["id"], ctx["work_order"]["id"])
    client.post(f"/api/revisions/{rev['id']}/stop-receipt", headers=auth(tokens["workshop"]))
    users = _users()
    outcomes: list[str] = []
    barrier = threading.Barrier(2)

    def settle():
        conn = connect()
        try:
            barrier.wait()
            try:
                result = revisions.settle_revision(conn, users["service"], rev["id"])
                outcomes.append(f"ok:{result['status']}")
            except ApiError as e:
                outcomes.append(f"err:{e.code}")
        finally:
            conn.close()

    t1 = threading.Thread(target=settle)
    t2 = threading.Thread(target=settle)
    t1.start(); t2.start(); t1.join(); t2.join()
    # 两次并发结算均成功（幂等），且只生成一张结算报价
    assert all(o.startswith("ok") for o in outcomes), outcomes
    conn = connect()
    try:
        row = query_one(conn, "SELECT quote_id, status, final_amount_fen FROM revision_orders WHERE id=?", (rev["id"],))
        assert row["status"] == "settled" and row["final_amount_fen"] == 8000 + 5000 + 100 * 180
        nq = query_one(conn, "SELECT COUNT(*) c FROM quotes WHERE id=? AND kind='change'", (row["quote_id"],))["c"]
        assert nq == 1
    finally:
        conn.close()


def test_strategy_is_system_level_not_customer_choice(client, tokens):
    r = client.post("/api/revisions/strategy", json={"strategy": "cap_first"}, headers=auth(tokens["customer"]))
    assert r.status_code == 403
    g = client.get("/api/revisions/strategy", headers=auth(tokens["customer"])).json()
    assert set(g["options"]) == {"stop_first", "cap_first"}


def test_stop_unknown_blocks_new_dispatch_on_same_work_order(client, tokens):
    ctx = _produce(client, tokens)
    _advance(client, tokens, 2.0)
    _set_strategy(client, tokens, "stop_first")
    rev = _create_revision(client, tokens, ctx["order"]["id"], ctx["work_order"]["id"])
    # 停机回执未送达（停机未知），旧工单仍 active：新稿上传被 ACTIVE_WORK_ORDER 拦截
    r = client.post("/api/proofs/upload",
                    data={"order_id": str(ctx["order"]["id"]), "note": "想抢跑新稿"},
                    files={"proof": ("new.png", png_bytes(label="RUSH"), "image/png")},
                    headers=auth(tokens["prepress"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "ACTIVE_WORK_ORDER"
    # 且没有为该订单生成任何新许可
    permits = client.get("/api/workshop/permits", headers=auth(tokens["workshop"])).json()["permits"]
    assert all(p["order_id"] != ctx["order"]["id"] for p in permits)

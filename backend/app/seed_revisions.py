"""开工后变更演示数据：两路线、回执丢失/迟到、撤回、拒费用、旧品处置、新稿再签。

由 :func:`app.seed.seed_demo_data` 在基础订单播种后调用；全部走正式事务函数，
并通过手动推进模拟业务时钟精确控制停机点（10 份/业务分钟）。
"""
from __future__ import annotations

from typing import Any

from . import press, revisions, simclock, workflow
from .db import query_one
from .pngutil import make_proof_png
from . import config


def _png(name: str, label: str, accent: tuple[int, int, int], revision: str = "") -> bytes:
    tmp = config.DATA_DIR / "_seed_tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    return make_proof_png(
        tmp / name, order_no="REV-DEMO", title="REVISION DEMO",
        spec_lines=["A4 210X297MM", "DOUBLE SIDE", "QTY 100", "RATE 10/MIN"],
        version_label=label, accent=accent, revision_note=revision,
    )


def _make_producing_order(conn, users: dict[str, Any], *, title: str, qty: int,
                          cost: dict[str, int]) -> dict[str, Any]:
    cust, svc, pp, ws = users["customer"], users["service"], users["prepress"], users["workshop"]
    from .seed import future_date
    order = workflow.create_order(conn, cust, {
        "title": title, "paper": "铜版纸 157g", "size_label": "A4", "size_mm": "210x297mm",
        "sides": "double", "quantity": qty, "delivery_date": future_date(16), "notes": "开工后变更演示单",
    })
    workflow.create_initial_quote(
        conn, svc, order["id"],
        [{"name": "铜版纸 A4 双面印刷", "amount_fen": cost["unit_cost_fen"] * qty}],
        "初始报价（含变更费用规则）", 7, cost_rules=cost)
    q = query_one(conn, "SELECT id FROM quotes WHERE order_id=? AND status='open' ORDER BY id DESC LIMIT 1",
                  (order["id"],))
    workflow.accept_quote(conn, cust, q["id"])
    png = _png(f"{order['order_no']}-v1.png", "V1", (37, 99, 235))
    proof = workflow.upload_proof(
        conn, pp, order_id=order["id"], proof_bytes=png, proof_name="原稿校样.png",
        proof_mime="image/png", attachments=[], idem_key=None, idem_fingerprint="")
    workflow.send_to_customer(conn, pp, proof["id"])
    workflow.decide_review(conn, pp, proof["tasks"]["internal"]["id"], "approve", "内审通过")
    p = workflow.decide_review(conn, cust, proof["tasks"]["customer"]["id"], "approve", "客户批准原稿")
    permit = p["permit"]
    res = workflow.claim_permit(conn, ws, permit["id"], "WS-01")
    return {"order": order, "proof": proof, "work_order": res["work_order"], "permit": permit}


def seed_revision_scenarios(conn, users: dict[str, Any]) -> None:
    cust, svc, pp, ws = users["customer"], users["service"], users["prepress"], users["workshop"]
    cost = {"unit_cost_fen": 200, "plate_change_fee_fen": 5000, "new_unit_cost_fen": 180}

    # ---- REV-A：路线一 stop_first，100 份已印 40，受理即停停在 40 ----
    a = _make_producing_order(conn, users, title="变更演示A·先停机（电话号码改稿）", qty=100, cost=cost)
    simclock.advance(conn, 4.0)  # 4 分钟 × 10 = 40 份
    revisions.set_strategy(conn, svc, "stop_first")
    rev_a = revisions.create_revision(
        conn, cust, order_id=a["order"]["id"], work_order_id=a["work_order"]["id"],
        reason="客户电话号码变更，需立即停机换版重印", file_bytes=_png("revA-new.png", "V2-PHONE", (16, 185, 129), "PHONE FIXED"),
        filename="改稿-新电话号码.png", mime="image/png")
    # 回执即时送达 → 停在第 40 份
    revisions.deliver_stop_receipt(conn, ws, rev_a["id"], lost=False)
    rev_a = revisions.get_revision(conn, rev_a["id"])
    # 旧品处置：30 报废、10 客户接受部分交付
    d1 = workflow  # noqa: F841
    from . import stock
    disp_scrap = stock.propose_disposition(
        conn, ws, order_id=a["order"]["id"], work_order_id=a["work_order"]["id"],
        proof_version_id=a["proof"]["id"], revision_order_id=rev_a["id"], kind="scrap",
        quantity=30, note="旧号码错稿 30 份报废")
    stock.decide_disposition(conn, svc, disp_scrap["id"], "approve", "客服批准报废")
    disp_part = stock.propose_disposition(
        conn, ws, order_id=a["order"]["id"], work_order_id=a["work_order"]["id"],
        proof_version_id=a["proof"]["id"], revision_order_id=rev_a["id"], kind="partial_delivery",
        quantity=10, note="10 份旧稿客户同意作为内部留存部分交付")
    stock.decide_disposition(conn, cust, disp_part["id"], "approve", "客户接受 10 份旧稿")
    # 按实际停止点结算 → 客服、客户双方确认 → 授权新规格（新稿应印 90 份）
    revisions.settle_revision(conn, svc, rev_a["id"])
    revisions.confirm_revision(conn, svc, rev_a["id"], "service")
    revisions.confirm_revision(conn, cust, rev_a["id"], "customer")
    # 新稿再签：上传新校样 → 双审 → 新生产许可（授权闸门已打开）
    rev_a = revisions.get_revision(conn, rev_a["id"])
    new_proof = workflow.upload_proof(
        conn, pp, order_id=a["order"]["id"], proof_bytes=_png("revA-v2.png", "V2-NEW", (16, 185, 129)),
        proof_name="改稿-新电话号码.png", proof_mime="image/png", attachments=[],
        idem_key=None, idem_fingerprint="")
    workflow.send_to_customer(conn, pp, new_proof["id"])
    workflow.decide_review(conn, pp, new_proof["tasks"]["internal"]["id"], "approve", "新稿内审通过")
    p2 = workflow.decide_review(conn, cust, new_proof["tasks"]["customer"]["id"], "approve", "客户同稿批准新稿")
    workflow.claim_permit(conn, ws, p2["permit"]["id"], "WS-02")

    # ---- REV-B：路线二 cap_first，第 5 分钟才发停机停在 90，客户第 5 分钟拒费用 → 原稿恢复 ----
    b = _make_producing_order(conn, users, title="变更演示B·先核价上限（客户拒费用）", qty=100, cost=cost)
    simclock.advance(conn, 4.0)  # 受理时已印 40
    revisions.set_strategy(conn, svc, "cap_first")
    rev_b = revisions.create_revision(
        conn, cust, order_id=b["order"]["id"], work_order_id=b["work_order"]["id"],
        reason="希望更换主视觉，先评估最坏费用", file_bytes=_png("revB-new.png", "V2-ALT", (217, 119, 6)),
        filename="主视觉改稿.png", mime="image/png")
    # 估价/客户确认期间机器继续印 5 分钟 → 90 份
    simclock.advance(conn, 5.0)
    revisions.accept_cap(conn, cust, rev_b["id"])
    revisions.deliver_stop_receipt(conn, ws, rev_b["id"], lost=False)
    rev_b = revisions.get_revision(conn, rev_b["id"])
    # 客户看到实际停在 90、费用高于预期而拒绝 → 变更驳回、原稿恢复（生产代 +1，旧回执失效）
    revisions.reject_revision(conn, svc, rev_b["id"], "客户不接受按 90 份停止点核算的费用")
    simclock.advance(conn, 1.0)
    run_b = press.get_run_by_wo(conn, b["work_order"]["id"])
    workflow.complete_work_order(conn, ws, b["work_order"]["id"]) if run_b["status"] == "running" else None

    # ---- REV-C：路线一 + 停机回执丢失/未知，查询原停止号后重投；客户撤回 → 原稿恢复 ----
    c = _make_producing_order(conn, users, title="变更演示C·停机回执丢失与撤回", qty=100, cost=cost)
    simclock.advance(conn, 3.0)  # 已印 30
    revisions.set_strategy(conn, svc, "stop_first")
    rev_c = revisions.create_revision(
        conn, cust, order_id=c["order"]["id"], work_order_id=c["work_order"]["id"],
        reason="临时改地址，先停机", file_bytes=_png("revC-new.png", "V2-ADDR", (124, 58, 237)),
        filename="地址改稿.png", mime="image/png")
    # 第一次回执丢失：指令仍 issued，机器未停
    revisions.deliver_stop_receipt(conn, ws, rev_c["id"], lost=True)
    stop_no = revisions.serialize_revision(conn, revisions.get_revision(conn, rev_c["id"]))["stop_command"]["stop_no"]
    # 客户改主意撤回：未送达指令作废、已无暂停，故直接终结
    revisions.withdraw_revision(conn, cust, rev_c["id"])

    # 还原默认策略
    revisions.set_strategy(conn, svc, "stop_first")
    # 记录停止号供 README/排查演示引用
    conn.execute(
        "INSERT OR REPLACE INTO app_settings (key, value, updated_at) VALUES ('demo_lost_stop_no', ?, datetime('now'))",
        (stop_no,))

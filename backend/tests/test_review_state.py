"""校样版本、双审合并、同版当前、换稿失效、完整性校验与幂等上传测试。"""
from __future__ import annotations

import os

import pytest

from app.db import connect
from app.storage import resolve_path
from tests.helpers import (
    accept_quote, auth, create_order, decide, full_approve_to_permit, png_bytes,
    quote_order, send_customer, upload_proof, view_proof,
)


def _frozen_order(client, tokens, qty=300):
    order = create_order(client, tokens["customer"], quantity=qty)
    q = quote_order(client, tokens["service"], order["id"])
    accept_quote(client, tokens["customer"], q["id"])
    return order


def test_serial_path_internal_first_then_customer_merges_at_final_approval(client, tokens):
    """串行：内审先过（此时客户任务尚未送审），送客户后客户批准才放行。"""
    order = _frozen_order(client, tokens)
    png = png_bytes(order_no=order["order_no"], label="V1")
    proof = upload_proof(client, tokens["prepress"], order["id"], png, filename="serial.png")
    pid = proof["id"]

    # 上传即有内审待办任务；客户任务存在但 requested_at 为空
    assert proof["tasks"]["internal"]["status"] == "pending"
    assert proof["tasks"]["customer"]["requested_at"] is None

    # 内审通过：客户还没送审，不能生成许可
    r = decide(client, tokens["prepress"], proof["tasks"]["internal"]["id"], "approve", "内审通过")
    assert r.status_code == 200, r.text
    assert r.json()["permit"] is None and r.json()["permit_issued"] is False

    # 未送客户就试图办理客户审批 → 拒绝
    ctask_id = r.json()["tasks"]["customer"]["id"]
    r = decide(client, tokens["customer"], ctask_id, "approve")
    assert r.status_code == 409 and r.json()["error"]["code"] == "NOT_SENT_TO_CUSTOMER"

    send_customer(client, tokens["prepress"], pid)
    # 客户“查看”只记 viewed_at，不改变状态、不放行
    viewed = view_proof(client, tokens["customer"], pid)
    assert viewed["tasks"]["customer"]["viewed_at"] is not None
    assert viewed["tasks"]["customer"]["status"] == "pending"
    assert viewed["permit"] is None

    r = decide(client, tokens["customer"], ctask_id, "approve", "批准开机")
    assert r.status_code == 200, r.text
    final = r.json()
    assert final["permit"] is not None
    assert final["permit"]["status"] == "issued"
    assert final["permit"]["proof_version_id"] == pid
    detail = client.get(f"/api/orders/{order['id']}", headers=auth(tokens["customer"])).json()
    assert detail["status"] == "permitted"


def test_parallel_path_both_tracks_same_version_merges(client, tokens):
    """并行：同版同时送审，两方批准后合并；客户先批也一样。"""
    order = _frozen_order(client, tokens)
    proof = upload_proof(client, tokens["prepress"], order["id"],
                         png_bytes(label="V1", accent=(5, 150, 105)), filename="parallel.png")
    send_customer(client, tokens["prepress"], proof["id"])

    # 客户先批准（内审仍 pending）→ 不放行
    r = decide(client, tokens["customer"], proof["tasks"]["customer"]["id"], "approve", "客户先批")
    assert r.status_code == 200 and r.json()["permit"] is None
    # 内审后批准 → 合并
    r = decide(client, tokens["prepress"], proof["tasks"]["internal"]["id"], "approve", "内审后批")
    assert r.status_code == 200, r.text
    assert r.json()["permit"] is not None


def test_reject_requires_note_and_records_rework(client, tokens):
    order = _frozen_order(client, tokens)
    proof = upload_proof(client, tokens["prepress"], order["id"], png_bytes(label="V1"))
    # 空退改意见被业务规则拒绝（400 NOTE_REQUIRED）
    r = decide(client, tokens["prepress"], proof["tasks"]["internal"]["id"], "reject", "")
    assert r.status_code == 400 and r.json()["error"]["code"] == "NOTE_REQUIRED"
    # 纯空白同样拒绝
    r = client.post(f"/api/reviews/{proof['tasks']['internal']['id']}/decide",
                    json={"decision": "reject", "note": "  "}, headers=auth(tokens["prepress"]))
    assert r.status_code == 400 and r.json()["error"]["code"] == "NOTE_REQUIRED"
    r = decide(client, tokens["prepress"], proof["tasks"]["internal"]["id"], "reject", "发现错字：电话少一位")
    assert r.status_code == 200
    assert r.json()["tasks"]["internal"]["status"] == "rejected"
    assert r.json()["permit"] is None
    # 退改后印前待办出现 rework_due（真实请求派生）
    todos = client.get("/api/auth/todos", headers=auth(tokens["prepress"])).json()["todos"]
    assert any(t["kind"] == "rework_due" and t["ref_id"] == proof["id"] for t in todos)


def test_new_version_same_filename_creates_new_identity_and_invalidates_old_approval(client, tokens):
    """并行中客户已批准 v1（许可已发），随后同名新稿 v2：旧批准失效、旧许可撤销。"""
    order = _frozen_order(client, tokens)
    png_v1 = png_bytes(name="same-name.png", label="V1", accent=(37, 99, 235))
    p1 = upload_proof(client, tokens["prepress"], order["id"], png_v1, filename="同名校样.png")
    send_customer(client, tokens["prepress"], p1["id"])
    decide(client, tokens["prepress"], p1["tasks"]["internal"]["id"], "approve", "内审v1")
    r = decide(client, tokens["customer"], p1["tasks"]["customer"]["id"], "approve", "客户批v1")
    assert r.status_code == 200 and r.json()["permit"] is not None
    old_permit_id = r.json()["permit"]["id"]

    # 文件名完全相同、字节不同 → 新校样身份
    png_v2 = png_bytes(name="same-name.png", label="V2", accent=(220, 38, 38), revision="FIXED")
    p2 = upload_proof(client, tokens["prepress"], order["id"], png_v2, filename="同名校样.png",
                      note="同名但内容已改")
    assert p2["id"] != p1["id"] and p2["version_no"] == 2
    assert p2["proof_uuid"] != p1["proof_uuid"]
    assert p2["content_sha256"] != p1["content_sha256"]
    assert p2["is_current"] is True

    # 旧版本成为历史，旧批准失去当前效力
    old = client.get(f"/api/proofs/{p1['id']}", headers=auth(tokens["customer"])).json()
    assert old["is_current"] is False
    assert old["tasks"]["customer"]["status"] == "approved"
    assert old["tasks"]["customer"]["valid"] is False
    assert old["tasks"]["internal"]["valid"] is False
    # 旧许可已被撤销（proof 详情内可查；可领列表只含 issued）
    old_permit_id = old["permit"]["id"]
    assert old["permit"]["status"] == "revoked"
    r = client.post(f"/api/workshop/permits/{old_permit_id}/claim", json={"station": "WS-1"},
                    headers=auth(tokens["workshop"]))
    assert r.status_code == 409 and r.json()["error"]["code"] in ("ORDER_CANCELLED", "PERMIT_NOT_CLAIMABLE", "SPEC_MISMATCH")

    # 旧任务不能重复办理
    r = decide(client, tokens["customer"], p1["tasks"]["customer"]["id"], "approve")
    assert r.status_code == 409 and r.json()["error"]["code"] == "REVIEW_NOT_PENDING"

    # v2 走全新双审后生成新许可
    decide(client, tokens["prepress"], p2["tasks"]["internal"]["id"], "approve", "内审v2")
    send_customer(client, tokens["prepress"], p2["id"])
    r = decide(client, tokens["customer"], p2["tasks"]["customer"]["id"], "approve", "客户批v2")
    assert r.status_code == 200 and r.json()["permit"] is not None
    assert r.json()["permit"]["proof_version_id"] == p2["id"]


def test_pending_customer_request_is_withdrawn_by_new_version(client, tokens):
    """客户尚未审批（仅查看）时换稿：未完成请求撤回，迟到的批准被拒。"""
    order = _frozen_order(client, tokens)
    p1 = upload_proof(client, tokens["prepress"], order["id"], png_bytes(label="V1"))
    send_customer(client, tokens["prepress"], p1["id"])
    view_proof(client, tokens["customer"], p1["id"])
    # 内审发现错字退改
    decide(client, tokens["prepress"], p1["tasks"]["internal"]["id"], "reject", "错字")
    p2 = upload_proof(client, tokens["prepress"], order["id"],
                      png_bytes(label="V2", accent=(0, 0, 0), revision="FIX"))
    old = client.get(f"/api/proofs/{p1['id']}", headers=auth(tokens["prepress"])).json()
    assert old["tasks"]["customer"]["status"] == "withdrawn"
    r = decide(client, tokens["customer"], p1["tasks"]["customer"]["id"], "approve", "迟到的批准")
    assert r.status_code == 409 and r.json()["error"]["code"] == "REVIEW_NOT_PENDING"
    # 新稿仍可正常办理
    assert p2["tasks"]["internal"]["status"] == "pending"


def test_tampered_proof_bytes_block_approval(client, tokens):
    order = _frozen_order(client, tokens)
    proof = upload_proof(client, tokens["prepress"], order["id"], png_bytes(label="V1"))
    f = proof["main_file"]
    conn = connect()
    try:
        row = conn.execute("SELECT storage_key, sha256 FROM files WHERE id=?", (f["id"],)).fetchone()
        path = resolve_path(row["storage_key"])
        path.write_bytes(b"this is not the original png bytes")  # 篡改字节
    finally:
        conn.close()
    r = decide(client, tokens["prepress"], proof["tasks"]["internal"]["id"], "approve", "试图审批")
    assert r.status_code == 409 and r.json()["error"]["code"] == "FILE_INTEGRITY_FAILED"
    assert r.json()["error"]["integrity"]["ok"] is False


def test_missing_attachment_blocks_approval(client, tokens, tmp_path):
    import uuid
    order = _frozen_order(client, tokens)
    unique = uuid.uuid4().hex
    att = (f"附件清单-{unique}.txt", b"unique manifest bytes " + unique.encode(), "text/plain")
    proof = upload_proof(client, tokens["prepress"], order["id"],
                         png_bytes(label="V1"), attachments=[att])
    att_file = proof["attachments"][0]
    conn = connect()
    try:
        row = conn.execute("SELECT storage_key FROM files WHERE id=?", (att_file["id"],)).fetchone()
        path = resolve_path(row["storage_key"])
        path.unlink()  # 附件缺失
    finally:
        conn.close()
    r = decide(client, tokens["prepress"], proof["tasks"]["internal"]["id"], "approve")
    assert r.status_code == 409 and r.json()["error"]["code"] == "FILE_INTEGRITY_FAILED"


def test_idempotent_upload_key_returns_same_identity(client, tokens):
    order = _frozen_order(client, tokens)
    png = png_bytes(label="V1")
    p1 = upload_proof(client, tokens["prepress"], order["id"], png, idem_key="key-upload-001")
    p2 = upload_proof(client, tokens["prepress"], order["id"], png, idem_key="key-upload-001")
    assert p1["id"] == p2["id"] and p1["proof_uuid"] == p2["proof_uuid"]
    # 不同幂等键（或无键）即使字节相同也生成新校样身份
    p3 = upload_proof(client, tokens["prepress"], order["id"], png)
    assert p3["id"] != p1["id"] and p3["version_no"] == 2


def test_upload_requires_frozen_spec_and_prepress_role(client, tokens):
    order = create_order(client, tokens["customer"])  # 未报价未接受
    r = client.post("/api/proofs/upload",
                    data={"order_id": str(order["id"]), "note": ""},
                    files={"proof": ("p.png", png_bytes(), "image/png")},
                    headers=auth(tokens["prepress"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "SPEC_NOT_FROZEN"
    # 车间角色不能上传
    order2 = _frozen_order(client, tokens)
    r = client.post("/api/proofs/upload",
                     data={"order_id": str(order2["id"]), "note": ""},
                     files={"proof": ("p.png", png_bytes(), "image/png")},
                     headers=auth(tokens["workshop"]))
    assert r.status_code == 403


def test_customer_cannot_decide_internal_and_prepress_cannot_decide_customer(client, tokens):
    order = _frozen_order(client, tokens)
    proof = upload_proof(client, tokens["prepress"], order["id"], png_bytes())
    send_customer(client, tokens["prepress"], proof["id"])
    r = decide(client, tokens["customer"], proof["tasks"]["internal"]["id"], "approve")
    assert r.status_code == 403
    r = decide(client, tokens["prepress"], proof["tasks"]["customer"]["id"], "approve")
    assert r.status_code == 403

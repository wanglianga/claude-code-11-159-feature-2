"""测试通用辅助：构造 PNG 字节、走通建单/报价/接受/送审/双审。"""
from __future__ import annotations

import os
import tempfile
import uuid
from datetime import date, timedelta
from typing import Any

from app.pngutil import make_proof_png


def future_date(days: int = 14) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def png_bytes(name: str = "proof.png", *, accent=(37, 99, 235), label: str = "V1",
              order_no: str = "ORD-TEST", title: str = "TEST PROOF", revision: str = "",
              tmp_dir: str | None = None, nonce: str | None = None) -> bytes:
    """生成 PNG。默认每次带随机 REF 行，保证字节唯一，避免内容寻址存储被测试互相污染。"""
    directory = tmp_dir or tempfile.mkdtemp(prefix="png-")
    path = os.path.join(directory, name)
    nonce = nonce or uuid.uuid4().hex[:10]
    return make_proof_png(
        path, order_no=order_no, title=title,
        spec_lines=["A4 210X297MM", "DOUBLE SIDE", "QTY 100", "COATED 157G", f"REF {nonce.upper()}"],
        version_label=label, accent=accent, revision_note=revision,
    )


def order_payload(**over: Any) -> dict[str, Any]:
    base = {
        "title": "测试订单-年会海报",
        "paper": "铜版纸 157g",
        "size_label": "A3",
        "size_mm": "297x420mm",
        "sides": "double",
        "quantity": 500,
        "delivery_date": future_date(14),
        "notes": "自动化测试订单",
    }
    base.update(over)
    return base


def create_order(client, customer_tok: str, **over) -> dict:
    r = client.post("/api/orders", json=order_payload(**over), headers=auth(customer_tok))
    assert r.status_code == 200, r.text
    return r.json()


def quote_order(client, service_tok: str, order_id: int, lines=None, *, days: int = 7, note: str = "测试报价") -> dict:
    lines = lines or [{"name": "印刷费（分）", "amount_fen": 68000}, {"name": "后工费", "amount_fen": 20000}]
    r = client.post(f"/api/orders/{order_id}/quotes",
                    json={"lines": lines, "note": note, "valid_days": days}, headers=auth(service_tok))
    assert r.status_code == 200, r.text
    return r.json()


def accept_quote(client, customer_tok: str, quote_id: int) -> dict:
    r = client.post(f"/api/quotes/{quote_id}/accept", headers=auth(customer_tok))
    assert r.status_code == 200, r.text
    return r.json()


def upload_proof(client, prepress_tok: str, order_id: int, png: bytes, *,
                 filename: str = "校样.png", note: str = "测试校样",
                 attachments: list[tuple[str, bytes, str]] | None = None,
                 idem_key: str | None = None) -> dict:
    files: list[tuple] = [("proof", (filename, png, "image/png"))]
    for name, data, mime in (attachments or []):
        files.append(("attachments", (name, data, mime)))
    data = {"order_id": str(order_id), "note": note}
    headers = auth(prepress_tok)
    if idem_key:
        headers["Idempotency-Key"] = idem_key
    r = client.post("/api/proofs/upload", data=data, files=files, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def send_customer(client, prepress_tok: str, proof_id: int) -> dict:
    r = client.post(f"/api/proofs/{proof_id}/send-customer", headers=auth(prepress_tok))
    assert r.status_code == 200, r.text
    return r.json()


def view_proof(client, customer_tok: str, proof_id: int) -> dict:
    r = client.post(f"/api/proofs/{proof_id}/view", headers=auth(customer_tok))
    assert r.status_code == 200, r.text
    return r.json()


def decide(client, token: str, task_id: int, decision: str, note: str = "") -> dict:
    r = client.post(f"/api/reviews/{task_id}/decide",
                   json={"decision": decision, "note": note}, headers=auth(token))
    return r


def full_approve_to_permit(client, tokens: dict, order: dict, *, png: bytes | None = None,
                           parallel: bool = True, customer_views: bool = True,
                           customer_note: str = "客户批准", internal_note: str = "内审通过") -> dict:
    """建单→报价→接受→上传→（送客户）→内审→客户批准，返回含 proof/permit 的上下文。"""
    ctok = tokens["customer"]
    stok = tokens["service"]
    ptok = tokens["prepress"]
    q = quote_order(client, stok, order["id"])
    accept_quote(client, ctok, q["id"])
    png = png or png_bytes(order_no=order["order_no"], label="V1")
    proof = upload_proof(client, ptok, order["id"], png, filename=f"{order['order_no']}-proof-v1.png")
    if parallel:
        send_customer(client, ptok, proof["id"])
    if customer_views and parallel:
        view_proof(client, ctok, proof["id"])
    r = decide(client, ptok, proof["tasks"]["internal"]["id"], "approve", internal_note)
    assert r.status_code == 200, r.text
    proof = r.json()
    if parallel:
        r = decide(client, ctok, proof["tasks"]["customer"]["id"], "approve", customer_note)
        assert r.status_code == 200, r.text
        proof = r.json()
    return {"order": order, "quote": q, "proof": proof, "permit": proof.get("permit")}


def setup_claimable(client, tokens: dict, **order_over) -> dict:
    order = create_order(client, tokens["customer"], **order_over)
    ctx = full_approve_to_permit(client, tokens, order)
    assert ctx["permit"] is not None, "双审通过后应生成许可"
    return ctx

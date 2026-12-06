"""校样上传、送客户、查看记录与双审决策。"""
from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, File, Form, Header, UploadFile

from .. import workflow
from ..deps import current_user, get_db
from ..db import query_one
from ..errors import ApiError, bad_request
from ..schemas import ReviewDecisionIn

router = APIRouter(prefix="/api", tags=["proofs"])

IMAGE_MIMES = {"image/png", "image/jpeg", "image/webp"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


async def _read_limited(upload: UploadFile, limit: int, label: str) -> bytes:
    data = await upload.read()
    if len(data) > limit:
        raise bad_request("FILE_TOO_LARGE", f"{label} 超过大小限制（{limit // 1024 // 1024}MB）")
    if not data:
        raise bad_request("EMPTY_FILE", f"{label} 内容为空")
    return data


@router.post("/proofs/upload")
async def upload_proof(
    order_id: int = Form(...),
    note: str = Form(""),
    proof: UploadFile = File(...),
    attachments: list[UploadFile] = File(default=[]),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict = Depends(current_user),
    conn=Depends(get_db),
):
    from .. import config

    proof_bytes = await _read_limited(proof, config.MAX_UPLOAD_BYTES, "校样文件")
    proof_name = proof.filename or "proof.png"
    proof_mime = proof.content_type or "application/octet-stream"
    ext = "." + proof_name.rsplit(".", 1)[-1].lower() if "." in proof_name else ""
    if proof_mime not in IMAGE_MIMES and ext not in IMAGE_EXTS:
        raise bad_request("PROOF_NOT_IMAGE", "校样主文件必须是浏览器可预览的 PNG/JPEG/WebP 图片（不实现专业 PDF 渲染）")

    att_payload: list[dict] = []
    fp_parts = [str(order_id), hashlib.sha256(proof_bytes).hexdigest(), proof_name]
    for att in attachments:
        data = await _read_limited(att, config.MAX_ATTACHMENT_BYTES, f"附件 {att.filename}")
        name = att.filename or "attachment"
        mime = att.content_type or "application/octet-stream"
        att_payload.append({"filename": name, "mime": mime, "bytes": data})
        fp_parts.append(f"{name}:{hashlib.sha256(data).hexdigest()}")
    fingerprint = hashlib.sha256("|".join(fp_parts).encode("utf-8")).hexdigest()

    return workflow.upload_proof(
        conn, user,
        order_id=order_id, proof_bytes=proof_bytes, proof_name=proof_name, proof_mime=proof_mime,
        attachments=att_payload, note=note,
        idem_key=idempotency_key or None, idem_fingerprint=fingerprint,
    )


@router.get("/proofs/{proof_id}")
def get_proof(proof_id: int, user: dict = Depends(current_user), conn=Depends(get_db)):
    proof = query_one(conn, "SELECT * FROM proof_versions WHERE id=?", (proof_id,))
    if not proof:
        raise ApiError(404, "NOT_FOUND", "校样版本不存在")
    order = workflow.get_order(conn, proof["order_id"])
    workflow.require_order_access(user, order)
    from ..serializers import serialize_proof
    return serialize_proof(conn, proof)


@router.post("/proofs/{proof_id}/send-customer")
def send_customer(proof_id: int, user: dict = Depends(current_user), conn=Depends(get_db)):
    return workflow.send_to_customer(conn, user, proof_id)


@router.post("/proofs/{proof_id}/view")
def view_proof(proof_id: int, user: dict = Depends(current_user), conn=Depends(get_db)):
    return workflow.mark_proof_viewed(conn, user, proof_id)


@router.post("/reviews/{task_id}/decide")
def decide(task_id: int, body: ReviewDecisionIn, user: dict = Depends(current_user), conn=Depends(get_db)):
    return workflow.decide_review(conn, user, task_id, body.decision, body.note)

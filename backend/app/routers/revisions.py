"""开工后变更单路由：客户提交、停机回执、结算、双方确认、拒绝/撤回、恢复原稿、策略设置。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile

from .. import revisions, stock
from ..deps import current_user, get_db, require_roles
from ..errors import ApiError, bad_request
from ..schemas import DispositionDecideIn, DispositionIn, RevisionRejectIn, StrategyIn

router = APIRouter(prefix="/api", tags=["revisions"])

IMAGE_MIMES = {"image/png", "image/jpeg", "image/webp"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def _require_revision_access(user: dict, rev: dict) -> None:
    if user["role"] == "customer" and rev["customer_id"] != user["id"]:
        raise ApiError(403, "FORBIDDEN", "只能访问自己订单的变更单")


# ---- 系统停机策略（开发者/客服级，非客户按钮） ----

@router.get("/revisions/strategy")
def get_strategy(user: dict = Depends(current_user), conn=Depends(get_db)):
    return {"strategy": revisions.get_strategy(conn), "options": list(revisions.STRATEGIES),
            "note": "系统级设定：客户界面不提供先停/后停选择按钮"}


@router.post("/revisions/strategy")
def set_strategy(body: StrategyIn, user: dict = Depends(require_roles("service")), conn=Depends(get_db)):
    strategy = revisions.set_strategy(conn, user, body.strategy)
    return {"strategy": strategy}


# ---- 客户提交开工后变更 ----

@router.post("/revisions")
async def create_revision(
    order_id: int = Form(...),
    work_order_id: int = Form(...),
    reason: str = Form(..., ),
    new_file: UploadFile = File(...),
    user: dict = Depends(current_user),
    conn=Depends(get_db),
):
    if len(reason.strip()) < 5:
        raise bad_request("REASON_REQUIRED", "变更原因至少 5 个字")
    data = await new_file.read()
    if not data:
        raise bad_request("EMPTY_FILE", "新文件内容为空")
    name = new_file.filename or "revision.png"
    mime = new_file.content_type or "application/octet-stream"
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if mime not in IMAGE_MIMES and ext not in IMAGE_EXTS:
        raise bad_request("REVISION_NOT_IMAGE", "新文件必须是浏览器可预览的 PNG/JPEG/WebP 图片")
    return revisions.create_revision(
        conn, user, order_id=order_id, work_order_id=work_order_id, reason=reason,
        file_bytes=data, filename=name, mime=mime)


@router.get("/revisions")
def list_revisions(user: dict = Depends(current_user), conn=Depends(get_db)):
    rows = revisions.list_all(conn)
    out = []
    for r in rows:
        if user["role"] == "customer" and r["customer_id"] != user["id"]:
            continue
        out.append(revisions.serialize_revision(conn, r))
    return {"revisions": out}


@router.get("/revisions/{rev_id}")
def get_revision(rev_id: int, user: dict = Depends(current_user), conn=Depends(get_db)):
    rev = revisions.get_revision(conn, rev_id)
    _require_revision_access(user, rev)
    return revisions.serialize_revision(conn, rev)


# ---- 路线二：客户接受最坏费用上限 ----

@router.post("/revisions/{rev_id}/accept-cap")
def accept_cap(rev_id: int, user: dict = Depends(current_user), conn=Depends(get_db)):
    return revisions.accept_cap(conn, user, rev_id)


# ---- 停机回执（车间/客服模拟送达，可丢失）与停机结果查询 ----

@router.post("/revisions/{rev_id}/stop-receipt")
def stop_receipt(rev_id: int, lost: bool = False,
                 user: dict = Depends(require_roles("workshop", "service")), conn=Depends(get_db)):
    return revisions.deliver_stop_receipt(conn, user, rev_id, lost=lost)


@router.get("/revisions/{rev_id}/stop-result")
def stop_result(rev_id: int, user: dict = Depends(current_user), conn=Depends(get_db)):
    rev = revisions.get_revision(conn, rev_id)
    _require_revision_access(user, rev)
    return revisions.query_stop_result(conn, rev_id)


# ---- 客服按实际停止点结算 ----

@router.post("/revisions/{rev_id}/settle")
def settle(rev_id: int, user: dict = Depends(require_roles("service")), conn=Depends(get_db)):
    return revisions.settle_revision(conn, user, rev_id)


# ---- 客服 / 客户双方确认费用与旧品处置 ----

@router.post("/revisions/{rev_id}/confirm/{party}")
def confirm(rev_id: int, party: str, user: dict = Depends(current_user), conn=Depends(get_db)):
    if party not in ("service", "customer"):
        raise bad_request("BAD_PARTY", "party 必须是 service 或 customer")
    return revisions.confirm_revision(conn, user, rev_id, party)


# ---- 拒绝 / 撤回 / 恢复原稿 ----

@router.post("/revisions/{rev_id}/reject")
def reject_revision(rev_id: int, body: RevisionRejectIn,
                    user: dict = Depends(require_roles("service")), conn=Depends(get_db)):
    return revisions.reject_revision(conn, user, rev_id, body.note)


@router.post("/revisions/{rev_id}/withdraw")
def withdraw_revision(rev_id: int, user: dict = Depends(current_user), conn=Depends(get_db)):
    return revisions.withdraw_revision(conn, user, rev_id)


@router.post("/revisions/{rev_id}/decline")
def decline_revision(rev_id: int, body: RevisionRejectIn, user: dict = Depends(current_user), conn=Depends(get_db)):
    return revisions.decline_revision(conn, user, rev_id, body.note)


@router.post("/revisions/{rev_id}/restore-original")
def restore_original(rev_id: int, user: dict = Depends(require_roles("service", "workshop")),
                     conn=Depends(get_db)):
    return revisions.restore_original(conn, user, rev_id)


# ---- 旧品处置与数量台账 ----

@router.post("/dispositions")
def propose_disposition(body: DispositionIn,
                        user: dict = Depends(require_roles("workshop", "service")), conn=Depends(get_db)):
    row = stock.propose_disposition(
        conn, user, order_id=body.order_id, work_order_id=body.work_order_id,
        proof_version_id=body.proof_version_id, revision_order_id=body.revision_order_id,
        kind=body.kind, quantity=body.quantity, note=body.note)
    return stock.serialize_disposition(row)


@router.post("/dispositions/{disp_id}/decide")
def decide_disposition(disp_id: int, body: DispositionDecideIn,
                       user: dict = Depends(current_user), conn=Depends(get_db)):
    row = stock.decide_disposition(conn, user, disp_id, body.decision, body.note)
    return stock.serialize_disposition(row)


@router.get("/orders/{order_id}/dispositions")
def list_dispositions(order_id: int, user: dict = Depends(current_user), conn=Depends(get_db)):
    order = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if not order:
        raise ApiError(404, "NOT_FOUND", "订单不存在")
    if user["role"] == "customer" and order["customer_id"] != user["id"]:
        raise ApiError(403, "FORBIDDEN", "只能访问自己的订单")
    rows = stock.list_dispositions(conn, order_id)
    return {"dispositions": [stock.serialize_disposition(dict(r)) for r in rows]}


@router.get("/dispositions/queue")
def disposition_queue(user: dict = Depends(require_roles("service", "workshop")), conn=Depends(get_db)):
    rows = conn.execute(
        """SELECT d.* FROM stock_dispositions d WHERE d.status='proposed' ORDER BY d.id""").fetchall()
    return {"dispositions": [stock.serialize_disposition(dict(r)) for r in rows]}


@router.get("/orders/{order_id}/ledger")
def order_ledger(order_id: int, user: dict = Depends(current_user), conn=Depends(get_db)):
    order = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if not order:
        raise ApiError(404, "NOT_FOUND", "订单不存在")
    if user["role"] == "customer" and order["customer_id"] != user["id"]:
        raise ApiError(403, "FORBIDDEN", "只能访问自己的订单")
    return stock.order_ledger(conn, order_id)

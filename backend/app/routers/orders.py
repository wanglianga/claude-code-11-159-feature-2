"""订单、报价、变更申请、取消申请与时间线。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from .. import workflow
from ..audit import list_timeline
from ..deps import current_user, get_db, require_roles
from ..schemas import (
    CancelHandleIn, CancelRequestIn, ChangeRequestIn, ChangeRejectIn,
    OrderCreateIn, QuoteCreateIn,
)

router = APIRouter(prefix="/api", tags=["orders"])


@router.get("/service/queues")
def service_queues(user: dict = Depends(require_roles("service")), conn=Depends(get_db)):
    return workflow.service_queues(conn)


@router.post("/orders")
def create_order(body: OrderCreateIn, user: dict = Depends(current_user), conn=Depends(get_db)):
    return workflow.create_order(conn, user, body.model_dump())


@router.get("/orders")
def list_orders(status: str | None = None, user: dict = Depends(current_user), conn=Depends(get_db)):
    return {"orders": workflow.list_orders(conn, user, status)}


@router.get("/orders/{order_id}")
def get_order(order_id: int, user: dict = Depends(current_user), conn=Depends(get_db)):
    return workflow.order_detail(conn, user, order_id)


@router.get("/orders/{order_id}/timeline")
def get_timeline(order_id: int, user: dict = Depends(current_user), conn=Depends(get_db)):
    order = workflow.get_order(conn, order_id)
    workflow.require_order_access(user, order)
    return {"events": list_timeline(conn, order_id)}


# ---- 报价（客服） ----

@router.post("/orders/{order_id}/quotes")
def create_quote(order_id: int, body: QuoteCreateIn,
                 user: dict = Depends(require_roles("service")), conn=Depends(get_db)):
    lines = [line.model_dump() for line in body.lines]
    cost_rules = {
        "unit_cost_fen": body.unit_cost_fen,
        "plate_change_fee_fen": body.plate_change_fee_fen,
        "new_unit_cost_fen": body.new_unit_cost_fen,
    }
    cost_rules = {k: v for k, v in cost_rules.items() if v is not None}
    return workflow.create_initial_quote(conn, user, order_id, lines, body.note, body.valid_days,
                                         cost_rules or None)


@router.post("/quotes/{quote_id}/accept")
def accept_quote(quote_id: int, user: dict = Depends(current_user), conn=Depends(get_db)):
    return workflow.accept_quote(conn, user, quote_id)


# ---- 变更申请 ----

@router.post("/orders/{order_id}/change-requests")
def create_change(order_id: int, body: ChangeRequestIn,
                  user: dict = Depends(current_user), conn=Depends(get_db)):
    return workflow.create_change_request(conn, user, order_id, body.reason, body.spec.model_dump())


@router.post("/change-requests/{cr_id}/quote")
def quote_change(cr_id: int, body: QuoteCreateIn,
                 user: dict = Depends(require_roles("service")), conn=Depends(get_db)):
    lines = [line.model_dump() for line in body.lines]
    return workflow.quote_change_request(conn, user, cr_id, lines, body.note, body.valid_days)


@router.post("/change-requests/{cr_id}/reject")
def reject_change(cr_id: int, body: ChangeRejectIn,
                  user: dict = Depends(require_roles("service")), conn=Depends(get_db)):
    return workflow.reject_change_request(conn, user, cr_id, body.note)


@router.post("/change-requests/{cr_id}/withdraw")
def withdraw_change(cr_id: int, user: dict = Depends(current_user), conn=Depends(get_db)):
    return workflow.withdraw_change_request(conn, user, cr_id)


# ---- 取消申请 ----

@router.post("/orders/{order_id}/cancel-requests")
def create_cancel(order_id: int, body: CancelRequestIn,
                  user: dict = Depends(current_user), conn=Depends(get_db)):
    return workflow.create_cancel_request(conn, user, order_id, body.reason)


@router.post("/cancel-requests/{cid}/handle")
def handle_cancel(cid: int, body: CancelHandleIn,
                  user: dict = Depends(require_roles("service")), conn=Depends(get_db)):
    return workflow.handle_cancel_request(conn, user, cid, body.decision, body.note)

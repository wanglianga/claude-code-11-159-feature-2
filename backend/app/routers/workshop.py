"""车间领单页接口：可领许可、争领（一次领取）、工单、完工、模拟印机与停机回执。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from .. import press, revisions, simclock, workflow
from ..deps import get_db, require_roles
from ..schemas import ClaimIn, SimAdvanceIn, SimAutoIn
from ..serializers import serialize_permit

router = APIRouter(prefix="/api/workshop", tags=["workshop"])

_workshop = require_roles("workshop")
_staff = require_roles("workshop", "service")


@router.get("/permits")
def claimable_permits(user: dict = Depends(_workshop), conn=Depends(get_db)):
    return {"permits": workflow.list_claimable_permits(conn)}


@router.post("/permits/{permit_id}/claim")
def claim_permit(permit_id: int, body: ClaimIn, user: dict = Depends(_workshop), conn=Depends(get_db)):
    result = workflow.claim_permit(conn, user, permit_id, body.station)
    return {"work_order": result["work_order"], "permit": serialize_permit(result["permit"])}


@router.get("/work-orders")
def work_orders(mine: bool = False, user: dict = Depends(_workshop), conn=Depends(get_db)):
    return {"work_orders": workflow.list_work_orders(conn, user, mine=mine)}


@router.post("/work-orders/{wo_id}/complete")
def complete(wo_id: int, user: dict = Depends(_workshop), conn=Depends(get_db)):
    return {"work_order": workflow.complete_work_order(conn, user, wo_id)}


# ---- 模拟业务时钟（车间/客服可推进；默认手动，保证停机点可复现） ----

@router.get("/sim")
def sim_state(user: dict = Depends(_staff), conn=Depends(get_db)):
    return simclock.state_dict(conn)


@router.post("/sim/advance")
def sim_advance(body: SimAdvanceIn, user: dict = Depends(_staff), conn=Depends(get_db)):
    minutes = simclock.advance(conn, body.minutes)
    return {"sim_minutes": round(minutes, 3)}


@router.post("/sim/auto")
def sim_auto(body: SimAutoIn, user: dict = Depends(_staff), conn=Depends(get_db)):
    st = simclock.set_auto(conn, body.multiplier)
    return {"sim_minutes": round(simclock.now_minutes(conn), 3), "auto_multiplier": st["auto_multiplier"]}


# ---- 印机生产运行（真实已印计数、等待分钟、生产代） ----

@router.get("/runs")
def runs(user: dict = Depends(_staff), conn=Depends(get_db)):
    return {"runs": [press.serialize_run(conn, r) for r in press.list_runs(conn)]}


@router.get("/runs/by-work-order/{wo_id}")
def run_by_wo(wo_id: int, user: dict = Depends(_staff), conn=Depends(get_db)):
    run = press.get_run_by_wo(conn, wo_id)
    if not run:
        return {"run": None}
    return {"run": press.serialize_run(conn, run)}


# ---- 按原停止号投递/重投停机回执（停机未知、回执丢失场景） ----

@router.post("/stops/{stop_no}/deliver")
def deliver_stop(stop_no: str, lost: bool = False, user: dict = Depends(_staff), conn=Depends(get_db)):
    return revisions.deliver_stop_by_no(conn, user, stop_no, lost=lost)


@router.get("/stops/{stop_no}")
def query_stop(stop_no: str, user: dict = Depends(_staff), conn=Depends(get_db)):
    return press.query_stop(conn, stop_no)

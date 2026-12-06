"""请求体 Pydantic 模型。"""
from __future__ import annotations

import re
from datetime import date

from pydantic import BaseModel, Field, field_validator

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _validate_future_date(v: str) -> str:
    if not DATE_RE.match(v or ""):
        raise ValueError("日期格式必须为 YYYY-MM-DD")
    try:
        d = date.fromisoformat(v)
    except ValueError as exc:
        raise ValueError("非法日期") from exc
    if d < date.today():
        raise ValueError("交付日期不能早于今天")
    return v


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class SpecInput(BaseModel):
    paper: str = Field(min_length=1, max_length=64)
    size_label: str = Field(min_length=1, max_length=64)
    size_mm: str = Field(min_length=1, max_length=64)
    sides: str = Field(pattern="^(single|double)$")
    quantity: int = Field(ge=1, le=1_000_000)
    delivery_date: str
    notes: str = Field(default="", max_length=1000)

    @field_validator("delivery_date")
    @classmethod
    def _date(cls, v: str) -> str:
        return _validate_future_date(v)


class OrderCreateIn(SpecInput):
    title: str = Field(min_length=1, max_length=120)


class QuoteLineIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    amount_fen: int = Field(ge=0, le=10_000_000_000)


class QuoteCreateIn(BaseModel):
    lines: list[QuoteLineIn] = Field(min_length=1, max_length=20)
    note: str = Field(default="", max_length=500)
    valid_days: int = Field(default=7, ge=1, le=60)
    # 开工后变更费用规则（订单预先列明，整数分）。不传则由报价合计与数量自动推算。
    unit_cost_fen: int | None = Field(default=None, ge=0, le=10_000_000_000)
    plate_change_fee_fen: int | None = Field(default=None, ge=0, le=10_000_000_000)
    new_unit_cost_fen: int | None = Field(default=None, ge=0, le=10_000_000_000)


class ChangeRequestIn(BaseModel):
    reason: str = Field(min_length=5, max_length=500)
    spec: SpecInput


class CancelRequestIn(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


class ReviewDecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    note: str = Field(default="", max_length=1000)


class ClaimIn(BaseModel):
    station: str = Field(default="", max_length=64)


class CancelHandleIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    note: str = Field(default="", max_length=500)


class ChangeRejectIn(BaseModel):
    note: str = Field(default="", max_length=500)


# ---- 开工后变更（revision） ----

class RevisionRejectIn(BaseModel):
    note: str = Field(default="", max_length=500)


class StrategyIn(BaseModel):
    strategy: str = Field(pattern="^(stop_first|cap_first)$")


class DispositionIn(BaseModel):
    order_id: int
    work_order_id: int
    proof_version_id: int
    revision_order_id: int | None = None
    kind: str = Field(pattern="^(scrap|partial_delivery|quarantine)$")
    quantity: int = Field(ge=1, le=1_000_000)
    note: str = Field(default="", max_length=500)


class DispositionDecideIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    note: str = Field(default="", max_length=500)


class SimAdvanceIn(BaseModel):
    minutes: float = Field(ge=0, le=100000)


class SimAutoIn(BaseModel):
    multiplier: float = Field(ge=0, le=1000)

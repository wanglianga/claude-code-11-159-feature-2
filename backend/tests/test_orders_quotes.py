"""订单提交、整数分报价、接受冻结、有效期、变更与取消受理的测试。"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import pytest

from app.db import connect, query_one
from tests.helpers import (
    accept_quote, auth, create_order, future_date, quote_order,
)


def test_login_and_role_separation(client, tokens):
    # 错误密码
    r = client.post("/api/auth/login", json={"username": "customer", "password": "wrong"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "BAD_CREDENTIALS"
    # 各角色登录成功
    me = client.get("/api/auth/me", headers=auth(tokens["prepress"]))
    assert me.status_code == 200 and me.json()["user"]["role"] == "prepress"


def test_customer_cannot_quote_and_service_cannot_create_order(client, tokens):
    order = create_order(client, tokens["customer"])
    r = client.post(f"/api/orders/{order['id']}/quotes",
                    json={"lines": [{"name": "x", "amount_fen": 100}], "valid_days": 7},
                    headers=auth(tokens["customer"]))
    assert r.status_code == 403 and r.json()["error"]["code"] == "ROLE_FORBIDDEN"

    r = client.post("/api/orders", json={
        "title": "x", "paper": "p", "size_label": "A4", "size_mm": "210x297",
        "sides": "single", "quantity": 10, "delivery_date": future_date(5),
    }, headers=auth(tokens["service"]))
    assert r.status_code == 403


def test_order_validation_rejects_past_date_and_bad_sides(client, tokens):
    r = client.post("/api/orders", json={
        "title": "x", "paper": "p", "size_label": "A4", "size_mm": "210x297",
        "sides": "both", "quantity": 10, "delivery_date": future_date(5),
    }, headers=auth(tokens["customer"]))
    assert r.status_code == 422
    r2 = client.post("/api/orders", json={
        "title": "x", "paper": "p", "size_label": "A4", "size_mm": "210x297",
        "sides": "single", "quantity": 0, "delivery_date": (date.today() - timedelta(days=1)).isoformat(),
    }, headers=auth(tokens["customer"]))
    assert r2.status_code == 422


def test_quote_uses_integer_fen_and_accept_freezes_spec(client, tokens):
    order = create_order(client, tokens["customer"], quantity=1200, paper="铜版纸 200g")
    q = quote_order(client, tokens["service"], order["id"],
                    lines=[{"name": "纸张", "amount_fen": 123456}, {"name": "印刷", "amount_fen": 1000}],
                    days=7)
    assert q["amount_fen"] == 124456  # 整数分合计
    assert q["status"] == "open" and q["expired"] is False
    assert q["valid_until"] > q["valid_from"]

    detail = accept_quote(client, tokens["customer"], q["id"])
    assert detail["status"] == "frozen"
    assert detail["spec_version"] == 1
    frozen = detail["frozen_spec"]
    assert frozen["quantity"] == 1200 and frozen["paper"] == "铜版纸 200g"
    assert frozen["amount_fen"] == 124456 and frozen["quote_id"] == q["id"]

    # 重复接受幂等
    again = accept_quote(client, tokens["customer"], q["id"])
    assert again["status"] == "frozen"


def test_expired_quote_cannot_be_accepted(client, tokens):
    order = create_order(client, tokens["customer"])
    q = quote_order(client, tokens["service"], order["id"], days=1)
    conn = connect()
    try:
        conn.execute("UPDATE quotes SET valid_until='2020-01-01T00:00:00.000Z' WHERE id=?", (q["id"],))
    finally:
        conn.close()
    r = client.post(f"/api/quotes/{q['id']}/accept", headers=auth(tokens["customer"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "QUOTE_EXPIRED"

    # 客服重新报价后可接受
    q2 = quote_order(client, tokens["service"], order["id"],
                      lines=[{"name": "新报价", "amount_fen": 5000}], note="重新报价")
    detail = accept_quote(client, tokens["customer"], q2["id"])
    assert detail["status"] == "frozen"


def test_new_quote_supersedes_old_and_old_cannot_accept(client, tokens):
    order = create_order(client, tokens["customer"])
    q1 = quote_order(client, tokens["service"], order["id"], lines=[{"name": "旧价", "amount_fen": 1000}])
    q2 = quote_order(client, tokens["service"], order["id"], lines=[{"name": "新价", "amount_fen": 2000}])
    r = client.post(f"/api/quotes/{q1['id']}/accept", headers=auth(tokens["customer"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "QUOTE_SUPERSEDED"
    detail = accept_quote(client, tokens["customer"], q2["id"])
    assert detail["frozen_spec"]["amount_fen"] == 2000


def test_initial_quote_closed_after_freeze_change_goes_through_change_request(client, tokens):
    order = create_order(client, tokens["customer"], quantity=100)
    q = quote_order(client, tokens["service"], order["id"])
    accept_quote(client, tokens["customer"], q["id"])
    # 冻结后客服不能再开初始报价
    r = client.post(f"/api/orders/{order['id']}/quotes",
                    json={"lines": [{"name": "x", "amount_fen": 100}], "valid_days": 7},
                    headers=auth(tokens["service"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "ORDER_NOT_QUOTABLE"

    # 未冻结订单不能走变更（这里订单已冻结，直接测变更全流程）
    cr = client.post(f"/api/orders/{order['id']}/change-requests",
                     json={"reason": "客户要求加印数量到 800 份",
                           "spec": {"paper": "铜版纸 157g", "size_label": "A3", "size_mm": "297x420mm",
                                    "sides": "double", "quantity": 800, "delivery_date": future_date(20),
                                    "notes": "加印"}},
                     headers=auth(tokens["customer"]))
    assert cr.status_code == 200, cr.text
    cr_id = cr.json()["id"]
    # 重复变更申请被拒
    r = client.post(f"/api/orders/{order['id']}/change-requests",
                    json={"reason": "再改一次数量",
                          "spec": {"paper": "铜版纸 157g", "size_label": "A3", "size_mm": "297x420mm",
                                   "sides": "double", "quantity": 900, "delivery_date": future_date(21)}},
                    headers=auth(tokens["customer"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "CHANGE_ALREADY_OPEN"

    cq = client.post(f"/api/change-requests/{cr_id}/quote",
                     json={"lines": [{"name": "加印差价", "amount_fen": 70000}], "valid_days": 7},
                     headers=auth(tokens["service"]))
    assert cq.status_code == 200, cq.text
    cq_id = cq.json()["quote"]["id"]

    detail = accept_quote(client, tokens["customer"], cq_id)
    assert detail["spec_version"] == 2
    assert detail["quantity"] == 800
    assert detail["frozen_spec"]["quantity"] == 800
    assert detail["status"] == "in_review"


def test_cancel_request_approval_cancels_order(client, tokens):
    order = create_order(client, tokens["customer"])
    cr = client.post(f"/api/orders/{order['id']}/cancel-requests",
                     json={"reason": "活动取消，不再需要印刷"}, headers=auth(tokens["customer"]))
    assert cr.status_code == 200
    cid = cr.json()["id"]
    # 客户不能自己受理
    r = client.post(f"/api/cancel-requests/{cid}/handle",
                    json={"decision": "approve", "note": "同意"}, headers=auth(tokens["customer"]))
    assert r.status_code == 403
    h = client.post(f"/api/cancel-requests/{cid}/handle",
                    json={"decision": "approve", "note": "已确认未投产"}, headers=auth(tokens["service"]))
    assert h.status_code == 200
    detail = client.get(f"/api/orders/{order['id']}", headers=auth(tokens["customer"])).json()
    assert detail["status"] == "cancelled" and detail["cancelled_at"]
    # 重复受理
    r = client.post(f"/api/cancel-requests/{cid}/handle",
                    json={"decision": "approve", "note": "again"}, headers=auth(tokens["service"]))
    assert r.status_code == 409


def test_customer_isolation(client, tokens):
    o1 = create_order(client, tokens["customer"])
    r = client.get(f"/api/orders/{o1['id']}", headers=auth(tokens["customer2"]))
    assert r.status_code == 403
    # 客户列表只见自己
    listing = client.get("/api/orders", headers=auth(tokens["customer2"])).json()["orders"]
    assert all(o["customer_id"] == 2 for o in listing)  # customer2 的 user id=2（种子顺序）

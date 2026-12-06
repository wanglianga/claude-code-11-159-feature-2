"""重启/重新连接后数据与办理连续性测试。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.db import connect, init_db
from app.main import app
from app.security import parse_token
from tests.helpers import auth, create_order, quote_order, accept_quote


def test_data_persists_across_new_connections_and_client(client, tokens):
    order = create_order(client, tokens["customer"], title="重启持久化测试单")
    oid = order["id"]

    # 模拟进程重启：重新执行建表（IF NOT EXISTS）并用全新连接读取
    init_db()
    conn = connect()
    try:
        row = conn.execute("SELECT order_no, status FROM orders WHERE id=?", (oid,)).fetchone()
        assert row is not None and row["status"] == "pending_quote"
    finally:
        conn.close()

    # 全新 TestClient（不依赖旧连接）仍可登录并继续办理报价
    client2 = TestClient(app)
    r = client2.post("/api/auth/login", json={"username": "customer", "password": "demo1234"})
    assert r.status_code == 200
    new_tok = r.json()["token"]

    me = client2.get("/api/auth/me", headers=auth(new_tok))
    assert me.status_code == 200 and me.json()["user"]["username"] == "customer"

    q = quote_order(client2, tokens["service"], oid)
    d = accept_quote(client2, new_tok, q["id"])
    assert d["status"] == "frozen"

    # 旧令牌在“重启”后仍可验证（HMAC 密钥持久化在数据目录）
    assert parse_token(tokens["customer"]) is not None
    r = client2.get("/api/auth/me", headers=auth(tokens["customer"]))
    assert r.status_code == 200


def test_seed_accounts_and_todos_available(client, tokens):
    for role in ("customer", "customer2", "service", "prepress", "workshop", "workshop2"):
        r = client.get("/api/auth/todos", headers=auth(tokens[role]))
        assert r.status_code == 200
        assert isinstance(r.json()["todos"], list)

    cust_todos = client.get("/api/auth/todos", headers=auth(tokens["customer"])).json()["todos"]
    kinds = {t["kind"] for t in cust_todos}
    assert "quote_accept" in kinds
    assert "customer_review" in kinds

    svc_todos = client.get("/api/auth/todos", headers=auth(tokens["service"])).json()["todos"]
    assert {"quote_due", "change_quote_due", "cancel_handle_due"} <= {t["kind"] for t in svc_todos}

    pp_todos = client.get("/api/auth/todos", headers=auth(tokens["prepress"])).json()["todos"]
    pp_kinds = {t["kind"] for t in pp_todos}
    assert "internal_review" in pp_kinds and "send_customer" in pp_kinds
    # 种子 ORD-000006 的退改已由 v2 承接，rework_due 应由实时退改流程覆盖（见 test_review_state）

    ws_todos = client.get("/api/auth/todos", headers=auth(tokens["workshop"])).json()["todos"]
    assert "claim_due" in {t["kind"] for t in ws_todos}

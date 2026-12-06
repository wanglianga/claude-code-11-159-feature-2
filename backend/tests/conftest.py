"""pytest 全局夹具：每个测试会话使用独立临时数据目录，启动时建库并播种演示账号。

注意：必须在导入 app.config 之前设置 PRINT_DATA_DIR。
"""
from __future__ import annotations

import os
import tempfile

_TEST_DATA = tempfile.mkdtemp(prefix="printshop-pytest-")
os.environ["PRINT_DATA_DIR"] = _TEST_DATA
os.environ["PRINT_TOKEN_TTL_HOURS"] = "72"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import connect, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_demo_data  # noqa: E402

init_db()
seed_demo_data()

DEMO_PASSWORD = "demo1234"
ACCOUNTS = {
    "customer": ("customer", DEMO_PASSWORD),
    "customer2": ("customer2", DEMO_PASSWORD),
    "service": ("service", DEMO_PASSWORD),
    "prepress": ("prepress", DEMO_PASSWORD),
    "workshop": ("workshop", DEMO_PASSWORD),
    "workshop2": ("workshop2", DEMO_PASSWORD),
}


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="session")
def tokens(client):
    out = {}
    for role, (username, pw) in ACCOUNTS.items():
        r = client.post("/api/auth/login", json={"username": username, "password": pw})
        assert r.status_code == 200, r.text
        out[role] = r.json()["token"]
    return out


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def db_conn():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()

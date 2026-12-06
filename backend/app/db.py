"""SQLite 数据访问层。

设计要点：
- 使用 isolation_level=None 的 autocommit 连接，业务代码显式
  ``BEGIN IMMEDIATE`` / ``COMMIT``，把“检查 + 写入”放进同一个写事务，
  用来保证车间争领、批准与换稿并发、幂等上传等竞争条件的原子性。
- 所有金额以整数“分”存储。
- 时间统一存 UTC ISO-8601 字符串（毫秒），前端按本地时区展示。
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

from . import config


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def connect() -> sqlite3.Connection:
    config.ensure_dirs()
    conn = sqlite3.connect(
        str(config.DB_PATH), timeout=15.0, isolation_level=None, check_same_thread=False
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """显式写事务；异常回滚。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT NOT NULL UNIQUE,
    password_salt   TEXT NOT NULL,
    password_hash   TEXT NOT NULL,
    display_name    TEXT NOT NULL,
    role            TEXT NOT NULL CHECK (role IN ('customer','service','prepress','workshop')),
    station         TEXT,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id    INTEGER,
    actor_id    INTEGER,
    actor_name  TEXT,
    actor_role  TEXT,
    action      TEXT NOT NULL,
    detail      TEXT NOT NULL DEFAULT '{}',
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_order ON audit_events(order_id, id);

CREATE TABLE IF NOT EXISTS files (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id         INTEGER NOT NULL REFERENCES orders(id),
    proof_version_id INTEGER,
    storage_key      TEXT NOT NULL,   -- 受控目录内相对路径，服务端生成（内容寻址，可被多记录引用）
    original_name    TEXT NOT NULL,
    mime             TEXT NOT NULL,
    size_bytes       INTEGER NOT NULL,
    sha256           TEXT NOT NULL,
    kind             TEXT NOT NULL CHECK (kind IN ('proof','preview','attachment')),
    uploaded_by      INTEGER REFERENCES users(id),
    created_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_files_order ON files(order_id);
CREATE INDEX IF NOT EXISTS idx_files_proof ON files(proof_version_id);
CREATE INDEX IF NOT EXISTS idx_files_key ON files(storage_key);

CREATE TABLE IF NOT EXISTS orders (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no           TEXT NOT NULL UNIQUE,
    customer_id        INTEGER NOT NULL REFERENCES users(id),
    title              TEXT NOT NULL,
    paper              TEXT NOT NULL,
    size_label         TEXT NOT NULL,
    size_mm            TEXT NOT NULL,
    sides              TEXT NOT NULL CHECK (sides IN ('single','double')),
    quantity           INTEGER NOT NULL CHECK (quantity > 0),
    delivery_date      TEXT NOT NULL,           -- YYYY-MM-DD
    notes              TEXT NOT NULL DEFAULT '',
    status             TEXT NOT NULL,
    spec_version       INTEGER NOT NULL DEFAULT 1,
    frozen_spec_json   TEXT,                    -- 接受报价时冻结的规格快照
    accepted_quote_id  INTEGER,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    cancelled_at       TEXT,
    cancel_reason      TEXT
);
CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_id, id);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);

CREATE TABLE IF NOT EXISTS quotes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id        INTEGER NOT NULL REFERENCES orders(id),
    kind            TEXT NOT NULL CHECK (kind IN ('initial','change')),
    change_request_id INTEGER,
    lines_json      TEXT NOT NULL,              -- [{name, amount_fen}]
    amount_fen      INTEGER NOT NULL CHECK (amount_fen >= 0),
    status          TEXT NOT NULL CHECK (status IN ('open','accepted','expired','superseded')),
    note            TEXT NOT NULL DEFAULT '',
    valid_from      TEXT NOT NULL,
    valid_until     TEXT NOT NULL,
    created_by      INTEGER REFERENCES users(id),
    created_at      TEXT NOT NULL,
    accepted_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_quotes_order ON quotes(order_id, id);

CREATE TABLE IF NOT EXISTS change_requests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id      INTEGER NOT NULL REFERENCES orders(id),
    customer_id   INTEGER NOT NULL REFERENCES users(id),
    reason        TEXT NOT NULL,
    new_spec_json TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('requested','quoted','accepted','rejected','withdrawn')),
    quote_id      INTEGER REFERENCES quotes(id),
    response_note TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    handled_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_change_order ON change_requests(order_id, id);

CREATE TABLE IF NOT EXISTS cancel_requests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id      INTEGER NOT NULL REFERENCES orders(id),
    customer_id   INTEGER NOT NULL REFERENCES users(id),
    reason        TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('requested','approved','rejected')),
    decision_note TEXT NOT NULL DEFAULT '',
    handled_by    INTEGER REFERENCES users(id),
    created_at    TEXT NOT NULL,
    handled_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_cancel_order ON cancel_requests(order_id, id);

CREATE TABLE IF NOT EXISTS proof_versions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    proof_uuid      TEXT NOT NULL UNIQUE,       -- 每次上传生成的新校样身份
    order_id        INTEGER NOT NULL REFERENCES orders(id),
    spec_version    INTEGER NOT NULL,
    version_no      INTEGER NOT NULL,           -- 同订单内递增
    file_id         INTEGER NOT NULL REFERENCES files(id),
    preview_file_id INTEGER NOT NULL REFERENCES files(id),
    manifest_json   TEXT NOT NULL DEFAULT '[]', -- 简单附件清单
    content_sha256  TEXT NOT NULL,
    note            TEXT NOT NULL DEFAULT '',
    uploaded_by     INTEGER REFERENCES users(id),
    is_current      INTEGER NOT NULL DEFAULT 1, -- 同规格下最新版本
    superseded_by_id INTEGER,
    created_at      TEXT NOT NULL,
    UNIQUE(order_id, version_no)
);
CREATE INDEX IF NOT EXISTS idx_proofs_order ON proof_versions(order_id, id);
CREATE INDEX IF NOT EXISTS idx_proofs_current ON proof_versions(order_id, is_current);

CREATE TABLE IF NOT EXISTS review_tasks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    proof_version_id INTEGER NOT NULL REFERENCES proof_versions(id),
    track           TEXT NOT NULL CHECK (track IN ('internal','customer')),
    status          TEXT NOT NULL CHECK (status IN ('pending','approved','rejected','withdrawn')),
    valid           INTEGER NOT NULL DEFAULT 1, -- 批准被新版本取代后置 0（失去当前效力）
    requested_at    TEXT,                        -- 客户任务送审时刻；内审在上传时建立
    activated_by    INTEGER REFERENCES users(id),
    viewed_at       TEXT,                         -- 客户“已查看”，绝不等于批准
    acted_at        TEXT,
    actor_id        INTEGER REFERENCES users(id),
    actor_name      TEXT,
    note            TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    UNIQUE(proof_version_id, track)
);
CREATE INDEX IF NOT EXISTS idx_review_proof ON review_tasks(proof_version_id);
CREATE INDEX IF NOT EXISTS idx_review_pending ON review_tasks(status, valid, track);

CREATE TABLE IF NOT EXISTS permits (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    permit_no       TEXT NOT NULL UNIQUE,
    order_id        INTEGER NOT NULL REFERENCES orders(id),
    proof_version_id INTEGER NOT NULL UNIQUE REFERENCES proof_versions(id),
    spec_version    INTEGER NOT NULL,
    spec_hash       TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('issued','claimed','stopped','revoked')),
    issued_at       TEXT NOT NULL,
    claimed_at      TEXT,
    claimed_by_id   INTEGER REFERENCES users(id),
    claimed_by_name TEXT,
    station         TEXT,
    started_at      TEXT,
    work_order_id   INTEGER
);
CREATE INDEX IF NOT EXISTS idx_permits_status ON permits(status, id);
CREATE INDEX IF NOT EXISTS idx_permits_order ON permits(order_id, id);

CREATE TABLE IF NOT EXISTS work_orders (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    wo_no          TEXT NOT NULL UNIQUE,
    permit_id      INTEGER NOT NULL UNIQUE REFERENCES permits(id),
    order_id       INTEGER NOT NULL REFERENCES orders(id),
    proof_version_id INTEGER NOT NULL REFERENCES proof_versions(id),
    claimed_by_id  INTEGER REFERENCES users(id),
    operator_name  TEXT NOT NULL,
    station        TEXT NOT NULL DEFAULT '',
    claimed_at     TEXT NOT NULL,
    started_at     TEXT NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('active','stopped','completed')),
    stopped_at     TEXT,
    stop_reason    TEXT NOT NULL DEFAULT '',
    completed_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_wo_status ON work_orders(status, id);
CREATE INDEX IF NOT EXISTS idx_wo_order ON work_orders(order_id, id);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    key        TEXT NOT NULL,
    user_id    INTEGER NOT NULL,
    scope      TEXT NOT NULL,
    fingerprint TEXT NOT NULL DEFAULT '',
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (key, user_id, scope)
);

-- ===========================================================================
-- 开工后变更（revision）领域：模拟印机、真实计数、可靠停机、变更单与旧品台账
-- 设计原则：旧签样、原生产许可、真实已印计数全部保留；变更单与原订单关联但
-- 绝不覆盖旧工单。所有计数只增不减，停机点以印机实际结算序号为准。
-- ===========================================================================

-- 单例虚拟业务时钟：默认手动推进（确定性测试/演示），可切换自动倍率。
CREATE TABLE IF NOT EXISTS sim_state (
    id               INTEGER PRIMARY KEY CHECK (id = 1),
    sim_base_minutes REAL NOT NULL DEFAULT 0,      -- 上次锚定时的虚拟业务分钟
    anchor_real_at   TEXT NOT NULL,                -- 锚定真实时刻
    auto_multiplier  REAL NOT NULL DEFAULT 0,      -- 每真实分钟推进的虚拟分钟；0=纯手动
    updated_at       TEXT NOT NULL
);

-- 模拟印机（本地印机，每分钟印 10 份）。
CREATE TABLE IF NOT EXISTS presses (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    press_code      TEXT NOT NULL UNIQUE,
    name            TEXT NOT NULL,
    rate_per_minute INTEGER NOT NULL DEFAULT 10,
    created_at      TEXT NOT NULL
);

-- 生产运行：每个工单一条，承载“真实已印计数”与等待时间；计数单调递增。
CREATE TABLE IF NOT EXISTS production_runs (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    run_no              TEXT NOT NULL UNIQUE,
    work_order_id       INTEGER NOT NULL UNIQUE REFERENCES work_orders(id),
    permit_id           INTEGER NOT NULL REFERENCES permits(id),
    order_id            INTEGER NOT NULL REFERENCES orders(id),
    press_id            INTEGER NOT NULL REFERENCES presses(id),
    spec_version        INTEGER NOT NULL,
    generation          INTEGER NOT NULL DEFAULT 1, -- 停机后恢复即 +1，用于识别陈旧停机指令
    status              TEXT NOT NULL CHECK (status IN ('running','paused','completed')),
    rate_per_minute     INTEGER NOT NULL DEFAULT 10,
    target_quantity     INTEGER NOT NULL,
    printed_total       INTEGER NOT NULL DEFAULT 0, -- 已结算的真实已印份数（最后完成序号）
    fractional_carry    REAL NOT NULL DEFAULT 0,    -- 未满 1 份的累计进度，避免丢份
    last_sim_minutes    REAL NOT NULL,             -- 上次结算时的虚拟分钟
    started_sim_minutes REAL NOT NULL,
    wait_minutes        REAL NOT NULL DEFAULT 0,    -- 累计机器等待（停机）分钟
    paused_sim_minutes  REAL,
    completed_sim_minutes REAL,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_order ON production_runs(order_id, id);
CREATE INDEX IF NOT EXISTS idx_runs_status ON production_runs(status);

-- 可靠停机指令：原停止号可查询，回执可迟到/丢失，陈旧回执不得停错机器。
CREATE TABLE IF NOT EXISTS stop_commands (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    stop_no            TEXT NOT NULL UNIQUE,
    revision_order_id  INTEGER REFERENCES revision_orders(id),
    work_order_id      INTEGER NOT NULL REFERENCES work_orders(id),
    order_id           INTEGER NOT NULL REFERENCES orders(id),
    press_id           INTEGER NOT NULL REFERENCES presses(id),
    run_generation     INTEGER NOT NULL,            -- 签发时工单的生产代
    reason             TEXT NOT NULL DEFAULT '',
    issued_sim_minutes REAL NOT NULL,
    status             TEXT NOT NULL CHECK (status IN ('issued','delivered','acked','obsolete')),
    delivered_sim_minutes REAL,
    stopped_sequence   INTEGER,                     -- 实际停机点（最后完成序号）
    delivery_attempts  INTEGER NOT NULL DEFAULT 0,
    acked_by           INTEGER REFERENCES users(id),
    acked_at           TEXT,
    ack_sim_minutes    REAL,
    created_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_stop_wo ON stop_commands(work_order_id, id);

-- 开工后变更单：关联原订单与受影响旧工单，独立存续、不覆盖旧工单。
CREATE TABLE IF NOT EXISTS revision_orders (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    revision_no               TEXT NOT NULL UNIQUE,
    order_id                  INTEGER NOT NULL REFERENCES orders(id),
    customer_id               INTEGER NOT NULL REFERENCES users(id),
    affected_work_order_id    INTEGER NOT NULL REFERENCES work_orders(id),
    original_proof_version_id INTEGER NOT NULL REFERENCES proof_versions(id),
    reason                    TEXT NOT NULL,
    new_file_id               INTEGER REFERENCES files(id),
    new_filename              TEXT NOT NULL DEFAULT '',
    new_file_sha              TEXT NOT NULL DEFAULT '',
    new_file_mime             TEXT NOT NULL DEFAULT '',
    strategy                  TEXT NOT NULL CHECK (strategy IN ('stop_first','cap_first')),
    status                    TEXT NOT NULL,
    printed_at_request        INTEGER NOT NULL,      -- 受理瞬间真实已印（不可变快照）
    stop_command_id           INTEGER REFERENCES stop_commands(id),
    stopped_sequence          INTEGER,
    cost_rule_json            TEXT NOT NULL DEFAULT '{}',
    cap_amount_fen            INTEGER,
    cap_accepted_at           TEXT,
    cap_accepted_by           INTEGER REFERENCES users(id),
    quote_id                  INTEGER REFERENCES quotes(id),
    final_amount_fen          INTEGER,
    final_old_printed         INTEGER,               -- 结算时确认的旧稿实际印数
    final_new_quantity        INTEGER,               -- 新稿应印数量（扣客户已接受旧稿，不扣报废）
    service_confirmed_at      TEXT,
    service_confirmed_by      INTEGER REFERENCES users(id),
    customer_confirmed_at     TEXT,
    customer_confirmed_by     INTEGER REFERENCES users(id),
    new_spec_version          INTEGER,
    new_proof_version_id      INTEGER REFERENCES proof_versions(id),
    new_permit_id             INTEGER REFERENCES permits(id),
    rejection_note            TEXT NOT NULL DEFAULT '',
    rejected_by               INTEGER REFERENCES users(id),
    withdrawn_at              TEXT,
    created_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL,
    handled_at                TEXT
);
CREATE INDEX IF NOT EXISTS idx_rev_order ON revision_orders(order_id, id);
CREATE INDEX IF NOT EXISTS idx_rev_status ON revision_orders(status);

-- 旧品处置：报废 / 客户接受部分交付 / 隔离待定，全部带数量与批准依据。
CREATE TABLE IF NOT EXISTS stock_dispositions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id         INTEGER NOT NULL REFERENCES orders(id),
    revision_order_id INTEGER REFERENCES revision_orders(id),
    work_order_id    INTEGER NOT NULL REFERENCES work_orders(id),
    proof_version_id INTEGER NOT NULL REFERENCES proof_versions(id),
    kind             TEXT NOT NULL CHECK (kind IN ('scrap','partial_delivery','quarantine')),
    quantity         INTEGER NOT NULL CHECK (quantity > 0),
    status           TEXT NOT NULL CHECK (status IN ('proposed','approved','rejected')),
    requested_by     INTEGER REFERENCES users(id),
    approved_by      INTEGER REFERENCES users(id),
    approver_role    TEXT NOT NULL DEFAULT '',
    note             TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL,
    handled_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_disp_order ON stock_dispositions(order_id, id);

-- 系统级键值设置（如开发者选定的开工后变更停机策略）；非客户可选项。
CREATE TABLE IF NOT EXISTS app_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

# 既有库的增量列（幂等 ALTER）。测试库每次重建，但 data/ 下的旧库需要平滑迁移。
_COLUMN_MIGRATIONS = {
    "orders": [
        ("unit_cost_fen", "INTEGER NOT NULL DEFAULT 0"),       # 已印旧稿每份实际成本（分）
        ("plate_change_fee_fen", "INTEGER NOT NULL DEFAULT 0"),  # 一次换版费（分）
        ("new_unit_cost_fen", "INTEGER NOT NULL DEFAULT 0"),   # 新印每份成本（分）
    ],
    "work_orders": [
        ("press_id", "INTEGER"),
        ("run_generation", "INTEGER NOT NULL DEFAULT 1"),
    ],
}


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _migrate(conn: sqlite3.Connection) -> None:
    for table, columns in _COLUMN_MIGRATIONS.items():
        existing = _column_names(conn, table)
        for name, decl in columns:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def init_db() -> None:
    config.ensure_dirs()
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
    finally:
        conn.close()


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def query_one(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    return row_to_dict(conn.execute(sql, params).fetchone())


def query_all(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]

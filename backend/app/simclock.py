"""模拟业务时钟（sim clock）。

印机模拟“每分钟印 10 份”，但真实墙钟不适合演示与确定性测试，因此引入一个
单例虚拟业务时钟，单位为“业务分钟（浮点）”：

- 默认 **手动推进**（auto_multiplier=0）：时间只在显式调用 :func:`advance` 时前进，
  停机点、等待时长完全可复现，测试与场景脚本能精确断言“停在第 40 / 90 份”。
- 可切换 **自动倍率**：每个真实分钟推进 N 个业务分钟（N 可为小数），用于演示页
  让印机自动跑；切换前会先把已累积的业务时间结算进基准，避免跳变。

所有写入都应在调用方的显式事务内执行；读取为普通 SELECT。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from .db import now_iso, query_one, transaction


def _real_now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_state(conn: sqlite3.Connection) -> dict:
    row = query_one(conn, "SELECT * FROM sim_state WHERE id=1")
    if row:
        return row
    now = now_iso()
    conn.execute(
        "INSERT INTO sim_state (id, sim_base_minutes, anchor_real_at, auto_multiplier, updated_at)"
        " VALUES (1, 0, ?, 0, ?)",
        (now, now),
    )
    return query_one(conn, "SELECT * FROM sim_state WHERE id=1")


def now_minutes(conn: sqlite3.Connection) -> float:
    """当前虚拟业务分钟。自动模式下按真实流逝折算，手动模式即基准值。"""
    st = ensure_state(conn)
    base = float(st["sim_base_minutes"])
    mult = float(st["auto_multiplier"])
    if mult <= 0:
        return base
    anchor = datetime.fromisoformat(st["anchor_real_at"].replace("Z", "+00:00"))
    elapsed_real_min = (_real_now() - anchor).total_seconds() / 60.0
    return base + elapsed_real_min * mult


def advance(conn: sqlite3.Connection, minutes: float) -> float:
    """推进虚拟时钟若干业务分钟（手动/自动模式通用），返回推进后的业务分钟。

    实现上先把“当前业务分钟”结算为新的基准并重新锚定，再叠加 minutes，
    因此无论自动倍率如何都不会重复计秒。
    """
    if minutes < 0:
        raise ValueError("虚拟时钟只能前进，不能回拨")
    st = ensure_state(conn)
    current = now_minutes(conn)
    new_base = current + float(minutes)
    now = now_iso()
    conn.execute(
        "UPDATE sim_state SET sim_base_minutes=?, anchor_real_at=?, auto_multiplier=0, updated_at=? WHERE id=1",
        (new_base, now, now),
    )
    return new_base


def set_auto(conn: sqlite3.Connection, multiplier: float) -> dict:
    """切换自动倍率（每真实分钟对应的业务分钟）。multiplier=0 回到纯手动。"""
    if multiplier < 0:
        raise ValueError("自动倍率不能为负")
    current = now_minutes(conn)
    now = now_iso()
    conn.execute(
        "UPDATE sim_state SET sim_base_minutes=?, anchor_real_at=?, auto_multiplier=?, updated_at=? WHERE id=1",
        (current, now, float(multiplier), now),
    )
    return query_one(conn, "SELECT * FROM sim_state WHERE id=1")


def reset(conn: sqlite3.Connection) -> None:
    """归零虚拟时钟（演示重置用）。"""
    now = now_iso()
    ensure_state(conn)
    conn.execute(
        "UPDATE sim_state SET sim_base_minutes=0, anchor_real_at=?, auto_multiplier=0, updated_at=? WHERE id=1",
        (now, now),
    )


def state_dict(conn: sqlite3.Connection) -> dict:
    st = ensure_state(conn)
    return {
        "sim_minutes": round(now_minutes(conn), 3),
        "auto_multiplier": float(st["auto_multiplier"]),
        "updated_at": st["updated_at"],
    }

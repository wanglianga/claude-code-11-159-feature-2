"""数据库行 → API JSON 的序列化与完整性报告。"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from . import storage


def serialize_user(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
        "station": row.get("station"),
    }


def serialize_file(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "id": row["id"],
        "order_id": row["order_id"],
        "proof_version_id": row.get("proof_version_id"),
        "original_name": row["original_name"],
        "mime": row["mime"],
        "size_bytes": row["size_bytes"],
        "sha256": row["sha256"],
        "kind": row["kind"],
        "created_at": row["created_at"],
        "content_url": f"/api/files/{row['id']}/content",
        "preview_url": f"/api/files/{row['id']}/content?inline=1",
        "download_url": f"/api/files/{row['id']}/content?download=1",
    }


def serialize_quote(row: dict[str, Any]) -> dict[str, Any]:
    lines = json.loads(row["lines_json"] or "[]")
    return {
        "id": row["id"],
        "order_id": row["order_id"],
        "kind": row["kind"],
        "change_request_id": row.get("change_request_id"),
        "lines": lines,
        "amount_fen": row["amount_fen"],
        "status": row["status"],
        "note": row["note"],
        "valid_from": row["valid_from"],
        "valid_until": row["valid_until"],
        "created_by": row.get("created_by"),
        "created_at": row["created_at"],
        "accepted_at": row.get("accepted_at"),
        "expired": row["status"] == "open" and row["valid_until"] < _now(),
    }


def _now() -> str:
    from .db import now_iso
    return now_iso()


def serialize_review_task(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "id": row["id"],
        "proof_version_id": row["proof_version_id"],
        "track": row["track"],
        "status": row["status"],
        "valid": bool(row["valid"]),
        "requested_at": row["requested_at"],
        "viewed_at": row["viewed_at"],
        "acted_at": row["acted_at"],
        "actor_id": row["actor_id"],
        "actor_name": row["actor_name"],
        "note": row["note"],
        "created_at": row["created_at"],
        "awaiting_customer_send": row["track"] == "customer" and row["requested_at"] is None,
    }


def proof_integrity(conn: sqlite3.Connection, proof: dict[str, Any]) -> dict[str, Any]:
    """核对校样主文件、预览与全部附件的真实字节与摘要。"""
    problems: list[dict[str, Any]] = []
    checked: list[dict[str, Any]] = []
    file_ids = [proof["file_id"], proof["preview_file_id"]]
    manifest = json.loads(proof.get("manifest_json") or "[]")
    for entry in manifest:
        if entry.get("file_id") not in file_ids:
            file_ids.append(entry["file_id"])
    for fid in dict.fromkeys(file_ids):
        f = conn.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
        if not f:
            problems.append({"file_id": fid, "name": f"file#{fid}", "reason": "record_missing"})
            continue
        ok, actual = storage.verify_file_bytes(f["storage_key"], f["sha256"], f["size_bytes"])
        checked.append({"file_id": f["id"], "name": f["original_name"], "ok": ok})
        if not ok:
            path = storage.resolve_path(f["storage_key"])
            reason = "missing" if path is None or not path.exists() else "bytes_tampered"
            problems.append({
                "file_id": f["id"], "name": f["original_name"], "reason": reason,
                "expected_sha256": f["sha256"], "actual_sha256": actual,
            })
    return {"ok": not problems, "problems": problems, "checked": checked}


def serialize_proof(conn: sqlite3.Connection, proof: dict[str, Any], *, with_integrity: bool = True) -> dict[str, Any]:
    main_file = conn.execute("SELECT * FROM files WHERE id=?", (proof["file_id"],)).fetchone()
    preview_file = conn.execute("SELECT * FROM files WHERE id=?", (proof["preview_file_id"],)).fetchone()
    manifest = json.loads(proof.get("manifest_json") or "[]")
    attachments = []
    for entry in manifest:
        f = conn.execute("SELECT * FROM files WHERE id=?", (entry["file_id"],)).fetchone()
        if f:
            attachments.append(serialize_file(dict(f)))
    tasks = {
        "internal": serialize_review_task(
            conn.execute("SELECT * FROM review_tasks WHERE proof_version_id=? AND track='internal'", (proof["id"],)).fetchone()
        ),
        "customer": serialize_review_task(
            conn.execute("SELECT * FROM review_tasks WHERE proof_version_id=? AND track='customer'", (proof["id"],)).fetchone()
        ),
    }
    permit_row = conn.execute("SELECT * FROM permits WHERE proof_version_id=?", (proof["id"],)).fetchone()
    data = {
        "id": proof["id"],
        "proof_uuid": proof["proof_uuid"],
        "order_id": proof["order_id"],
        "spec_version": proof["spec_version"],
        "version_no": proof["version_no"],
        "file_id": proof["file_id"],
        "preview_file_id": proof["preview_file_id"],
        "content_sha256": proof["content_sha256"],
        "note": proof["note"],
        "created_at": proof["created_at"],
        "is_current": bool(proof["is_current"]),
        "superseded_by_id": proof["superseded_by_id"],
        "main_file": serialize_file(dict(main_file)) if main_file else None,
        "preview_file": serialize_file(dict(preview_file)) if preview_file else None,
        "manifest": manifest,
        "attachments": attachments,
        "tasks": tasks,
        "permit": serialize_permit(dict(permit_row)) if permit_row else None,
    }
    if with_integrity:
        data["integrity"] = proof_integrity(conn, proof)
    return data


def serialize_permit(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "permit_no": row["permit_no"],
        "order_id": row["order_id"],
        "proof_version_id": row["proof_version_id"],
        "spec_version": row["spec_version"],
        "spec_hash": row["spec_hash"],
        "status": row["status"],
        "issued_at": row["issued_at"],
        "claimed_at": row["claimed_at"],
        "claimed_by_id": row["claimed_by_id"],
        "claimed_by_name": row["claimed_by_name"],
        "station": row["station"],
        "started_at": row["started_at"],
        "work_order_id": row["work_order_id"],
    }


def serialize_work_order(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "wo_no": row["wo_no"],
        "permit_id": row["permit_id"],
        "order_id": row["order_id"],
        "proof_version_id": row["proof_version_id"],
        "claimed_by_id": row["claimed_by_id"],
        "operator_name": row["operator_name"],
        "station": row["station"],
        "claimed_at": row["claimed_at"],
        "started_at": row["started_at"],
        "status": row["status"],
        "stopped_at": row["stopped_at"],
        "stop_reason": row["stop_reason"],
        "completed_at": row["completed_at"],
    }


def serialize_change_request(conn: sqlite3.Connection, row: dict[str, Any]) -> dict[str, Any]:
    quote = conn.execute("SELECT * FROM quotes WHERE id=?", (row["quote_id"],)).fetchone() if row["quote_id"] else None
    return {
        "id": row["id"],
        "order_id": row["order_id"],
        "customer_id": row["customer_id"],
        "reason": row["reason"],
        "new_spec": json.loads(row["new_spec_json"] or "{}"),
        "status": row["status"],
        "quote_id": row["quote_id"],
        "quote": serialize_quote(dict(quote)) if quote else None,
        "response_note": row["response_note"],
        "created_at": row["created_at"],
        "handled_at": row["handled_at"],
    }


def serialize_cancel_request(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "order_id": row["order_id"],
        "customer_id": row["customer_id"],
        "reason": row["reason"],
        "status": row["status"],
        "decision_note": row["decision_note"],
        "handled_by": row["handled_by"],
        "created_at": row["created_at"],
        "handled_at": row["handled_at"],
    }


def serialize_order(conn: sqlite3.Connection, row: dict[str, Any], *, detailed: bool = True) -> dict[str, Any]:
    customer = conn.execute("SELECT * FROM users WHERE id=?", (row["customer_id"],)).fetchone()
    data: dict[str, Any] = {
        "id": row["id"],
        "order_no": row["order_no"],
        "customer_id": row["customer_id"],
        "customer": serialize_user(dict(customer)) if customer else None,
        "title": row["title"],
        "paper": row["paper"],
        "size_label": row["size_label"],
        "size_mm": row["size_mm"],
        "sides": row["sides"],
        "quantity": row["quantity"],
        "delivery_date": row["delivery_date"],
        "notes": row["notes"],
        "status": row["status"],
        "spec_version": row["spec_version"],
        "frozen_spec": json.loads(row["frozen_spec_json"]) if row["frozen_spec_json"] else None,
        "accepted_quote_id": row["accepted_quote_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "cancelled_at": row["cancelled_at"],
        "cancel_reason": row["cancel_reason"],
        "unit_cost_fen": row.get("unit_cost_fen", 0),
        "plate_change_fee_fen": row.get("plate_change_fee_fen", 0),
        "new_unit_cost_fen": row.get("new_unit_cost_fen", 0),
    }
    if not detailed:
        latest_quote = conn.execute(
            "SELECT * FROM quotes WHERE order_id=? ORDER BY id DESC LIMIT 1", (row["id"],)
        ).fetchone()
        data["latest_quote"] = serialize_quote(dict(latest_quote)) if latest_quote else None
        current_proof = conn.execute(
            "SELECT * FROM proof_versions WHERE order_id=? ORDER BY id DESC LIMIT 1", (row["id"],)
        ).fetchone()
        data["latest_proof_id"] = current_proof["id"] if current_proof else None
        permit = conn.execute(
            "SELECT * FROM permits WHERE order_id=? ORDER BY id DESC LIMIT 1", (row["id"],)
        ).fetchone()
        data["latest_permit"] = serialize_permit(dict(permit)) if permit else None
        wo = conn.execute(
            "SELECT * FROM work_orders WHERE order_id=? ORDER BY id DESC LIMIT 1", (row["id"],)
        ).fetchone()
        data["latest_work_order"] = serialize_work_order(dict(wo)) if wo else None
        return data

    quotes = conn.execute("SELECT * FROM quotes WHERE order_id=? ORDER BY id", (row["id"],)).fetchall()
    data["quotes"] = [serialize_quote(dict(q)) for q in quotes]
    changes = conn.execute("SELECT * FROM change_requests WHERE order_id=? ORDER BY id", (row["id"],)).fetchall()
    data["change_requests"] = [serialize_change_request(conn, dict(c)) for c in changes]
    cancels = conn.execute("SELECT * FROM cancel_requests WHERE order_id=? ORDER BY id", (row["id"],)).fetchall()
    data["cancel_requests"] = [serialize_cancel_request(dict(c)) for c in cancels]
    proofs = conn.execute("SELECT * FROM proof_versions WHERE order_id=? ORDER BY version_no DESC", (row["id"],)).fetchall()
    data["proofs"] = [serialize_proof(conn, dict(p)) for p in proofs]
    permits = conn.execute("SELECT * FROM permits WHERE order_id=? ORDER BY id", (row["id"],)).fetchall()
    data["permits"] = [serialize_permit(dict(p)) for p in permits]
    wos = conn.execute("SELECT * FROM work_orders WHERE order_id=? ORDER BY id", (row["id"],)).fetchall()
    data["work_orders"] = [serialize_work_order(dict(w)) for w in wos]
    # 开工后变更域：变更单、模拟生产运行、旧品处置、数量台账
    from . import revisions as _rev
    from . import press as _press
    from . import stock as _stock
    data["revision_orders"] = [
        _rev.serialize_revision(conn, dict(r))
        for r in conn.execute("SELECT * FROM revision_orders WHERE order_id=? ORDER BY id", (row["id"],)).fetchall()
    ]
    data["production_runs"] = [
        _press.serialize_run(conn, dict(r))
        for r in conn.execute("SELECT * FROM production_runs WHERE order_id=? ORDER BY id", (row["id"],)).fetchall()
    ]
    data["dispositions"] = [
        _stock.serialize_disposition(dict(d)) for d in _stock.list_dispositions(conn, row["id"])
    ]
    data["ledger"] = _stock.order_ledger(conn, row["id"])
    return data


def canonical_spec_hash(frozen_spec: dict[str, Any]) -> str:
    """冻结规格的规范化摘要；许可绑定它，规格一变哈希即变。"""
    from .storage import sha256_bytes
    canonical = json.dumps(frozen_spec, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256_bytes(canonical.encode("utf-8"))

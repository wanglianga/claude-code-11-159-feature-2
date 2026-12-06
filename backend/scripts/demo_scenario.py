"""端到端业务场景脚本（对运行中的 FastAPI 服务发真实 HTTP 请求）。

覆盖题目要求的时间线与竞争情形：
  S1 无改样单·串行组织：内审 2 分钟 → 内审通过后送客户 → 客户 5 分钟 → 齐签放行（逻辑 7 分钟）
  S2 无改样单·并行组织：同版同时送审 → 内审 2 分钟、客户 5 分钟 → 第 5 分钟合并放行
  S3A 并行第 2 分钟内审发现错字，而客户在第 ~1.5 分钟已批准旧样：旧批准随后失去当前效力
  S3B 客户只查看未批准：换稿时未完成请求被撤回，迟到批准被拒
  R1  两个浏览器（workshop / workshop2）并发领取同一许可：仅一个成功
  P1  下载权限：本人 200、跨客户 403、匿名 401、query token 可预览

时间压缩说明：脚本用 1 秒真实睡眠代表 1 个业务分钟（60 倍压缩），所有时间戳均取自
服务端审计/任务记录的真实 UTC 时间，脚本同时记录真实墙钟间隔与映射后的逻辑分钟。

用法：
  先启动服务：cd backend && .venv/bin/uvicorn app.main:app --port 8000
  再运行：     .venv/bin/python scripts/demo_scenario.py [base_url]
产物：data/scenario-timeline.json（相对仓库 data 目录）
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from datetime import datetime, date, timedelta
from pathlib import Path

import httpx

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.pngutil import make_proof_png  # noqa: E402
from app import config  # noqa: E402

BASE_URL = sys.argv[1] if len(sys.argv) > 1 else os.getenv("PRINT_BASE_URL", "http://127.0.0.1:8000")
SCALE_SECONDS_PER_LOGICAL_MINUTE = 1.0  # 1 真实秒 = 1 逻辑分钟（压缩演示）
INTERNAL_MIN = 2
CUSTOMER_MIN = 5

TIMELINE: list[dict] = []
ASSERTIONS: list[dict] = []


def log(scenario: str, step: str, actor: str, action: str, *, code: int | None = None,
        note: str = "", logical_minute: float | None = None, wall_elapsed: float | None = None,
        payload: dict | None = None) -> None:
    entry = {
        "scenario": scenario, "step": step, "actor": actor, "action": action,
        "http_code": code, "note": note,
        "logical_minute": round(logical_minute, 2) if logical_minute is not None else None,
        "wall_elapsed_s": round(wall_elapsed, 3) if wall_elapsed is not None else None,
        "recorded_at": datetime.now().isoformat(timespec="milliseconds"),
    }
    if payload is not None:
        entry["payload"] = payload
    TIMELINE.append(entry)
    tag = f"[L{logical_minute:>4}m]" if logical_minute is not None else "      "
    print(f"  {tag} {scenario}/{step} {actor} {action} -> {code} {note}")


def check(name: str, ok: bool, detail: str = "") -> bool:
    ASSERTIONS.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"  {'PASS' if ok else 'FAIL'}  {name}  {detail}")
    return ok


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def gap_seconds(a: str | None, b: str | None) -> float | None:
    da, db = parse_ts(a), parse_ts(b)
    if not da or not db:
        return None
    return abs((db - da).total_seconds())


def future_date(days: int = 21) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def png(name: str, label: str, accent=(37, 99, 235), revision: str = "", title: str = "SCENARIO PROOF") -> bytes:
    path = Path(temp_dir) / name
    return make_proof_png(
        path, order_no="SCENARIO", title=title,
        spec_lines=["A4 210X297MM", "DOUBLE SIDE", "QTY 500", f"RUN {uuid.uuid4().hex[:8].upper()}"],
        version_label=label, accent=accent, revision_note=revision,
    )


temp_dir = str(config.DATA_DIR / "_scenario_tmp")
Path(temp_dir).mkdir(parents=True, exist_ok=True)


class ScenarioClient:
    def __init__(self) -> None:
        self.http = httpx.Client(base_url=BASE_URL, timeout=30)
        self.tokens: dict[str, str] = {}

    def login(self, username: str, password: str = "demo1234") -> str:
        r = self.http.post("/api/auth/login", json={"username": username, "password": password})
        r.raise_for_status()
        tok = r.json()["token"]
        self.tokens[username] = tok
        return tok

    def h(self, username: str) -> dict:
        return {"Authorization": f"Bearer {self.tokens[username]}"}

    def create_order(self, cust: str, title: str, qty: int = 500) -> dict:
        r = self.http.post("/api/orders", headers=self.h(cust), json={
            "title": title, "paper": "铜版纸 157g", "size_label": "A3", "size_mm": "297x420mm",
            "sides": "double", "quantity": qty, "delivery_date": future_date(21), "notes": "场景脚本自动单",
        })
        r.raise_for_status()
        return r.json()

    def quote_accept(self, cust: str, service: str, order_id: int, amount_fen: int = 128000) -> dict:
        r = self.http.post(f"/api/orders/{order_id}/quotes", headers=self.h(service), json={
            "lines": [{"name": "场景报价-印刷", "amount_fen": amount_fen}, {"name": "后工", "amount_fen": 12000}],
            "note": "场景报价", "valid_days": 7,
        })
        r.raise_for_status()
        qid = r.json()["id"]
        r = self.http.post(f"/api/quotes/{qid}/accept", headers=self.h(cust))
        r.raise_for_status()
        return r.json()

    def upload(self, cust_unused: str, pp: str, order_id: int, data: bytes, filename: str,
                idem: str | None = None, note: str = "场景校样") -> dict:
        headers = self.h(pp)
        if idem:
            headers["Idempotency-Key"] = idem
        r = self.http.post(
            "/api/proofs/upload", headers=headers,
            data={"order_id": str(order_id), "note": note},
            files={"proof": (filename, data, "image/png")},
        )
        if r.status_code != 200:
            raise RuntimeError(f"upload failed {r.status_code}: {r.text}")
        return r.json()

    def send(self, pp: str, pid: int) -> dict:
        r = self.http.post(f"/api/proofs/{pid}/send-customer", headers=self.h(pp))
        r.raise_for_status()
        return r.json()

    def view(self, cust: str, pid: int) -> dict:
        r = self.http.post(f"/api/proofs/{pid}/view", headers=self.h(cust))
        r.raise_for_status()
        return r.json()

    def decide(self, who: str, task_id: int, decision: str, note: str = "") -> httpx.Response:
        return self.http.post(f"/api/reviews/{task_id}/decide", headers=self.h(who),
                              json={"decision": decision, "note": note})

    def proof(self, who: str, pid: int) -> dict:
        return self.http.get(f"/api/proofs/{pid}", headers=self.h(who)).json()

    def order(self, who: str, oid: int) -> dict:
        return self.http.get(f"/api/orders/{oid}", headers=self.h(who)).json()


def run_serial(cli: ScenarioClient) -> dict:
    print("\n=== S1 串行：内审2分钟 → 送客户 → 客户5分钟 → 齐签（逻辑7分钟）===")
    t0 = time.monotonic()
    order = cli.create_order("customer", "场景S1-串行无改样")
    oid = order["id"]
    cli.quote_accept("customer", "service", oid)
    log("S1", "建单+报价+接受冻结", "customer/service", "order_frozen", code=200,
        logical_minute=0.0, wall_elapsed=time.monotonic() - t0)

    png_data = png("s1.png", "V1-SERIAL", (37, 99, 235))
    p = cli.upload("", "prepress", oid, png_data, "S1-串行校样.png")
    pid = p["id"]
    upload_server_at = p["created_at"]
    log("S1", "上传校样（内审请求同时建立）", "prepress", "proof_uploaded", code=200,
        note=f"proof_id={pid} version=v{p['version_no']} sha={p['content_sha256'][:12]}",
        logical_minute=0.0, wall_elapsed=time.monotonic() - t0,
        payload={"proof_id": pid, "version_no": p["version_no"]})

    time.sleep(INTERNAL_MIN * SCALE_SECONDS_PER_LOGICAL_MINUTE)
    r = cli.decide("prepress", p["tasks"]["internal"]["id"], "approve", "串行单内审通过（耗时2分钟）")
    assert r.status_code == 200, r.text
    p_after_internal = r.json()
    internal_acted = p_after_internal["tasks"]["internal"]["acted_at"]
    internal_gap = gap_seconds(upload_server_at, internal_acted)
    log("S1", "内审批准（此时客户尚未送审，不放行）", "prepress", "internal_approved", code=200,
        note=f"服务端记录内审耗时 {internal_gap:.1f}s（映射 {internal_gap / SCALE_SECONDS_PER_LOGICAL_MINUTE:.0f} 逻辑分钟）；permit={p_after_internal['permit']}",
        logical_minute=INTERNAL_MIN, wall_elapsed=time.monotonic() - t0)
    check("S1 内审后未提前放行（客户未送审）", p_after_internal["permit"] is None)

    cli.send("prepress", pid)
    send_wall = time.monotonic() - t0
    log("S1", "内审通过后才送客户（串行组织）", "prepress", "customer_review_sent", code=200,
        logical_minute=INTERNAL_MIN, wall_elapsed=send_wall)

    time.sleep(CUSTOMER_MIN * SCALE_SECONDS_PER_LOGICAL_MINUTE)
    r = cli.decide("customer", p_after_internal["tasks"]["customer"]["id"], "approve", "串行单客户批准（耗时5分钟）")
    assert r.status_code == 200, r.text
    final = r.json()
    permit = final["permit"]
    customer_acted = final["tasks"]["customer"]["acted_at"]
    customer_requested = final["tasks"]["customer"]["requested_at"]
    customer_gap = gap_seconds(customer_requested, customer_acted)
    total_gap = gap_seconds(upload_server_at, permit["issued_at"]) if permit else None
    log("S1", "客户批准 → 两方同版齐签，生成生产许可", "customer", "permit_issued", code=200,
        note=f"客户审阅 {customer_gap:.1f}s（映射 {customer_gap / SCALE_SECONDS_PER_LOGICAL_MINUTE:.0f} 分钟）；"
             f"上传到放行 {total_gap:.1f}s（映射 {total_gap / SCALE_SECONDS_PER_LOGICAL_MINUTE:.0f} 分钟）；permit_no={permit['permit_no'] if permit else None}",
        logical_minute=INTERNAL_MIN + CUSTOMER_MIN, wall_elapsed=time.monotonic() - t0,
        payload={"permit_no": permit["permit_no"] if permit else None})
    check("S1 串行总时长≈7逻辑分钟", total_gap is not None and 6.5 <= total_gap <= 8.5,
          f"实测 {total_gap:.2f}s 墙钟（压缩映射 {total_gap:.1f} 逻辑分钟）")
    check("S1 客户审阅≈5逻辑分钟", customer_gap is not None and 4.5 <= customer_gap <= 6.0,
          f"实测 {customer_gap:.2f}s")
    return {"order_id": oid, "proof_id": pid, "permit_id": permit["id"] if permit else None,
            "serial_total_s": total_gap}


def run_parallel(cli: ScenarioClient) -> dict:
    print("\n=== S2 并行：同版同时送审，内审2分钟/客户5分钟，第5分钟合并 ===")
    t0 = time.monotonic()
    order = cli.create_order("customer", "场景S2-并行无改样")
    oid = order["id"]
    cli.quote_accept("customer", "service", oid)
    png_data = png("s2.png", "V1-PARALLEL", (5, 150, 105))
    p = cli.upload("", "prepress", oid, png_data, "S2-并行校样.png")
    pid = p["id"]
    upload_at = p["created_at"]
    cli.send("prepress", pid)  # 上传后立即送客户 → 两条请求同时在途
    log("S2", "上传并立即同版送客户（并行组织）", "prepress", "both_reviews_active", code=200,
        logical_minute=0.0, wall_elapsed=time.monotonic() - t0, payload={"proof_id": pid})

    time.sleep(INTERNAL_MIN)
    r = cli.decide("prepress", p["tasks"]["internal"]["id"], "approve", "并行单内审2分钟通过")
    assert r.status_code == 200, r.text
    mid = r.json()
    log("S2", "内审第2分钟批准（客户仍在审阅）", "prepress", "internal_approved", code=200,
        note=f"此时 permit={mid['permit']}（应为 None）", logical_minute=2.0,
        wall_elapsed=time.monotonic() - t0)
    check("S2 仅内审通过不放行", mid["permit"] is None)

    time.sleep(CUSTOMER_MIN - INTERNAL_MIN)  # 到第5分钟
    r = cli.decide("customer", mid["tasks"]["customer"]["id"], "approve", "并行单客户第5分钟批准")
    assert r.status_code == 200, r.text
    final = r.json()
    permit = final["permit"]
    total_gap = gap_seconds(upload_at, permit["issued_at"]) if permit else None
    cust_gap = gap_seconds(final["tasks"]["customer"]["requested_at"], final["tasks"]["customer"]["acted_at"])
    log("S2", "客户第5分钟批准 → 合并放行", "customer", "permit_issued", code=200,
        note=f"上传到放行 {total_gap:.1f}s（映射 {total_gap / SCALE_SECONDS_PER_LOGICAL_MINUTE:.0f} 逻辑分钟）；客户请求到批准 {cust_gap:.1f}s",
        logical_minute=5.0, wall_elapsed=time.monotonic() - t0,
        payload={"permit_no": permit["permit_no"] if permit else None})
    check("S2 并行总时长≈5逻辑分钟", total_gap is not None and 4.5 <= total_gap <= 6.0,
          f"实测 {total_gap:.2f}s 墙钟（映射 {total_gap:.1f} 逻辑分钟）")
    return {"order_id": oid, "proof_id": pid, "permit_id": permit["id"] if permit else None,
            "parallel_total_s": total_gap}


def run_typo_case(cli: ScenarioClient, *, customer_approved_old: bool) -> dict:
    tag = "S3A" if customer_approved_old else "S3B"
    title = f"场景{tag}-并行第2分钟错字换稿" + ("-客户已批旧样" if customer_approved_old else "-客户仅查看")
    print(f"\n=== {tag} 并行遇错字换稿（{'旧批准随后失效' if customer_approved_old else '未完成请求撤回'}）===")
    t0 = time.monotonic()
    order = cli.create_order("customer", title, qty=800)
    oid = order["id"]
    cli.quote_accept("customer", "service", oid, amount_fen=165000)

    p1 = cli.upload("", "prepress", oid, png(f"{tag}-v1.png", "V1", (124, 58, 237)), f"{tag}-产品手册.png")
    v1 = p1["id"]
    cli.send("prepress", v1)
    log(tag, "v1 上传并并行送审", "prepress", "proof_uploaded+sent", code=200, logical_minute=0.0,
        wall_elapsed=time.monotonic() - t0, payload={"proof_id": v1, "filename": f"{tag}-产品手册.png"})

    time.sleep(1.0)
    cli.view("customer", v1)
    log(tag, "客户打开旧样查看（viewed_at，不等于批准）", "customer", "proof_viewed", code=200,
        logical_minute=1.0, wall_elapsed=time.monotonic() - t0)

    if customer_approved_old:
        time.sleep(0.5)
        r = cli.decide("customer", p1["tasks"]["customer"]["id"], "approve", "客户在错字发现前批准了 v1（后来无效）")
        assert r.status_code == 200, r.text
        log(tag, "客户第~1.5分钟明确批准 v1（内审尚未签，故暂无许可）", "customer", "customer_approved_v1",
            code=200, logical_minute=1.5, wall_elapsed=time.monotonic() - t0,
            payload={"customer_task_valid_after": r.json()["tasks"]["customer"]["valid"]})
        check(f"{tag} 客户旧批准已记录但未生成许可（内审未过）", r.json()["permit"] is None)

    # 第2分钟：内审发现错字并退改
    time.sleep(max(0.0, INTERNAL_MIN - (time.monotonic() - t0)))
    r = cli.decide("prepress", p1["tasks"]["internal"]["id"], "reject", "第2页联系电话错字（少一位），退回")
    assert r.status_code == 200, r.text
    log(tag, "内审第2分钟发现错字 → 退改 v1", "prepress", "internal_rejected", code=200,
        note="错字：联系电话少一位", logical_minute=2.0, wall_elapsed=time.monotonic() - t0)

    # 同名文件、不同字节 → 新校样身份
    p2 = cli.upload("", "prepress", oid,
                    png(f"{tag}-v2.png", "V2-TYPO-FIXED", (220, 38, 38), revision="PHONE FIXED"),
                    f"{tag}-产品手册.png", note="同名文件，字节与身份均为新版")
    v2 = p2["id"]
    log(tag, "同名文件重新上传 → 新校样身份+新内容摘要", "prepress", "proof_uploaded_v2", code=200,
        note=f"v2_id={v2} uuid={p2['proof_uuid'][:8]} sha={p2['content_sha256'][:12]}；v1_id={v1}",
        logical_minute=2.2, wall_elapsed=time.monotonic() - t0,
        payload={"v1_id": v1, "v2_id": v2, "same_filename": True,
                 "sha_changed": p2["content_sha256"] != p1["content_sha256"]})
    check(f"{tag} 同名上传生成不同身份与摘要", p2["id"] != v1 and p2["content_sha256"] != p1["content_sha256"])

    # 旧版状态核验
    old = cli.proof("customer", v1)
    log(tag, "客户点开旧通知/旧版本 → 看到历史样且不能批准新稿", "customer", "open_historical_v1", code=200,
        payload={"v1_is_current": old["is_current"],
                 "customer_status": old["tasks"]["customer"]["status"],
                 "customer_valid": old["tasks"]["customer"]["valid"],
                 "internal_status": old["tasks"]["internal"]["status"],
                 "internal_valid": old["tasks"]["internal"]["valid"]})
    if customer_approved_old:
        check(f"{tag} 旧客户批准已失去当前效力（valid=0）",
              old["tasks"]["customer"]["status"] == "approved" and old["tasks"]["customer"]["valid"] is False,
              f"status={old['tasks']['customer']['status']} valid={old['tasks']['customer']['valid']}")
    else:
        check(f"{tag} 未完成的客户请求已撤回（withdrawn）",
              old["tasks"]["customer"]["status"] == "withdrawn",
              f"status={old['tasks']['customer']['status']}")

    # 对旧任务的迟到/重复办理必须被拒
    r = cli.decide("customer", p1["tasks"]["customer"]["id"], "approve", "试图批准旧稿")
    log(tag, "对旧版客户任务再次批准 → 业务拒绝", "customer", "stale_approve_rejected", code=r.status_code,
        note=r.json().get("error", {}).get("code", r.text[:120]), logical_minute=2.4)
    check(f"{tag} 旧稿批准请求被拒（不能用旧通知开新稿）", r.status_code == 409
          and r.json()["error"]["code"] == "REVIEW_NOT_PENDING", f"HTTP {r.status_code}")

    # v2 完整双审 → 新许可
    r = cli.decide("prepress", p2["tasks"]["internal"]["id"], "approve", "错字已更正，内审通过")
    assert r.status_code == 200, r.text
    cli.send("prepress", v2)
    r = cli.decide("customer", p2["tasks"]["customer"]["id"], "approve", "v2 核对无误，批准")
    assert r.status_code == 200, r.text
    permit2 = r.json()["permit"]
    log(tag, "v2 同版双审齐备 → 新生产许可", "customer", "permit_issued_v2", code=200,
        note=f"permit_no={permit2['permit_no']} 绑定 proof_v2={v2} spec_version={permit2['spec_version']}",
        logical_minute=4.0, wall_elapsed=time.monotonic() - t0)
    check(f"{tag} 放行许可绑定新稿 v2", permit2 is not None and permit2["proof_version_id"] == v2)
    return {"order_id": oid, "v1": v1, "v2": v2, "permit_v2": permit2["id"] if permit2 else None}


def run_race(cli: ScenarioClient) -> dict:
    print("\n=== R1 两个浏览器并发领取同一生产许可 ===")
    order = cli.create_order("customer", "场景R1-双浏览器争领")
    oid = order["id"]
    cli.quote_accept("customer", "service", oid)
    p = cli.upload("", "prepress", oid, png("r1.png", "V1-RACE", (2, 132, 199)), "R1-争领校样.png")
    cli.send("prepress", p["id"])
    cli.decide("prepress", p["tasks"]["internal"]["id"], "approve", "内审")
    r = cli.decide("customer", p["tasks"]["customer"]["id"], "approve", "客户")
    permit_id = r.json()["permit"]["id"]
    log("R1", "双审通过，许可进入可领池", "system", "permit_issued", code=200,
        payload={"permit_id": permit_id})

    results: list[dict] = []
    barrier = threading.Barrier(2)

    def claim(username: str, station: str):
        c = httpx.Client(base_url=BASE_URL, timeout=30)
        try:
            barrier.wait()
            resp = c.post(f"/api/workshop/permits/{permit_id}/claim",
                          headers={"Authorization": f"Bearer {cli.tokens[username]}"},
                          json={"station": station})
            body = resp.json()
            results.append({"user": username, "station": station, "code": resp.status_code,
                            "error": body.get("error"),
                            "wo_no": (body.get("work_order") or {}).get("wo_no"),
                            "operator": (body.get("work_order") or {}).get("operator_name"),
                            "started_at": (body.get("work_order") or {}).get("started_at")})
        finally:
            c.close()

    t1 = threading.Thread(target=claim, args=("workshop", "WS-01"))
    t2 = threading.Thread(target=claim, args=("workshop2", "WS-02"))
    t0 = time.monotonic()
    t1.start(); t2.start(); t1.join(); t2.join()
    for res in sorted(results, key=lambda x: x["code"]):
        log("R1", "浏览器领取", res["user"], "claim", code=res["code"],
            note=json.dumps(res.get("error") or {"wo_no": res["wo_no"], "operator": res["operator"]},
                            ensure_ascii=False)[:180],
            wall_elapsed=time.monotonic() - t0)
    oks = [r for r in results if r["code"] == 200]
    conflicts = [r for r in results if r["code"] == 409 and (r["error"] or {}).get("code") == "ALREADY_CLAIMED"]
    check("R1 恰好一个浏览器领取成功", len(oks) == 1, f"success={[r['user'] for r in oks]}")
    check("R1 另一个收到 ALREADY_CLAIMED 并看到胜者", len(conflicts) == 1,
          f"conflict={[(r['user'], (r['error'] or {}).get('claimed_by_name')) for r in conflicts]}")
    if oks:
        check("R1 工单记录操作者与开工时刻", bool(oks[0]["operator"] and oks[0]["started_at"]),
              f"operator={oks[0]['operator']} started_at={oks[0]['started_at']}")
    return {"permit_id": permit_id, "results": results}


def _produce_order(cli: ScenarioClient, *, title: str, qty: int = 100) -> dict:
    """建单→含费用规则报价→接受→双审→领取开工。"""
    order = cli.create_order("customer", title, qty=qty)
    oid = order["id"]
    cost = {"unit_cost_fen": 200, "plate_change_fee_fen": 5000, "new_unit_cost_fen": 180}
    r = cli.http.post(f"/api/orders/{oid}/quotes", headers=cli.h("service"),
                      json={"lines": [{"name": "印刷费", "amount_fen": 200 * qty}], "valid_days": 7, **cost})
    r.raise_for_status()
    qid = r.json()["id"]
    cli.http.post(f"/api/quotes/{qid}/accept", headers=cli.h("customer")).raise_for_status()
    p = cli.upload("", "prepress", oid, png("rev-base.png", "V1"), "原稿.png")
    cli.send("prepress", p["id"])
    cli.decide("prepress", p["tasks"]["internal"]["id"], "approve", "内审").raise_for_status()
    rr = cli.decide("customer", p["tasks"]["customer"]["id"], "approve", "客户批准")
    rr.raise_for_status()
    permit = rr.json()["permit"]
    claim = cli.http.post(f"/api/workshop/permits/{permit['id']}/claim",
                          headers=cli.h("workshop"), json={"station": "WS-01"})
    claim.raise_for_status()
    return {"order": order, "proof": p, "permit": permit, "work_order": claim.json()["work_order"]}


def _advance(cli: ScenarioClient, minutes: float) -> None:
    r = cli.http.post("/api/workshop/sim/advance", headers=cli.h("workshop"), json={"minutes": minutes})
    r.raise_for_status()


def _open_revision(cli: ScenarioClient, oid: int, woid: int) -> dict:
    r = cli.http.post(
        "/api/revisions", headers=cli.h("customer"),
        data={"order_id": str(oid), "work_order_id": str(woid), "reason": "客户电话号码变更，需要换版重印新号码"},
        files={"new_file": ("改稿.png", png("rev-new.png", "V2-REV", (16, 185, 129)), "image/png")},
    )
    r.raise_for_status()
    return r.json()


def run_revision_stop_first(cli: ScenarioClient) -> dict:
    print("\n=== RV1 路线一（先停机）：100 份已印 40，受理即停，停在 40 ===")
    ctx = _produce_order(cli, title="场景RV1-先停机改号码")
    oid, woid, pid = ctx["order"]["id"], ctx["work_order"]["id"], ctx["proof"]["id"]
    _advance(cli, 4.0)
    cli.http.post("/api/revisions/strategy", headers=cli.h("service"), json={"strategy": "stop_first"}).raise_for_status()
    rev = _open_revision(cli, oid, woid)
    log("RV1", "受理格式有效变更（已印40），立即签发停机", "customer", "revision_created", code=200,
        payload={"revision": rev["revision_no"], "printed_at_request": rev["printed_at_request"],
                 "strategy": rev["strategy"]})
    check("RV1 受理瞬间已印=40", rev["printed_at_request"] == 40)
    r = cli.http.post(f"/api/revisions/{rev['id']}/stop-receipt", headers=cli.h("workshop"))
    rev = r.json()
    check("RV1 停机回执停在第40份", r.status_code == 200 and rev["stop_command"]["stopped_sequence"] == 40,
          f"stopped={rev['stop_command']['stopped_sequence']}")
    # 旧品：30 报废、10 客户接受
    d = cli.http.post("/api/dispositions", headers=cli.h("workshop"),
                      json={"order_id": oid, "work_order_id": woid, "proof_version_id": pid,
                            "revision_order_id": rev["id"], "kind": "scrap", "quantity": 30, "note": "错号报废"})
    d.raise_for_status()
    cli.http.post(f"/api/dispositions/{d.json()['id']}/decide", headers=cli.h("service"),
                  json={"decision": "approve"}).raise_for_status()
    d = cli.http.post("/api/dispositions", headers=cli.h("workshop"),
                      json={"order_id": oid, "work_order_id": woid, "proof_version_id": pid,
                            "revision_order_id": rev["id"], "kind": "partial_delivery", "quantity": 10,
                            "note": "客户留存"})
    d.raise_for_status()
    cli.http.post(f"/api/dispositions/{d.json()['id']}/decide", headers=cli.h("customer"),
                  json={"decision": "approve"}).raise_for_status()
    s = cli.http.post(f"/api/revisions/{rev['id']}/settle", headers=cli.h("service")).json()
    check("RV1 最终费用=29200分（8000+5000+16200）", s["final_amount_fen"] == 29200, str(s["final_amount_fen"]))
    check("RV1 新稿应印90份（扣客户接受旧稿10，报废30不扣）", s["final_new_quantity"] == 90)
    cli.http.post(f"/api/revisions/{rev['id']}/confirm/service", headers=cli.h("service")).raise_for_status()
    c = cli.http.post(f"/api/revisions/{rev['id']}/confirm/customer", headers=cli.h("customer"))
    check("RV1 双方确认后授权新规格", c.status_code == 200 and c.json()["status"] == "confirmed")
    led = cli.http.get(f"/api/orders/{oid}/ledger", headers=cli.h("customer")).json()
    check("RV1 台账：应得100、报废30、旧稿交付10、未做90",
          led["owed_quantity"] == 100 and led["scrap"] == 30 and led["old_good_delivered"] == 10
          and led["not_made"] == 90, str(led))
    return {"order_id": oid, "revision_id": rev["id"], "ledger": led}


def run_revision_cap_first(cli: ScenarioClient) -> dict:
    print("\n=== RV2 路线二（先核价上限）：受理时40，第5分钟才停机停在90，客户拒费用恢复原稿 ===")
    ctx = _produce_order(cli, title="场景RV2-先核价上限")
    oid, woid = ctx["order"]["id"], ctx["work_order"]["id"]
    _advance(cli, 4.0)
    cli.http.post("/api/revisions/strategy", headers=cli.h("service"), json={"strategy": "cap_first"}).raise_for_status()
    rev = _open_revision(cli, oid, woid)
    check("RV2 受理后先给最坏上限、未停机", rev["status"] == "cap_offered" and rev["stop_command"] is None)
    check("RV2 最坏上限受当前计数至总数约束", rev["cap_amount_fen"] >= 100 * 200 + 5000)
    _advance(cli, 5.0)  # 估价期间继续印到 90
    cli.http.post(f"/api/revisions/{rev['id']}/accept-cap", headers=cli.h("customer")).raise_for_status()
    r = cli.http.post(f"/api/revisions/{rev['id']}/stop-receipt", headers=cli.h("workshop"))
    rev = r.json()
    check("RV2 第5分钟停机停在第90份", rev["stop_command"]["stopped_sequence"] == 90,
          str(rev["stop_command"]["stopped_sequence"]))
    d = cli.http.post(f"/api/revisions/{rev['id']}/decline", headers=cli.h("customer"),
                      json={"note": "费用超出预期，拒绝并恢复原稿"})
    check("RV2 客户拒费用后变更驳回", d.status_code == 200 and d.json()["status"] == "rejected")
    run = cli.http.get(f"/api/workshop/runs/by-work-order/{woid}", headers=cli.h("workshop")).json()["run"]
    check("RV2 原稿恢复运行且生产代=2", run["status"] == "running" and run["generation"] == 2, str(run["generation"]))
    return {"order_id": oid, "revision_id": rev["id"]}


def run_revision_lost_receipt(cli: ScenarioClient) -> dict:
    print("\n=== RV3 停机回执丢失/未知：查询原停止号后重投，旧回执在恢复后失效 ===")
    ctx = _produce_order(cli, title="场景RV3-回执丢失")
    oid, woid = ctx["order"]["id"], ctx["work_order"]["id"]
    _advance(cli, 2.0)
    cli.http.post("/api/revisions/strategy", headers=cli.h("service"), json={"strategy": "stop_first"}).raise_for_status()
    rev = _open_revision(cli, oid, woid)
    stop_no = rev["stop_command"]["stop_no"]
    r = cli.http.post(f"/api/revisions/{rev['id']}/stop-receipt?lost=true", headers=cli.h("workshop"))
    check("RV3 回执丢失后指令仍 issued", r.json()["stop_command"]["status"] == "issued")
    _advance(cli, 2.0)  # 机器继续到 40
    q = cli.http.get(f"/api/workshop/stops/{stop_no}", headers=cli.h("workshop")).json()
    check("RV3 按原停止号查询到当前已印40、未停机", q["current_printed"] == 40 and q["status"] == "issued", str(q))
    r = cli.http.post(f"/api/workshop/stops/{stop_no}/deliver", headers=cli.h("workshop"))
    check("RV3 重投后在第40份停机", r.json()["stopped_sequence"] == 40 and r.json()["status"] == "acked")
    # 撤回恢复后，同号旧回执迟到不得停错机器
    cli.http.post(f"/api/revisions/{rev['id']}/withdraw", headers=cli.h("customer")).raise_for_status()
    r = cli.http.post(f"/api/workshop/stops/{stop_no}/deliver", headers=cli.h("workshop"))
    check("RV3 恢复后旧回执判 obsolete，不停错机器", r.json()["status"] == "obsolete", r.json()["status"])
    return {"order_id": oid, "stop_no": stop_no}


def run_download_check(cli: ScenarioClient) -> dict:
    print("\n=== P1 下载权限与真实字节 ===")
    orders = cli.http.get("/api/orders", headers=cli.h("customer")).json()["orders"]
    ord1 = next(o for o in orders if o["order_no"] == "ORD-000001")
    detail = cli.order("customer", ord1["id"])
    fid = detail["proofs"][0]["main_file"]["id"]
    sha = detail["proofs"][0]["content_sha256"]

    r1 = cli.http.get(f"/api/files/{fid}/content", headers=cli.h("customer"))
    log("P1", "客户本人下载校样", "customer", "download_own", code=r1.status_code,
        note=f"png_magic={r1.content[:8] == b'\x89PNG\r\n\x1a\n'} sha_header={r1.headers.get('x-content-sha256', '')[:12]}")
    check("P1 本人下载 200 且为真实 PNG 字节", r1.status_code == 200 and r1.content[:8] == b"\x89PNG\r\n\x1a\n")
    check("P1 响应摘要与库内一致", r1.headers.get("x-content-sha256") == sha)

    r2 = cli.http.get(f"/api/files/{fid}/content", headers=cli.h("customer2"))
    log("P1", "客户二尝试下载客户一文件", "customer2", "download_cross", code=r2.status_code,
        note=r2.json().get("error", {}).get("code", ""))
    check("P1 跨客户下载被拒 403", r2.status_code == 403 and r2.json()["error"]["code"] == "FORBIDDEN")

    r3 = cli.http.get(f"/api/files/{fid}/content")
    log("P1", "匿名下载", "anonymous", "download_anon", code=r3.status_code)
    check("P1 匿名下载被拒 401", r3.status_code == 401)

    r4 = cli.http.get(f"/api/files/{fid}/content?access_token={cli.tokens['customer']}")
    log("P1", "query token 供 <img> 预览", "customer", "preview_query_token", code=r4.status_code)
    check("P1 query token 预览 200", r4.status_code == 200 and r4.content[:8] == b"\x89PNG\r\n\x1a\n")
    return {"file_id": fid}


def main() -> int:
    print(f"场景脚本目标服务：{BASE_URL}（时间压缩：{SCALE_SECONDS_PER_LOGICAL_MINUTE} 秒 ≈ 1 业务分钟）")
    cli = ScenarioClient()
    try:
        health = cli.http.get("/api/health")
        health.raise_for_status()
        print("健康检查：", health.json())
        for u in ("customer", "customer2", "service", "prepress", "workshop", "workshop2"):
            cli.login(u)
        print("六个演示账号登录完成")

        s1 = run_serial(cli)
        s2 = run_parallel(cli)
        s3a = run_typo_case(cli, customer_approved_old=True)
        s3b = run_typo_case(cli, customer_approved_old=False)
        race = run_race(cli)
        rv1 = run_revision_stop_first(cli)
        rv2 = run_revision_cap_first(cli)
        rv3 = run_revision_lost_receipt(cli)
        dl = run_download_check(cli)
    except Exception as exc:  # noqa: BLE001
        print(f"\n场景执行异常：{type(exc).__name__}: {exc}")
        out = config.DATA_DIR / "scenario-timeline.json"
        out.write_text(json.dumps({"base_url": BASE_URL, "timeline": TIMELINE,
                                    "assertions": ASSERTIONS, "fatal": str(exc)},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写出部分时间线：{out}")
        return 2

    report = {
        "base_url": BASE_URL,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "time_compression": "1 real second represents 1 logical minute (60x compressed)",
        "summary": {
            "S1_serial_total_logical_min": round(s1["serial_total_s"] / SCALE_SECONDS_PER_LOGICAL_MINUTE, 2),
            "S2_parallel_total_logical_min": round(s2["parallel_total_s"] / SCALE_SECONDS_PER_LOGICAL_MINUTE, 2),
            "S3A": s3a, "S3B": s3b, "R1": {"permit_id": race["permit_id"], "results": race["results"]},
            "RV1": rv1, "RV2": rv2, "RV3": rv3,
            "P1": dl,
        },
        "timeline": TIMELINE,
        "assertions": ASSERTIONS,
        "all_passed": all(a["ok"] for a in ASSERTIONS),
    }
    out = config.DATA_DIR / "scenario-timeline.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    passed = sum(1 for a in ASSERTIONS if a["ok"])
    print(f"\n=== 场景断言 {passed}/{len(ASSERTIONS)} 通过；时间线已写入 {out} ===")
    for a in ASSERTIONS:
        if not a["ok"]:
            print("  未通过：", a)
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

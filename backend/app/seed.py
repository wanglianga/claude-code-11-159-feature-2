"""演示数据：可一键切换身份的账号与覆盖全部业务状态的订单/校样/工单。

种子全部通过 workflow 正式事务函数产生，因此审计事件、待办、状态机与真实运行一致；
幂等：users 表非空时直接跳过。
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from . import config
from .db import connect, init_db, query_one
from .pngutil import make_proof_png
from .security import hash_password
from . import workflow

DEMO_PASSWORD = "demo1234"

USERS = [
    ("customer", "王晓明", "customer", None, "客户·王晓明（星辉科技）"),
    ("customer2", "李婉", "customer", None, "客户·李婉（蓝湾餐饮）"),
    ("service", "林客服", "service", None, "客服·林晓"),
    ("prepress", "陈印前", "prepress", None, "印前·陈默"),
    ("workshop", "赵机长", "workshop", "WS-01", "车间·赵机长（一号机台）"),
    ("workshop2", "孙岗", "workshop", "WS-02", "车间·孙岗（二号机台）"),
]

PAPERS = {
    "coated": "铜版纸 157g",
    "matte": "哑粉纸 128g",
    "offset": "双胶纸 100g",
    "special": "特种纸 250g",
}


def future_date(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def _png_bytes(filename: str, **kwargs: Any) -> bytes:
    tmp_dir = config.DATA_DIR / "_seed_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    path = tmp_dir / filename
    return make_proof_png(path, **kwargs)


def _txt_bytes(title: str, rows: list[str]) -> bytes:
    body = [title, "=" * 48, ""] + rows + ["", "本清单为受控附件，字节与 SHA-256 由系统记录。"]
    return "\n".join(body).encode("utf-8")


def seed_demo_data(conn=None) -> bool:
    own_conn = conn is None
    if own_conn:
        init_db()
        conn = connect()
    try:
        if query_one(conn, "SELECT COUNT(*) AS c FROM users")["c"] > 0:
            return False

        for username, display, role, station, _label in USERS:
            salt, ph = hash_password(DEMO_PASSWORD)
            conn.execute(
                "INSERT INTO users (username, password_salt, password_hash, display_name, role, station, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, datetime('now'))",
                (username, salt, ph, display, role, station),
            )
        users = {u: query_one(conn, "SELECT * FROM users WHERE username=?", (u,)) for u in
                 ["customer", "customer2", "service", "prepress", "workshop", "workshop2"]}
        cust = users["customer"]
        cust2 = users["customer2"]
        svc = users["service"]
        pp = users["prepress"]
        ws = users["workshop"]

        def make_order(customer, *, title, paper, size_label, size_mm, sides, qty, days, notes=""):
            return workflow.create_order(conn, customer, {
                "title": title, "paper": paper, "size_label": size_label, "size_mm": size_mm,
                "sides": sides, "quantity": qty, "delivery_date": future_date(days), "notes": notes,
            })

        def quote(order_id, lines, days=7, note=""):
            return workflow.create_initial_quote(conn, svc, order_id, lines, note, days)

        def accept(quote_id, customer=cust):
            return workflow.accept_quote(conn, customer, quote_id)

        def png_for(order_no: str, title: str, version_label: str, spec_lines, accent, revision=""):
            return _png_bytes(f"{order_no}-{version_label.replace(' ', '')}.png", order_no=order_no,
                               title=title[:24], spec_lines=spec_lines, version_label=version_label,
                               accent=accent, revision_note=revision)

        def atts(package_name: str, extra: list[tuple[str, bytes, str]] | None = None):
            base = [
                ("附件清单.txt", _txt_bytes(f"{package_name} 附件清单", [
                    "- 主校样 PNG：浏览器可预览", "- 印刷参数说明.txt：纸张/色彩/后工要求",
                    "- 所有文件记录真实字节数与 SHA-256",
                ]), "text/plain"),
                ("印刷参数说明.txt", _txt_bytes("印刷参数说明", [
                    "色彩模式：CMYK", "出血：3mm", "分辨率：300dpi", "后工：覆膜 / 裁切",
                ]), "text/plain"),
            ]
            if extra:
                base.extend(extra)
            return [{"filename": n, "bytes": b, "mime": m} for n, b, m in base]

        def full_approve(proof, customer, *, view=True, c_note="客户确认规格与校样无误，同意开机",
                         i_note="内审通过：尺寸、色彩、文字核对无误"):
            pid = proof["id"]
            workflow.send_to_customer(conn, pp, pid)
            if view:
                workflow.mark_proof_viewed(conn, customer, pid)
            p = workflow.decide_review(conn, pp, proof["tasks"]["internal"]["id"], "approve", i_note)
            ctask = p["tasks"]["customer"]
            p = workflow.decide_review(conn, customer, ctask["id"], "approve", c_note)
            return p

        # ---- ORD 1：年会海报，双审通过、许可已发、待车间领取（争领演示） ----
        o1 = make_order(cust, title="星辉科技 2026 年会海报", paper=PAPERS["coated"], size_label="A3",
                        size_mm="297x420mm", sides="double", qty=500, days=14, notes="双面印刷，覆哑膜")
        q1 = quote(o1["id"], [{"name": "铜版纸157g A3双面印刷", "amount_fen": 68000},
                              {"name": "覆哑膜+裁切", "amount_fen": 42000},
                              {"name": "设计校对与打样", "amount_fen": 20000}])
        accept(q1["id"])
        png1 = png_for(o1["order_no"], "ANNUAL GALA POSTER", "V1 - FINAL PROOF",
                       ["A3 297X420MM", "DOUBLE SIDE", "QTY 500", "COATED 157G", "MATTE LAMINATION"],
                       (37, 99, 235))
        p1 = workflow.upload_proof(conn, pp, order_id=o1["id"], proof_bytes=png1,
                                   proof_name="年会海报-校样-v1.png", proof_mime="image/png",
                                   attachments=atts("年会海报"), note="首版校样，请双方审阅",
                                   idem_key=None, idem_fingerprint="")
        full_approve(p1, cust)

        # ---- ORD 2：产品宣传单，已被一号机台领取开工 ----
        o2 = make_order(cust, title="星辉产品宣传单（春季款）", paper=PAPERS["matte"], size_label="A4",
                        size_mm="210x297mm", sides="double", qty=2000, days=10)
        q2 = quote(o2["id"], [{"name": "哑粉纸128g A4双面 2000份", "amount_fen": 96000},
                              {"name": "折页+裁切", "amount_fen": 24000}])
        accept(q2["id"])
        png2 = png_for(o2["order_no"], "PRODUCT FLYER", "V1 - PROOF",
                       ["A4 210X297MM", "DOUBLE SIDE", "QTY 2000", "MATTE 128G"],
                       (5, 150, 105))
        p2 = workflow.upload_proof(conn, pp, order_id=o2["id"], proof_bytes=png2,
                                   proof_name="春季宣传单-v1.png", proof_mime="image/png",
                                   attachments=atts("春季宣传单"), idem_key=None, idem_fingerprint="")
        full_approve(p2, cust)
        pm2 = workflow.list_claimable_permits(conn)
        permit2 = next(pm for pm in pm2 if pm["order_id"] == o2["id"])
        workflow.claim_permit(conn, ws, permit2["id"], "WS-01")

        # ---- ORD 3：展会易拉宝，内审已过、客户已查看但未批准（待客户明确批准） ----
        o3 = make_order(cust, title="蓝湾餐饮 展会易拉宝", paper="PP 合成纸", size_label="80x200cm",
                        size_mm="800x2000mm", sides="single", qty=50, days=20)
        q3 = quote(o3["id"], [{"name": "PP合成纸易拉宝画面", "amount_fen": 15000},
                              {"name": "铝合金支架", "amount_fen": 25000}])
        accept(q3["id"])
        png3 = png_for(o3["order_no"], "ROLL-UP BANNER", "V1 - PROOF",
                       ["800X2000MM", "SINGLE SIDE", "QTY 50", "PP SYNTHETIC"],
                       (217, 119, 6))
        p3 = workflow.upload_proof(conn, pp, order_id=o3["id"], proof_bytes=png3,
                                  proof_name="易拉宝校样.png", proof_mime="image/png",
                                  attachments=atts("易拉宝"), idem_key=None, idem_fingerprint="")
        workflow.send_to_customer(conn, pp, p3["id"])
        workflow.mark_proof_viewed(conn, cust, p3["id"])
        workflow.decide_review(conn, pp, p3["tasks"]["internal"]["id"], "approve", "内审通过，大幅面色彩正常")

        # ---- ORD 4：名片，报价开放待客户接受（含多行报价） ----
        o4 = make_order(cust, title="王晓明 商务名片（双面特种纸）", paper=PAPERS["special"],
                        size_label="90x54mm", size_mm="90x54mm", sides="double", qty=1000, days=5)
        quote(o4["id"], [{"name": "特种纸250g名片 1000张", "amount_fen": 32000},
                         {"name": "双面彩色印刷", "amount_fen": 48000},
                         {"name": "圆角+烫银", "amount_fen": 12000}], days=7, note="烫银工艺需另确认版面")

        # ---- ORD 5：报价已过期（客户接受时会被拒，客服可重新报价） ----
        o5 = make_order(cust, title="年会手提袋", paper="白卡纸 300g", size_label="250x350x100mm",
                        size_mm="250x350x100mm", sides="single", qty=300, days=12)
        q5 = quote(o5["id"], [{"name": "白卡纸手提袋 300个", "amount_fen": 180000},
                               {"name": "棉绳提手+覆膜", "amount_fen": 36000}], days=1)
        # 把有效期回溯到过去，模拟“报价已过期”（接受时会被业务规则拒绝）
        conn.execute("UPDATE quotes SET valid_until='2020-01-01T00:00:00.000Z' WHERE id=?", (q5["id"],))

        # ---- ORD 6：并行送审遇错字换稿：v1 客户已批准后被新稿取代而失效，v2 待客户审 ----
        o6 = make_order(cust, title="产品手册（含联系信息）", paper=PAPERS["offset"], size_label="A4",
                        size_mm="210x297mm", sides="double", qty=800, days=15)
        q6 = quote(o6["id"], [{"name": "双胶纸100g 手册内页", "amount_fen": 120000},
                               {"name": "封面铜版纸+骑马钉", "amount_fen": 45000}])
        accept(q6["id"])
        png6a = png_for(o6["order_no"], "PRODUCT MANUAL", "V1",
                        ["A4 210X297MM", "DOUBLE SIDE", "QTY 800", "OFFSET 100G"],
                        (124, 58, 237))
        p6a = workflow.upload_proof(conn, pp, order_id=o6["id"], proof_bytes=png6a,
                                    proof_name="产品手册校样.png", proof_mime="image/png",
                                    attachments=atts("产品手册"), idem_key=None, idem_fingerprint="")
        workflow.send_to_customer(conn, pp, p6a["id"])
        workflow.mark_proof_viewed(conn, cust, p6a["id"])
        workflow.decide_review(conn, cust, p6a["tasks"]["customer"]["id"], "approve", "整体可以，先确认一下")
        workflow.decide_review(conn, pp, p6a["tasks"]["internal"]["id"], "reject",
                               "第2页联系电话发现错字（号码少一位），必须更正后重新出稿")
        png6b = png_for(o6["order_no"], "PRODUCT MANUAL", "V2 - TYPO FIXED",
                        ["A4 210X297MM", "DOUBLE SIDE", "QTY 800", "PHONE CORRECTED"],
                        (220, 38, 38), revision="REVISED: PHONE NUMBER FIXED")
        p6b = workflow.upload_proof(conn, pp, order_id=o6["id"], proof_bytes=png6b,
                                    proof_name="产品手册校样.png", proof_mime="image/png",
                                    attachments=atts("产品手册"), note="同名文件但字节与身份均为新版",
                                    idem_key=None, idem_fingerprint="")
        workflow.decide_review(conn, pp, p6b["tasks"]["internal"]["id"], "approve", "错字已更正，内审通过")
        workflow.send_to_customer(conn, pp, p6b["id"])

        # ---- ORD 7：已开工 + 客户提交变更申请（加印），等待客服变更报价 ----
        o7 = make_order(cust, title="展会邀请函", paper=PAPERS["coated"], size_label="A5",
                        size_mm="148x210mm", sides="double", qty=1000, days=8)
        q7 = quote(o7["id"], [{"name": "铜版纸157g A5双面 1000份", "amount_fen": 45000}])
        accept(q7["id"])
        png7 = png_for(o7["order_no"], "INVITATION CARD", "V1",
                       ["A5 148X210MM", "DOUBLE SIDE", "QTY 1000"], (13, 148, 136))
        p7 = workflow.upload_proof(conn, pp, order_id=o7["id"], proof_bytes=png7,
                                   proof_name="邀请函-v1.png", proof_mime="image/png",
                                   attachments=atts("邀请函"), idem_key=None, idem_fingerprint="")
        full_approve(p7, cust)
        pm7 = next(pm for pm in workflow.list_claimable_permits(conn) if pm["order_id"] == o7["id"])
        workflow.claim_permit(conn, ws, pm7["id"], "WS-01")
        workflow.create_change_request(conn, cust, o7["id"],
                                       reason="展会反响好，希望加印到 1500 份，交付日期可否提前两天",
                                       new_spec={"paper": PAPERS["coated"], "size_label": "A5",
                                                "size_mm": "148x210mm", "sides": "double",
                                                "quantity": 1500, "delivery_date": future_date(6),
                                                "notes": "加印 1500 份"})

        # ---- ORD 8：客户申请取消、客服已受理（已取消订单） ----
        o8 = make_order(cust, title="旧版台历（已取消）", paper="铜版纸 200g", size_label="A5 台历",
                        size_mm="148x210mm", sides="double", qty=200, days=30)
        cr8 = workflow.create_cancel_request(conn, cust, o8["id"], reason="市场计划调整，本期台历暂停")
        workflow.handle_cancel_request(conn, svc, cr8["id"], "approved", "同意取消，尚未安排生产")

        # ---- ORD 9：新需求待客服报价（无报价行） ----
        make_order(cust, title="门店玻璃门贴", paper="透明车贴", size_label="60x90cm",
                   size_mm="600x900mm", sides="single", qty=8, days=7, notes="需户外耐候")

        # ---- ORD 10：取消申请待客服受理 ----
        o10 = make_order(cust, title="新品发布 KV 展板", paper="相纸 260g", size_label="A1",
                         size_mm="594x841mm", sides="single", qty=6, days=9)
        workflow.create_cancel_request(conn, cust, o10["id"], reason="发布会延期，展板需求暂时取消")

        # ---- ORD 11：刚上传校样，内审待办理（未送客户） ----
        o11 = make_order(cust, title="咖啡品牌杯套", paper="牛卡纸 300g", size_label="展开 280x60mm",
                         size_mm="280x60mm", sides="single", qty=5000, days=10)
        q11 = quote(o11["id"], [{"name": "牛卡杯套 5000个", "amount_fen": 88000}])
        accept(q11["id"])
        png11 = png_for(o11["order_no"], "COFFEE CUP SLEEVE", "V1",
                        ["280X60MM", "SINGLE SIDE", "QTY 5000", "KRAFT 300G"], (146, 64, 14))
        workflow.upload_proof(conn, pp, order_id=o11["id"], proof_bytes=png11,
                              proof_name="杯套校样-v1.png", proof_mime="image/png",
                              attachments=atts("杯套"), idem_key=None, idem_fingerprint="")

        # ---- ORD 12：内审已通过、尚未送客户（串行路径停在送审前） ----
        o12 = make_order(cust, title="会员优惠券", paper="铜版纸 200g", size_label="90x54mm",
                         size_mm="90x54mm", sides="double", qty=3000, days=6)
        q12 = quote(o12["id"], [{"name": "优惠券 3000张 双面", "amount_fen": 54000}])
        accept(q12["id"])
        png12 = png_for(o12["order_no"], "MEMBER COUPON", "V1",
                         ["90X54MM", "DOUBLE SIDE", "QTY 3000"], (22, 163, 174))
        p12 = workflow.upload_proof(conn, pp, order_id=o12["id"], proof_bytes=png12,
                                    proof_name="会员优惠券-v1.png", proof_mime="image/png",
                                    attachments=atts("优惠券"), idem_key=None, idem_fingerprint="")
        workflow.decide_review(conn, pp, p12["tasks"]["internal"]["id"], "approve", "内审通过，等待送客户")

        # ---- ORD 13：开工后变更已接受 → 旧工单停工、新规格待出新稿（停工/变更办理演示） ----
        o13 = make_order(cust, title="年度报告画册", paper=PAPERS["coated"], size_label="A4",
                         size_mm="210x297mm", sides="double", qty=300, days=18)
        q13 = quote(o13["id"], [{"name": "画册 300本（48P）", "amount_fen": 240000},
                                 {"name": "锁线胶装", "amount_fen": 60000}])
        accept(q13["id"])
        png13 = png_for(o13["order_no"], "ANNUAL REPORT", "V1",
                        ["A4 210X297MM", "DOUBLE SIDE", "QTY 300", "48 PAGES"], (30, 64, 175))
        p13 = workflow.upload_proof(conn, pp, order_id=o13["id"], proof_bytes=png13,
                                    proof_name="年报画册-v1.png", proof_mime="image/png",
                                    attachments=atts("年报画册"), idem_key=None, idem_fingerprint="")
        full_approve(p13, cust)
        pm13 = next(pm for pm in workflow.list_claimable_permits(conn) if pm["order_id"] == o13["id"])
        workflow.claim_permit(conn, ws, pm13["id"], "WS-02")
        cr13 = workflow.create_change_request(conn, cust, o13["id"],
                                              reason="董事会要求加印至 800 本并增加附录页",
                                              new_spec={"paper": "铜版纸 200g", "size_label": "A4",
                                                        "size_mm": "210x297mm", "sides": "double",
                                                        "quantity": 800, "delivery_date": future_date(22),
                                                        "notes": "加印 800 本，增加附录"})
        cq13 = workflow.quote_change_request(conn, svc, cr13["id"],
                                             [{"name": "加印至800本差价", "amount_fen": 180000},
                                              {"name": "附录页印制", "amount_fen": 24000}],
                                             "变更报价", 7)
        workflow.accept_quote(conn, cust, cq13["quote"]["id"])

        # ---- ORD 201：客户二自己的订单（用于跨客户下载权限验证），许可待领取 ----
        o201 = make_order(cust2, title="蓝湾餐饮 菜单折页", paper=PAPERS["matte"], size_label="A4",
                          size_mm="210x297mm", sides="double", qty=500, days=12)
        q201 = quote(o201["id"], [{"name": "菜单折页 500份", "amount_fen": 62000}])
        # quote() 用的是全局 svc，accept 默认 cust；这里需要以 cust2 接受
        workflow.accept_quote(conn, cust2, q201["id"])
        png201 = png_for(o201["order_no"], "RESTAURANT MENU", "V1",
                         ["A4 210X297MM", "DOUBLE SIDE", "QTY 500", "MATTE 128G"], (190, 24, 93))
        p201 = workflow.upload_proof(conn, pp, order_id=o201["id"], proof_bytes=png201,
                                    proof_name="蓝湾菜单-v1.png", proof_mime="image/png",
                                    attachments=atts("菜单"), idem_key=None, idem_fingerprint="")
        full_approve(p201, cust2, c_note="菜单内容确认")

        # ---- 开工后变更专题演示（两路线 / 回执丢失 / 撤回 / 拒费用 / 旧品处置 / 新稿再签） ----
        from . import seed_revisions
        seed_revisions.seed_revision_scenarios(conn, users)

        return True
    finally:
        if own_conn:
            conn.close()


if __name__ == "__main__":
    init_db()
    created = seed_demo_data()
    print("seed done, created =", created, "db =", config.DB_PATH)

"""文件真实字节、预览/下载与跨角色下载权限测试。"""
from __future__ import annotations

from tests.helpers import auth


def _first_customer_proof_file(client, tokens, order_id: int) -> int:
    detail = client.get(f"/api/orders/{order_id}", headers=auth(tokens["customer"])).json()
    return detail["proofs"][0]["main_file"]["id"]


def test_customer_can_download_own_file_and_preview_png(client, tokens):
    listing = client.get("/api/orders", headers=auth(tokens["customer"])).json()["orders"]
    ord1 = next(o for o in listing if o["order_no"] == "ORD-000001")
    fid = _first_customer_proof_file(client, tokens, ord1["id"])

    r = client.get(f"/api/files/{fid}/content", headers=auth(tokens["customer"]))
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"  # 真实 PNG 字节
    assert r.headers["x-content-sha256"]

    # 预览内联
    r2 = client.get(f"/api/files/{fid}/content?inline=1", headers=auth(tokens["customer"]))
    assert "inline" in r2.headers["content-disposition"]
    # 下载带附件名（RFC5987 编码中文文件名）
    r3 = client.get(f"/api/files/{fid}/content?download=1", headers=auth(tokens["customer"]))
    assert r3.status_code == 200 and "attachment" in r3.headers["content-disposition"]
    assert "filename*=UTF-8''" in r3.headers["content-disposition"]


def test_query_token_allows_img_tag_style_access(client, tokens):
    listing = client.get("/api/orders", headers=auth(tokens["customer"])).json()["orders"]
    ord1 = next(o for o in listing if o["order_no"] == "ORD-000001")
    fid = _first_customer_proof_file(client, tokens, ord1["id"])
    tok = tokens["customer"]
    r = client.get(f"/api/files/{fid}/content?access_token={tok}")
    assert r.status_code == 200 and r.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_cross_customer_download_forbidden_and_anonymous_unauthorized(client, tokens):
    listing = client.get("/api/orders", headers=auth(tokens["customer"])).json()["orders"]
    ord1 = next(o for o in listing if o["order_no"] == "ORD-000001")
    fid = _first_customer_proof_file(client, tokens, ord1["id"])

    # 客户二访问客户一的文件 → 403（下载权限绕过被拒）
    r = client.get(f"/api/files/{fid}/content", headers=auth(tokens["customer2"]))
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"
    # 带客户二的 query token 同样被拒
    r = client.get(f"/api/files/{fid}/content?access_token={tokens['customer2']}")
    assert r.status_code == 403
    # 匿名 → 401
    r = client.get(f"/api/files/{fid}/content")
    assert r.status_code == 401
    # 伪造令牌 → 401
    r = client.get(f"/api/files/{fid}/content?access_token=not-a-valid-token")
    assert r.status_code == 401
    # 不存在的文件
    r = client.get("/api/files/999999/content", headers=auth(tokens["workshop"]))
    assert r.status_code == 404


def test_staff_roles_can_access_production_files(client, tokens):
    listing = client.get("/api/orders", headers=auth(tokens["customer"])).json()["orders"]
    ord1 = next(o for o in listing if o["order_no"] == "ORD-000001")
    fid = _first_customer_proof_file(client, tokens, ord1["id"])
    for role in ("service", "prepress", "workshop"):
        r = client.get(f"/api/files/{fid}/content", headers=auth(tokens[role]))
        assert r.status_code == 200, role


def test_customer2_can_access_own_order_file(client, tokens):
    listing = client.get("/api/orders", headers=auth(tokens["customer2"])).json()["orders"]
    assert len(listing) >= 1
    o = listing[0]
    detail = client.get(f"/api/orders/{o['id']}", headers=auth(tokens["customer2"])).json()
    fid = detail["proofs"][0]["main_file"]["id"]
    r = client.get(f"/api/files/{fid}/content", headers=auth(tokens["customer2"]))
    assert r.status_code == 200

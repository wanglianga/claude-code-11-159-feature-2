"""受控文件下载/预览：真实字节、服务端路径、按订单归属做下载权限校验。

- 认证支持 Authorization: Bearer 与 ?access_token=（<img> 无法带请求头）。
- 客户只能访问自己订单下的文件；客服/印前/车间为生产协作角色可访问。
- 磁盘路径只由服务端 storage_key 解析并限定在受控附件目录内。
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from ..deps import current_user_query_token, get_db
from ..db import query_one
from ..errors import ApiError, forbidden
from ..storage import resolve_path

router = APIRouter(prefix="/api/files", tags=["files"])


@router.get("/{file_id}/content")
def file_content(file_id: int, download: str | None = None, inline: str | None = None,
                 user: dict = Depends(current_user_query_token), conn=Depends(get_db)):
    f = query_one(conn, "SELECT * FROM files WHERE id=?", (file_id,))
    if not f:
        raise ApiError(404, "FILE_NOT_FOUND", "文件不存在")

    if user["role"] == "customer":
        order = query_one(conn, "SELECT customer_id FROM orders WHERE id=?", (f["order_id"],))
        if not order or order["customer_id"] != user["id"]:
            # 不暴露文件是否存在：统一 403
            raise forbidden("无权下载该文件：它不属于您的订单")

    path = resolve_path(f["storage_key"])
    if path is None or not path.exists():
        raise ApiError(409, "FILE_MISSING", "受控附件目录中缺少该文件字节")

    is_download = (download or "") == "1" or (download or "").lower() == "true"
    disposition = "attachment" if is_download else "inline"
    filename_star = "UTF-8''" + quote(f["original_name"])
    headers = {
        "Content-Disposition": f"{disposition}; filename=\"file-{f['id']}\"; filename*={filename_star}",
        "X-Content-SHA256": f["sha256"],
        "Cache-Control": "private, no-store",
    }
    return FileResponse(str(path), media_type=f["mime"] or "application/octet-stream", headers=headers)

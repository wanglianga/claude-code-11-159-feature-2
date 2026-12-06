"""统一的业务错误：携带 HTTP 状态码与机器可读 code。"""
from __future__ import annotations


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str, extra: dict | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra or {}


def not_found(message: str = "资源不存在") -> ApiError:
    return ApiError(404, "NOT_FOUND", message)


def conflict(code: str, message: str, extra: dict | None = None) -> ApiError:
    return ApiError(409, code, message, extra)


def forbidden(message: str = "无权执行该操作") -> ApiError:
    return ApiError(403, "FORBIDDEN", message)


def bad_request(code: str, message: str, extra: dict | None = None) -> ApiError:
    return ApiError(400, code, message, extra)

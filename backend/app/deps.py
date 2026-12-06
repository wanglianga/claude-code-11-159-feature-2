"""FastAPI 认证依赖：Bearer 令牌（文件接口额外支持 query token 供 <img> 使用）。"""
from __future__ import annotations

import sqlite3

from fastapi import Depends, Header, Query

from .db import connect, query_one
from .errors import ApiError
from .security import parse_token


def get_db() -> sqlite3.Connection:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def _user_from_token(conn: sqlite3.Connection, token: str | None) -> dict:
    if not token:
        raise ApiError(401, "UNAUTHORIZED", "未登录或登录已失效")
    payload = parse_token(token)
    if not payload:
        raise ApiError(401, "UNAUTHORIZED", "登录令牌无效或已过期")
    user = query_one(conn, "SELECT * FROM users WHERE id=?", (payload.get("uid"),))
    if not user:
        raise ApiError(401, "UNAUTHORIZED", "账号不存在或已停用")
    return user


def current_user(
    authorization: str | None = Header(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
    return _user_from_token(conn, token)


def current_user_query_token(
    access_token: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    """文件路由专用：支持 ?access_token= 以便 <img src> 与直链下载。"""
    token = access_token
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
    return _user_from_token(conn, token)


def require_roles(*roles: str):
    def dep(user: dict = Depends(current_user)) -> dict:
        if user["role"] not in roles:
            raise ApiError(403, "ROLE_FORBIDDEN", f"该操作需要 {('/'.join(roles))} 角色权限")
        return user
    return dep

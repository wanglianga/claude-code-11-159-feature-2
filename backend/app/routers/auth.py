"""认证与当前用户、待办。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from ..deps import current_user, get_db
from ..db import query_one
from ..errors import ApiError
from ..security import issue_token, verify_password
from ..audit import todos_for_user
from ..schemas import LoginIn
from ..serializers import serialize_user

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login")
def login(body: LoginIn, conn=Depends(get_db)):
    user = query_one(conn, "SELECT * FROM users WHERE username=?", (body.username.strip(),))
    if not user or not verify_password(body.password, user["password_salt"], user["password_hash"]):
        raise ApiError(401, "BAD_CREDENTIALS", "用户名或密码错误")
    token = issue_token(user["id"], user["role"])
    return {"token": token, "user": serialize_user(user)}


@router.get("/me")
def me(user: dict = Depends(current_user)):
    return {"user": serialize_user(user)}


@router.get("/todos")
def my_todos(user: dict = Depends(current_user), conn=Depends(get_db)):
    return {"todos": todos_for_user(conn, user)}

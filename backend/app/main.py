"""FastAPI 应用入口。

本地开发：
    cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000
前端开发服务器（Vite 5173）通过 /api 代理到这里。
生产/Docker：先构建 frontend/dist，由本应用直接托管静态文件。
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import config
from .db import init_db
from .errors import ApiError
from .routers import auth as auth_router
from .routers import files as files_router
from .routers import orders as orders_router
from .routers import proofs as proofs_router
from .routers import revisions as revisions_router
from .routers import workshop as workshop_router
from .seed import seed_demo_data


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if os.getenv("PRINT_DISABLE_SEED") != "1":
        seed_demo_data()
    yield


app = FastAPI(title="定制印刷业务平台", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 演示/内网工具；生产可由反向代理收敛
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Content-SHA256"],
)


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": exc.message, **exc.extra}},
    )


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={"error": {"code": "VALIDATION_ERROR", "message": "请求参数校验失败",
                            "details": jsonable_encoder(exc.errors())}},
    )


@app.get("/api/health")
def health():
    db_ok = Path(config.DB_PATH).exists()
    return {"ok": True, "service": "printshop", "db_initialized": db_ok,
            "data_dir": str(config.DATA_DIR), "frontend_dist": str(config.FRONTEND_DIST)}


app.include_router(auth_router.router)
app.include_router(orders_router.router)
app.include_router(proofs_router.router)
app.include_router(workshop_router.router)
app.include_router(revisions_router.router)
app.include_router(files_router.router)


# ---- 前端静态资源（生产/Docker 单端口交付） ----
if config.FRONTEND_DIST.exists():
    assets_dir = config.FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"error": {"code": "NOT_FOUND", "message": "API 路径不存在"}})
        candidate = config.FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(config.FRONTEND_DIST / "index.html"))

else:
    @app.get("/", include_in_schema=False)
    async def root_hint():
        return JSONResponse({
            "service": "printshop-api",
            "hint": "前端尚未构建；开发模式请运行 frontend 的 npm run dev（Vite 代理 /api）",
            "docs": "/docs",
            "health": "/api/health",
        })

"""全局配置：数据目录、受控附件目录、密钥。

所有路径均可通过环境变量覆盖；容器内由 docker-compose 注入
PRINT_DATA_DIR=/data 并挂载卷。
"""
from __future__ import annotations

import os
import secrets
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent

DATA_DIR = Path(os.getenv("PRINT_DATA_DIR", str(REPO_ROOT / "data")))
ATTACH_DIR = DATA_DIR / "attachments"
DB_PATH = DATA_DIR / "printshop.db"
SECRET_FILE = DATA_DIR / ".secret_key"

# 前端构建产物（Docker 镜像内 /app/frontend/dist；本地开发时可能不存在）
FRONTEND_DIST = Path(os.getenv("PRINT_FRONTEND_DIST", str(REPO_ROOT / "frontend" / "dist")))

TOKEN_TTL_HOURS = int(os.getenv("PRINT_TOKEN_TTL_HOURS", "72"))
MAX_UPLOAD_BYTES = int(os.getenv("PRINT_MAX_UPLOAD_BYTES", str(30 * 1024 * 1024)))
MAX_ATTACHMENT_BYTES = int(os.getenv("PRINT_MAX_ATTACHMENT_BYTES", str(20 * 1024 * 1024)))

DEFAULT_QUOTE_VALID_DAYS = 7

ROLES = ("customer", "service", "prepress", "workshop")
ROLE_LABELS = {
    "customer": "客户",
    "service": "客服",
    "prepress": "印前",
    "workshop": "车间",
}


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ATTACH_DIR.mkdir(parents=True, exist_ok=True)


def load_or_create_secret() -> str:
    """JWT 风格令牌的 HMAC 密钥持久化到数据目录，重启后旧令牌仍可验证。"""
    ensure_dirs()
    env_secret = os.getenv("PRINT_SECRET")
    if env_secret:
        return env_secret
    if SECRET_FILE.exists():
        return SECRET_FILE.read_text(encoding="utf-8").strip()
    secret = secrets.token_hex(32)
    SECRET_FILE.write_text(secret, encoding="utf-8")
    try:
        SECRET_FILE.chmod(0o600)
    except OSError:
        pass
    return secret


SECRET = load_or_create_secret()

"""受控附件存储：服务端生成存储键、SHA-256 摘要、完整性校验。

用户文件名只用于展示与 Content-Disposition，绝不参与磁盘路径拼接，
因此不存在路径穿越，也不能靠同名文件覆盖任何已有校样身份。
"""
from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path

from . import config


@dataclass(frozen=True)
class StoredFile:
    storage_key: str   # 相对于 ATTACH_DIR 的键
    abs_path: Path
    sha256: str
    size_bytes: int


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def save_bytes(data: bytes, original_name: str, mime: str) -> StoredFile:
    """把字节写入受控目录。路径按内容摘要分桶（内容寻址，天然去重）。"""
    config.ensure_dirs()
    digest = sha256_bytes(data)
    ext = Path(original_name).suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".pdf", ".txt", ".json", ".csv", ".zip", ".ai", ".psd"):
        ext = ".bin"
    bucket = digest[:2]
    rel_dir = Path(bucket)
    rel_key = rel_dir / f"{digest}{ext}"
    abs_path = config.ATTACH_DIR / rel_key
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    if not abs_path.exists():
        tmp = abs_path.with_suffix(abs_path.suffix + ".tmp")
        tmp.write_bytes(data)
        shutil.move(str(tmp), str(abs_path))
    return StoredFile(storage_key=rel_key.as_posix(), abs_path=abs_path, sha256=digest, size_bytes=len(data))


def resolve_path(storage_key: str) -> Path | None:
    """把存储键解析回受控目录内的绝对路径，并防止穿越。"""
    base = config.ATTACH_DIR.resolve()
    candidate = (base / storage_key).resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        return None
    return candidate


def verify_file_bytes(storage_key: str, expected_sha256: str, expected_size: int) -> tuple[bool, str | None]:
    """返回 (是否完整, 实际摘要)。缺失或字节被改均为 False。"""
    path = resolve_path(storage_key)
    if path is None or not path.exists() or not path.is_file():
        return False, None
    data = path.read_bytes()
    actual = sha256_bytes(data)
    if len(data) != expected_size or actual != expected_sha256:
        return False, actual
    return True, actual

"""v3.2 · 整库备份与安全恢复（顶层仅标准库 + 轻依赖 config）。

安全红线：
1. ``create_backup_zip`` 白名单之外的文件绝不打包，尤其**绝不打包 .env**；
   SQLite 数据库使用在线热备 ``Connection.backup()``，避免锁库复制损坏。
2. ``restore_backup_zip`` 严格校验每个 ZIP 成员（拒绝绝对路径、``..``、
   非法前缀、符号链接），恢复前无条件先生成 ``pre_restore_<ts>.zip`` 回滚快照。
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from .config import USER_DATA_ROOT

__all__ = [
    "BACKUP_ROOT",
    "BACKUP_ALLOWLIST",
    "create_backup_zip",
    "is_allowed_member",
    "restore_backup_zip",
]

#: 备份快照存放目录（用户可写区）。
BACKUP_ROOT = USER_DATA_ROOT / "data" / "backups"

#: 允许进入备份 / 允许被恢复的相对路径前缀（POSIX 形态）。
BACKUP_ALLOWLIST: tuple[str, ...] = (
    "data/lexipress.db",
    "data/index.json",
    "data/parsed/",
    "data/glossary.json",
    "data/known_words.txt",
    "data/dict_cache.json",
    "config/settings.yaml",
    "config/feeds.yaml",
)

_META_NAME = "backup_meta.json"


def _is_allowed(rel: str) -> bool:
    return any(rel == prefix.rstrip("/") or rel.startswith(prefix) for prefix in BACKUP_ALLOWLIST)


def is_allowed_member(name: str) -> bool:
    """校验 ZIP 成员名是否安全且在白名单内（彻底防 zip-slip）。"""

    raw = str(name or "")
    if not raw or raw.endswith("/"):
        return False
    normalized = raw.replace("\\", "/")
    if normalized.startswith("/") or normalized.startswith("~"):
        return False
    if len(normalized) > 1 and normalized[1] == ":":
        return False
    parts = PurePosixPath(normalized).parts
    if not parts or any(part in ("..", ".") for part in parts):
        return False
    if normalized == _META_NAME or normalized.startswith("./"):
        return False
    return _is_allowed(normalized)


def _candidate_files() -> list[tuple[str, Path]]:
    """按白名单收集实际存在的可写文件（只读程序资源不参与备份）。"""

    candidates: list[tuple[str, Path]] = []
    for prefix in BACKUP_ALLOWLIST:
        if prefix.endswith("/"):
            base = USER_DATA_ROOT / prefix
            if not base.is_dir():
                continue
            for path in sorted(base.rglob("*")):
                if path.is_file():
                    candidates.append((path.relative_to(USER_DATA_ROOT).as_posix(), path))
            continue
        path = USER_DATA_ROOT / prefix
        if path.is_file():
            candidates.append((prefix, path))
    return candidates


def _db_snapshot(source: Path, dest_dir: Path) -> Path | None:
    """SQLite 在线热备：复制到临时文件，绝不直接读被占用的 .db。"""

    if not source.is_file():
        return None
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / "lexipress.db"
    src: sqlite3.Connection | None = None
    dst: sqlite3.Connection | None = None
    try:
        src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
        dst = sqlite3.connect(target)
        src.backup(dst)
        return target
    except sqlite3.Error:
        return None
    finally:
        # Windows 下必须显式 close，否则临时 .db 仍被占用，ZipFile.write 会 WinError 32。
        if dst is not None:
            dst.close()
        if src is not None:
            src.close()


def create_backup_zip(dest_zip: Path | None = None) -> dict[str, Any]:
    """生成整库备份 ZIP；``.env`` / dist / output / logs 绝不入包。"""

    created_at = datetime.now().replace(microsecond=0).isoformat()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = Path(dest_zip) if dest_zip is not None else BACKUP_ROOT / f"backup_{stamp}.zip"
    dest.parent.mkdir(parents=True, exist_ok=True)

    entries = _candidate_files()
    manifest: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="lexipress_backup_") as tmp_name:
        tmp_dir = Path(tmp_name)
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rel, path in entries:
                if not is_allowed_member(rel):
                    continue
                try:
                    if rel == "data/lexipress.db":
                        snapshot = _db_snapshot(path, tmp_dir)
                        if snapshot is None:
                            continue
                        zf.write(snapshot, arcname=rel)
                        size = snapshot.stat().st_size
                    else:
                        zf.write(path, arcname=rel)
                        size = path.stat().st_size
                except OSError:
                    continue
                manifest.append({"path": rel, "bytes": size})
            meta = {
                "version": 1,
                "product": "LexiPress",
                "created_at": created_at,
                "file_count": len(manifest),
                "files": manifest,
                "excludes": [".env", "dist/", "output/", "logs/", "backups/"],
            }
            zf.writestr(_META_NAME, json.dumps(meta, ensure_ascii=False, indent=2))

    return {
        "ok": True,
        "path": str(dest),
        "created_at": created_at,
        "file_count": len(manifest),
        "files": [entry["path"] for entry in manifest],
        "size_bytes": dest.stat().st_size if dest.exists() else 0,
    }


def _validate_zip(zf: zipfile.ZipFile) -> list[tuple[str, zipfile.ZipInfo]]:
    """在写盘前一次性校验全部成员，任一可疑即整包拒绝。"""

    validated: list[tuple[str, zipfile.ZipInfo]] = []
    for info in zf.infolist():
        name = str(info.filename or "")
        mode = int(info.external_attr >> 16)
        if stat.S_ISLNK(mode):
            raise ValueError(f"备份包含符号链接，已拒绝：{name}")
        if name == _META_NAME:
            continue
        if not is_allowed_member(name):
            raise ValueError(f"备份包含非法或越界路径，已拒绝：{name}")
        validated.append((name.replace("\\", "/"), info))
    return validated


def restore_backup_zip(zip_path: Path) -> dict[str, Any]:
    """安全恢复备份：先留 ``pre_restore`` 快照，再原子替换白名单文件。"""

    source = Path(zip_path)
    if not source.is_file():
        raise ValueError("备份文件不存在")
    try:
        with zipfile.ZipFile(source, "r") as zf:
            members = _validate_zip(zf)
            payloads: list[tuple[str, bytes]] = [(name, zf.read(info)) for name, info in members]
    except zipfile.BadZipFile as exc:
        raise ValueError(f"备份包不是合法 ZIP：{exc}") from exc

    # 回滚快照必须先于任何写盘动作。
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    pre_restore = create_backup_zip(BACKUP_ROOT / f"pre_restore_{stamp}.zip")

    restored: list[str] = []
    for rel, data in payloads:
        target = USER_DATA_ROOT / rel
        if not _is_allowed(rel) or ".." in PurePosixPath(rel).parts:
            raise ValueError(f"拒绝恢复越界路径：{rel}")
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix="lexipress_restore_", dir=str(target.parent))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp_name, target)
        except BaseException:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        restored.append(rel)

    try:
        from .config import load_settings

        load_settings(reload=True)
    except Exception:  # noqa: BLE001 - 配置异常时仍返回恢复统计
        pass

    return {
        "ok": True,
        "restored": restored,
        "restored_count": len(restored),
        "pre_restore_path": pre_restore["path"],
        "source": str(source),
        "restored_at": datetime.now().replace(microsecond=0).isoformat(),
    }

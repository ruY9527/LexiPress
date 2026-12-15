"""v3.3.0 · 轻量只读版本更新检测（GitHub Releases API + 24 小时本地缓存）。

安全与构建纯净性红线：
1. 顶层仅导入 Python 标准库与 ``.config`` 轻依赖。
2. 仅发起只读 GET 请求，超时 3 秒，失败静默降级，绝不弹窗阻塞、绝不自动下载或覆盖文件。
3. 支持 ``fetcher`` 依赖注入与可配置缓存路径，单元测试 100% 离线可测。
"""

from __future__ import annotations

import json
import re
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .config import DATA_DIR, atomic_write_json

DEFAULT_REPO = "ruy9527/LexiPress"
UPDATE_CACHE_FILE = DATA_DIR / "update_check_cache.json"
CACHE_TTL_SEC = 24 * 3600
_SEMVER_RE = re.compile(r"v?(\d+)(?:\.(\d+))?(?:\.(\d+))?")

FetcherFn = Callable[[str, float], dict[str, Any]]


def parse_version_tuple(version: str) -> tuple[int, int, int]:
    """把语义化版本字符串（如 v3.3.0 / 3.4.1）归一为三元组。"""

    m = _SEMVER_RE.search(str(version or "").strip())
    if not m:
        return (0, 0, 0)
    return (int(m.group(1) or 0), int(m.group(2) or 0), int(m.group(3) or 0))


def is_newer_version(latest: str, current: str) -> bool:
    return parse_version_tuple(latest) > parse_version_tuple(current)


def _default_fetcher(url: str, timeout: float) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"LexiPress/{__version__}",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(65536).decode("utf-8", errors="replace")
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}


def check_for_updates(
    *,
    current_version: str = __version__,
    repo: str = DEFAULT_REPO,
    force: bool = False,
    cache_file: Path | None = None,
    ttl_sec: int = CACHE_TTL_SEC,
    timeout: float = 3.0,
    fetcher: FetcherFn | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """检查 GitHub Releases 最新版本（24h 缓存，失败静默，绝不自动下载）。"""

    now = float(time.time() if now_ts is None else now_ts)
    cpath = Path(cache_file) if cache_file is not None else UPDATE_CACHE_FILE

    if not force and cpath.is_file():
        try:
            cached = json.loads(cpath.read_text(encoding="utf-8"))
            checked_at = float(cached.get("checked_at") or 0.0)
            if isinstance(cached, dict) and (now - checked_at) < max(60, int(ttl_sec)):
                latest = str(cached.get("latest_version") or current_version)
                return {
                    "ok": True,
                    "cached": True,
                    "current_version": current_version,
                    "latest_version": latest,
                    "update_available": is_newer_version(latest, current_version),
                    "release_url": str(cached.get("release_url") or ""),
                    "release_notes_preview": str(cached.get("release_notes_preview") or ""),
                    "checked_at": checked_at,
                }
        except (OSError, ValueError, TypeError):
            pass

    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    fetch = fetcher or _default_fetcher
    try:
        payload = fetch(api_url, timeout)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "cached": False,
            "current_version": current_version,
            "latest_version": current_version,
            "update_available": False,
            "release_url": f"https://github.com/{repo}/releases",
            "release_notes_preview": "",
            "error": str(exc),
        }

    tag = str(payload.get("tag_name") or payload.get("name") or "").strip()
    latest_clean = tag.lstrip("vV") if tag else current_version
    release_url = str(payload.get("html_url") or f"https://github.com/{repo}/releases").strip()
    body = str(payload.get("body") or "").strip()
    preview = body[:240] + ("…" if len(body) > 240 else "")

    record = {
        "latest_version": latest_clean,
        "release_url": release_url,
        "release_notes_preview": preview,
        "checked_at": now,
    }
    try:
        atomic_write_json(cpath, record)
    except OSError:
        pass

    return {
        "ok": True,
        "cached": False,
        "current_version": current_version,
        "latest_version": latest_clean,
        "update_available": is_newer_version(latest_clean, current_version),
        "release_url": release_url,
        "release_notes_preview": preview,
        "checked_at": now,
    }

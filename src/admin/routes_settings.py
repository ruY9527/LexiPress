"""v3.3 · 系统设置、.env 脱敏配置、术语表、整库备份恢复与版本更新检测子路由。"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import yaml
from fastapi import APIRouter, Body, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .. import social_bridge as social
from ..builder import SiteBuilder
from ..config import (
    DATA_DIR,
    DICT_CACHE_FILE,
    DIST_DIR,
    OUTPUT_DIR,
    USER_DATA_ROOT,
    atomic_write_json,
    load_feeds,
    load_settings,
    save_feeds,
)
from ..harvester.base import LOG_BUS, log
from ..harvester.extractor import html_to_paragraphs, text_to_paragraphs
from ..harvester.pipeline import HarvesterPipeline, compute_score
from ..models import ArticleStatus, ParsedArticle, RawArticle, SourceConfig, SourceType
from ..parser import StudyParser, _locate_sentences, _populate_vocab_context
from ..runtime_paths import describe_runtime
from ..safepaths import TARGET_LABELS, TARGET_ORDER, UnsafePath, resolve_open_target
from ..storage import STATUS_LABELS, Storage
from ..taxonomy import (
    CATEGORY_BY_ID,
    CONTENT_TYPES,
    PRIMARY_CATEGORIES,
    TYPE_BY_ID,
    classify_article,
    normalize_tags,
)
from ..utils import count_words, iso_now, normalize_url, read_time_minutes, url_hash
from . import routes_api as _api
from .tasks import TaskConflict

router = APIRouter()

# ---------------------------------------------------------------------------
# v2.7 Phase 1 · 可视化 .env 配置（密钥永不明文回传）
# ---------------------------------------------------------------------------

ENV_ALLOWLIST: tuple[str, ...] = (
    "LLM_API_KEY",
    "LLM_BASE_URL",
    "LLM_MODEL",
    "DEEPL_API_KEY",
    "LEXIPRESS_WEBHOOK_URL",
    "ADMIN_HOST",
    "ADMIN_PORT",
)
ENV_SECRET_KEYS: tuple[str, ...] = ("LLM_API_KEY", "DEEPL_API_KEY", "LEXIPRESS_WEBHOOK_URL")
ENV_UNCHANGED = "__UNCHANGED__"


MASKED_TAIL = 4
MASKED_HEAD = 3


def mask_secret(value: str) -> str:
    """把密钥渲染成 ``sk-***1234`` 形态；短密钥整体打码，绝不回传明文。"""

    raw = str(value or "").strip()
    if not raw:
        return ""
    length = len(raw)
    if length <= MASKED_HEAD + MASKED_TAIL:
        return "*" * length
    return f"{raw[:MASKED_HEAD]}***{raw[-MASKED_TAIL:]}"


def read_env_values(path: Path | None = None) -> dict[str, str]:
    """解析 `.env` 中白名单键的原始值（不展开变量，保留写入顺序无关）。"""

    target = Path(path) if path is not None else _api.ENV_FILE
    values: dict[str, str] = {}
    if not target.exists():
        return values
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return values
    for line in text.splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#") or "=" not in raw:
            continue
        key, value = raw.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        if key not in ENV_ALLOWLIST:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def _effective_value(key: str, file_values: dict[str, str]) -> str:
    """进程环境变量优先（与 `load_settings` 的优先级一致），回退到 `.env` 文件值。"""

    env_value = os.getenv(key)
    if env_value is not None and str(env_value).strip():
        return str(env_value).strip()
    return str(file_values.get(key, ""))


def env_values_payload() -> dict[str, Any]:
    """构造脱敏后的白名单取值（密钥只暴露是否配置 / 掩码 / 长度）。"""

    file_values = read_env_values()
    try:
        settings = load_settings()
        fallbacks = {
            "LLM_BASE_URL": settings.llm.base_url,
            "LLM_MODEL": settings.llm.model,
            "ADMIN_HOST": settings.admin.host,
            "ADMIN_PORT": str(settings.admin.port),
        }
    except Exception:  # noqa: BLE001 - 配置异常时仍要能打开配置面板
        fallbacks = {}
    payload: dict[str, Any] = {}
    for key in ENV_ALLOWLIST:
        value = _effective_value(key, file_values)
        if key in ENV_SECRET_KEYS:
            payload[key] = {
                "configured": bool(value),
                "masked": mask_secret(value),
                "length": len(value),
                "source": "process" if os.getenv(key) else ("env_file" if key in file_values else "unset"),
            }
        else:
            payload[key] = value or str(fallbacks.get(key, ""))
    return payload


class EnvConfigRequest(BaseModel):
    """`PUT /api/system/env-config`：仅白名单键可写，未知字段直接 422。"""

    model_config = ConfigDict(extra="forbid")

    LLM_API_KEY: str | None = None
    LLM_BASE_URL: str | None = None
    LLM_MODEL: str | None = None
    DEEPL_API_KEY: str | None = None
    ADMIN_HOST: str | None = None
    ADMIN_PORT: str | int | None = None
    clear_llm_key: bool = False
    clear_deepl_key: bool = False


def _validate_env_update(key: str, value: str) -> str:
    """非密钥字段的轻量校验，非法值直接 422。"""

    if key == "ADMIN_PORT":
        try:
            port = int(str(value).strip())
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="ADMIN_PORT 必须是 1-65535 的整数") from exc
        if not 1 <= port <= 65535:
            raise HTTPException(status_code=422, detail="ADMIN_PORT 必须是 1-65535 的整数")
        return str(port)
    if key == "LLM_BASE_URL":
        url = str(value).strip()
        if not url:
            return ""
        if not url.startswith(("http://", "https://")):
            raise HTTPException(status_code=422, detail="LLM_BASE_URL 必须以 http:// 或 https:// 开头")
        return url
    if key == "ADMIN_HOST":
        host = str(value).strip()
        if host and " " in host:
            raise HTTPException(status_code=422, detail="ADMIN_HOST 不能包含空格")
        return host
    return str(value).strip()


def write_env_atomic(updates: dict[str, str], path: Path | None = None) -> Path:
    """原子写回 `.env`：只替换白名单键所在行，保留原有注释与其它行。"""

    target = Path(path) if path is not None else _api.ENV_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        existing = target.read_text(encoding="utf-8", errors="replace").splitlines() if target.exists() else []
    except OSError:
        existing = []

    remaining = dict(updates)
    lines: list[str] = []
    for line in existing:
        raw = line.strip()
        if raw and not raw.startswith("#") and "=" in raw:
            key = raw.split("=", 1)[0].strip()
            if key.startswith("export "):
                key = key[len("export ") :].strip()
            if key in remaining:
                lines.append(f"{key}={remaining.pop(key)}")
                continue
        lines.append(line)
    for key, value in remaining.items():
        lines.append(f"{key}={value}")

    text = "\n".join(lines).rstrip("\n") + "\n"
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)
    return target


def _apply_process_env(updates: dict[str, str]) -> None:
    """同步刷新当前进程环境变量，并清掉配置缓存让下一次解析立即生效。"""

    for key, value in updates.items():
        os.environ[key] = value
    try:
        load_settings(reload=True)
    except Exception:  # noqa: BLE001 - 配置非法时不阻断写盘结果
        pass


@router.get("/system/env-config")
async def get_env_config() -> dict[str, Any]:
    from .routes_system import _probe_ollama

    return _api.ok(
        {
            "env_exists": Path(_api.ENV_FILE).exists(),
            "values": env_values_payload(),
            "ollama": await _probe_ollama(),
        }
    )


@router.put("/system/env-config")
async def put_env_config(payload: EnvConfigRequest) -> dict[str, Any]:
    updates: dict[str, str] = {}

    for key in ENV_ALLOWLIST:
        if key in ENV_SECRET_KEYS:
            continue
        raw = getattr(payload, key)
        if raw is None:
            continue
        updates[key] = _validate_env_update(key, "" if raw is None else str(raw))

    # 密钥：空字符串 / "__UNCHANGED__" 一律保留原值，只有显式 clear_* 才清空
    for key, clear_flag in (("LLM_API_KEY", payload.clear_llm_key), ("DEEPL_API_KEY", payload.clear_deepl_key)):
        if clear_flag:
            updates[key] = ""
            continue
        raw = getattr(payload, key)
        if raw is None:
            continue
        value = str(raw).strip()
        if value in ("", ENV_UNCHANGED):
            continue
        updates[key] = value

    if not updates:
        return _api.ok(
            {"updated": [], "env_exists": Path(_api.ENV_FILE).exists(), "values": env_values_payload()},
            "没有需要保存的改动",
        )

    write_env_atomic(updates)
    _apply_process_env(updates)
    changed = [k for k in ENV_ALLOWLIST if k in updates]
    LOG_BUS.emit("INFO", f"已更新 .env 配置：{', '.join(changed)}", scope="config")
    return _api.ok(
        {"updated": changed, "env_exists": True, "values": env_values_payload()},
        f"已保存 {len(changed)} 项配置，密钥已脱敏存储",
    )


# ---------------------------------------------------------------------------
# v3.2 Phase 3 · 可视化系统设置 / 术语表 / 整库备份恢复
# ---------------------------------------------------------------------------

SETTINGS_EDITABLE_SECTIONS: tuple[str, ...] = (
    "site", "harvester", "llm", "tutor", "admin", "tts", "media", "creator_brand", "autopilot",
)


class SettingsPayload(BaseModel):
    """`PUT /api/settings`：仅白名单配置段可写，未知字段直接 422。"""

    model_config = ConfigDict(extra="forbid")
    sections: dict[str, dict[str, Any]] = Field(default_factory=dict)
    llm_api_key: str | None = None
    clear_llm_key: bool = False
    webhook_url: str | None = None
    clear_webhook_url: bool = False


class TestLLMRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    proxy: str = ""


@router.get("/settings")
async def get_settings_panel() -> dict[str, Any]:
    """返回可编辑配置 + 脱敏密钥状态；**绝不回显明文 LLM_API_KEY**。"""

    from ..config import SETTINGS_FILE

    raw: dict[str, Any] = {}
    try:
        loaded = yaml.safe_load(SETTINGS_FILE.read_text(encoding="utf-8")) or {} if SETTINGS_FILE.exists() else {}
        if isinstance(loaded, dict):
            raw = loaded
    except (OSError, yaml.YAMLError):
        raw = {}
    env_payload = env_values_payload()
    llm_state = env_payload.get("LLM_API_KEY") or {}
    webhook_state = env_payload.get("LEXIPRESS_WEBHOOK_URL") or {}
    settings = load_settings()
    brand = getattr(settings, "creator_brand", None)
    origin = (settings.site.public_origin or "").strip().rstrip("/")
    podcast_feed_url = f"{origin}{settings.base_url}/podcast.xml" if origin else f"{settings.base_url}/podcast.xml"
    return _api.ok(
        {
            "sections": {key: raw.get(key, {}) for key in SETTINGS_EDITABLE_SECTIONS},
            "llm_api_key_set": bool(llm_state.get("configured")),
            "llm_api_key_masked": str(llm_state.get("masked") or ""),
            "webhook_url_set": bool(webhook_state.get("configured")),
            "webhook_url_masked": str(webhook_state.get("masked") or ""),
            "podcast_feed_url": podcast_feed_url,
            "env": env_payload,
            "runtime_mode": describe_runtime().get("mode", "source"),
            "user_data_root": str(USER_DATA_ROOT),
            "tts_voices": settings.tts.voice_options(),
            "card_themes": ["apple-minimal", "editorial-paper", "dark-gold", "vocab-notes"],
            "overflow_modes": ["auto", "compact", "none"],
            "webhook_providers": ["generic", "feishu", "dingtalk", "wecom", "telegram"],
            "parsing_profiles": [
                {"id": "editorial", "label": "外刊深度精读（默认）"},
                {"id": "ielts_toefl", "label": "雅思 / 托福学术备考"},
                {"id": "kaoyan", "label": "考研英语精读"},
                {"id": "briefing", "label": "科技与商业快读简报"},
            ],
            "brand_defaults": {
                "brand_name": getattr(brand, "brand_name", "LexiPress"),
                "brand_subtitle": getattr(brand, "brand_subtitle", ""),
                "footer_note": getattr(brand, "footer_note", ""),
            },
        }
    )


@router.put("/settings")
async def put_settings_panel(payload: SettingsPayload) -> dict[str, Any]:
    """校验并原子写回 settings.yaml；新 Key 只写 `.env`，响应永不回传明文。"""

    from ..config import SETTINGS_FILE, atomic_write_text

    sections = payload.sections or {}
    unknown = set(sections) - set(SETTINGS_EDITABLE_SECTIONS)
    if unknown:
        raise HTTPException(status_code=422, detail=f"不支持的配置段：{', '.join(sorted(unknown))}")
    for key, value in sections.items():
        if not isinstance(value, dict):
            raise HTTPException(status_code=422, detail=f"{key} 配置段必须是对象")

    existing: dict[str, Any] = {}
    try:
        loaded = yaml.safe_load(SETTINGS_FILE.read_text(encoding="utf-8")) or {} if SETTINGS_FILE.exists() else {}
        if isinstance(loaded, dict):
            existing = loaded
    except (OSError, yaml.YAMLError):
        existing = {}
    for key, value in sections.items():
        existing[key] = value

    # 先验证新配置能被 load_settings 接受，再落盘，避免写坏配置导致后台无法启动。
    candidate = SETTINGS_FILE.with_suffix(".yaml.validate")
    tmp_text = yaml.safe_dump(existing, allow_unicode=True, sort_keys=False)
    candidate.write_text(tmp_text, encoding="utf-8")
    try:
        loaded = yaml.safe_load(tmp_text) or {}
        if not isinstance(loaded, dict):
            raise ValueError("配置根节点必须是对象")
    except (yaml.YAMLError, ValueError) as exc:
        candidate.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=f"配置内容无效：{exc}") from exc
    candidate.unlink(missing_ok=True)

    atomic_write_text(SETTINGS_FILE, tmp_text)

    key_updated = False
    if payload.clear_llm_key:
        write_env_atomic({"LLM_API_KEY": ""})
        os.environ["LLM_API_KEY"] = ""
        key_updated = True
    elif payload.llm_api_key and str(payload.llm_api_key).strip() not in ("", ENV_UNCHANGED):
        write_env_atomic({"LLM_API_KEY": str(payload.llm_api_key).strip()})
        os.environ["LLM_API_KEY"] = str(payload.llm_api_key).strip()
        key_updated = True

    webhook_updated = False
    if payload.clear_webhook_url:
        write_env_atomic({"LEXIPRESS_WEBHOOK_URL": ""})
        os.environ["LEXIPRESS_WEBHOOK_URL"] = ""
        webhook_updated = True
    elif payload.webhook_url and str(payload.webhook_url).strip() not in ("", ENV_UNCHANGED):
        from ..notifier import validate_webhook_url

        try:
            clean_wh = validate_webhook_url(str(payload.webhook_url).strip())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        write_env_atomic({"LEXIPRESS_WEBHOOK_URL": clean_wh})
        os.environ["LEXIPRESS_WEBHOOK_URL"] = clean_wh
        webhook_updated = True

    load_settings(reload=True)
    LOG_BUS.emit("INFO", f"已更新系统设置：{', '.join(sections) or '无配置段变更'}", scope="config")
    refreshed_env = env_values_payload()
    return _api.ok(
        {
            "updated": sorted(sections),
            "llm_api_key_updated": key_updated,
            "llm_api_key_masked": (refreshed_env.get("LLM_API_KEY") or {}).get("masked", ""),
            "webhook_url_updated": webhook_updated,
            "webhook_url_masked": (refreshed_env.get("LEXIPRESS_WEBHOOK_URL") or {}).get("masked", ""),
            "runtime_mode": describe_runtime().get("mode", "source"),
            "user_data_root": str(USER_DATA_ROOT),
        },
        "系统设置已保存并立即生效",
    )


@router.post("/settings/test-llm")
async def test_llm_connection(payload: TestLLMRequest) -> dict[str, Any]:
    """最小化连通性探测；仅返回延迟与结果，绝不回显密钥。"""

    settings = load_settings()
    base_url = str(payload.base_url or settings.llm.base_url).strip().rstrip("/")
    model = str(payload.model or settings.llm.model).strip()
    api_key = str(payload.api_key or "").strip()
    if api_key in ("", ENV_UNCHANGED):
        api_key = settings.llm.api_key
    if not api_key:
        raise HTTPException(status_code=422, detail="请填写 LLM_API_KEY 后再测试连通性")
    if not base_url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="Base URL 必须以 http:// 或 https:// 开头")

    started = time.perf_counter()
    try:
        import httpx

        proxy = str(payload.proxy or settings.harvester.proxy or "").strip() or None
        kwargs: dict[str, Any] = {"timeout": httpx.Timeout(15.0, connect=8.0)}
        if proxy:
            kwargs["proxy"] = proxy
        async with httpx.AsyncClient(**kwargs) as client:
            response = await client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 8},
            )
            response.raise_for_status()
            data = response.json()
        ok_flag = bool(isinstance(data, dict) and data.get("choices"))
        message = "连接正常" if ok_flag else "接口返回结构异常"
    except Exception as exc:  # noqa: BLE001 - 探测失败正常返回结构化结果
        ok_flag = False
        message = f"连接失败：{type(exc).__name__}"
    latency_ms = int((time.perf_counter() - started) * 1000)
    return _api.ok({"ok": ok_flag, "latency_ms": latency_ms, "message": message}, message)


class GlossaryPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = 1
    exact_terms: dict[str, str] = Field(default_factory=dict)
    post_zh_fixes: dict[str, str] = Field(default_factory=dict)


@router.get("/glossary")
async def get_glossary() -> dict[str, Any]:
    from ..glossary import load_glossary

    table = load_glossary()
    return _api.ok({**table, "user_path": str(USER_DATA_ROOT / "data" / "glossary.json")})


@router.put("/glossary")
async def put_glossary(payload: GlossaryPayload) -> dict[str, Any]:
    from ..glossary import save_user_glossary

    merged = save_user_glossary(payload.model_dump())
    LOG_BUS.emit("INFO", "已更新用户外刊术语表", scope="config")
    return _api.ok(merged, "术语表已保存")


@router.post("/system/backup")
async def system_backup() -> dict[str, Any]:
    from ..backup import create_backup_zip

    try:
        result = await asyncio.to_thread(create_backup_zip)
    except Exception as exc:  # noqa: BLE001
        return _api.fail(f"备份失败：{exc}")
    LOG_BUS.emit("INFO", f"整库备份完成：{result['path']}", scope="system")
    return _api.ok(result, "备份已生成")


@router.get("/system/backup/latest")
async def system_backup_latest(download: bool = Query(default=True)) -> FileResponse:
    """下载最近一份整库备份（严格限制在 backups 目录内）。"""

    from ..backup import BACKUP_ROOT

    candidates = sorted(
        [p for p in BACKUP_ROOT.glob("backup_*.zip") if p.is_file()],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        raise HTTPException(status_code=404, detail="还没有备份文件，请先点击「生成备份」")
    target = candidates[0].resolve()
    if not target.is_relative_to(BACKUP_ROOT.resolve()):
        raise HTTPException(status_code=403, detail="备份路径越界")
    return FileResponse(
        target,
        media_type="application/zip",
        filename=target.name if download else None,
    )


@router.post("/system/restore")
async def system_restore(file: UploadFile = File(...)) -> dict[str, Any]:
    from ..backup import BACKUP_ROOT, restore_backup_zip

    name = str(file.filename or "").lower()
    if not name.endswith(".zip"):
        raise HTTPException(status_code=422, detail="恢复包必须是 .zip 文件")
    content = await file.read(128 * 1024 * 1024 + 1)
    if len(content) > 128 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="恢复包不能超过 128MB")
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="restore_upload_", suffix=".zip", dir=str(BACKUP_ROOT))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
        result = await asyncio.to_thread(restore_backup_zip, Path(tmp_name))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        return _api.fail(f"恢复失败：{exc}")
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    LOG_BUS.emit("INFO", f"备份恢复完成：{result['restored_count']} 个文件", scope="system")
    return _api.ok(result, "恢复完成，已留存恢复前快照")





@router.get("/system/update-check")
async def system_update_check(force: bool = Query(default=False)) -> dict[str, Any]:
    """只读检查 GitHub Releases 最新版本（24 小时本地缓存，失败静默，绝不自动下载）。"""

    from ..updater import check_for_updates

    info = await asyncio.to_thread(check_for_updates, force=force)
    return _api.ok(info)

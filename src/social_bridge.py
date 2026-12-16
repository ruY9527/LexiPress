"""v3.0.0 · SocialDraftBridge：社媒草稿箱一键直达与多平台发布台账。

红线（plan/24 强制条款）：
1. **草稿只存不发**：本模块只调用「暂存离开 / 保存草稿」路径，永不触发「发布」。
2. **零 Cookie / 零 Token 窃取**：不读 Chrome Cookies 库、不克隆 Profile、不启用
   ``--remote-debugging-port``；只通过 Win32 UI 自动化复用用户已手动登录的标签页。
3. **构建纯净性**：顶层只依赖 Python 标准库 + ``.config``（轻量配置），
   Win32 / 子进程脚本调用全部惰性执行，``--build-only`` 路径零重依赖。
4. **路径安全**：素材包与截图路径严格限制在 ``output/creator/`` 内，拒绝 ``..``
   穿越与外部绝对路径。

模块组成：
- :func:`resolve_pack_dir` / :func:`resolve_shot_path`：路径白名单解析
- :class:`PublishingLedger`：manifest.json 与 ``data/publish_ledger.json`` 双写台账
- :func:`build_draft_payload` / :func:`build_copy_snippet`：平台合规文案适配
- :class:`CoordStore`：分辨率与按钮坐标（``data/draft_coords.json``）
- :class:`Win32DraftRunner`：复用工作区 ``publish_draft.py`` 的草稿执行器

所有外部副作用（子进程、鼠标键盘）都收敛在 :class:`Win32DraftRunner` 内，
且执行器可注入，因此单元测试可以 100% 离线跑通，绝不操作真实鼠标键盘。
"""

from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from .config import DATA_DIR, OUTPUT_DIR, ROOT_DIR, atomic_write_json

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

CREATOR_OUTPUT_DIR = OUTPUT_DIR / "creator"
LEDGER_FILE = DATA_DIR / "publish_ledger.json"
COORDS_FILE = DATA_DIR / "draft_coords.json"

#: 工作区已验证的草稿脚本（优先），以及同仓库 skills_list 副本（兜底）。
SCRIPT_RELATIVE = Path(".agents") / "skills" / "xhs-douyin-draft-publisher" / "scripts" / "publish_draft.py"
FALLBACK_SCRIPT_RELATIVE = (
    Path("skills_list") / "xhs-douyin-draft-publisher" / "scripts" / "publish_draft.py"
)
DRAFT_SCRIPT_ENV = "LEXIPRESS_DRAFT_SCRIPT"

PLATFORMS: tuple[str, ...] = ("xiaohongshu", "douyin", "ximalaya", "wechat")
STATUSES: tuple[str, ...] = ("pending", "draft_saved", "published", "skipped")

PLATFORM_LABELS: dict[str, str] = {
    "xiaohongshu": "小红书",
    "douyin": "抖音图文",
    "ximalaya": "喜马拉雅",
    "wechat": "公众号/知乎",
}

STATUS_LABELS: dict[str, str] = {
    "pending": "待发布",
    "draft_saved": "已存草稿",
    "published": "已发布",
    "skipped": "已跳过",
}

#: 单平台状态对象的字段顺序（写盘时保持稳定）。
PLATFORM_STATE_FIELDS: tuple[str, ...] = (
    "status",
    "updated_at",
    "draft_shots_dir",
    "post_url",
    "note",
    "last_error",
    "failed_step",
)

PLATFORM_ALIASES: dict[str, str] = {
    "xhs": "xiaohongshu",
    "xiaohongshu": "xiaohongshu",
    "redbook": "xiaohongshu",
    "douyin": "douyin",
    "dy": "douyin",
    "ximalaya": "ximalaya",
    "wechat": "wechat",
    "gzh": "wechat",
    "zhihu": "wechat",
}

#: 可自动存草稿的平台（UI 短名，与 publish_draft.py 的 --platform 取值一致）。
DRAFT_PLATFORMS: tuple[str, ...] = ("xhs", "douyin")

DRAFT_URLS: dict[str, str] = {
    "xhs": "https://creator.xiaohongshu.com/publish/publish?target=image",
    "douyin": "https://creator.douyin.com/creator-micro/content/post/image",
}

#: 窗口标题关键字：判定用户已打开并登录的创作者标签页。
WINDOW_KEYWORDS: dict[str, tuple[str, ...]] = {
    "xhs": ("小红书", "创作服务平台", "creator.xiaohongshu"),
    "douyin": ("抖音创作者", "抖音", "creator.douyin"),
}

WINDOW_HINTS: dict[str, str] = {
    "xhs": "创作服务平台",
    "douyin": "抖音创作者",
}

DRAFT_STEPS: tuple[str, ...] = ("nav", "upload", "title", "body", "tags", "save")

#: 平台硬上限（字符数）：XHS 标题 20 / 正文 1000，抖音标题 20 / 正文 1000。
TITLE_TARGET: dict[str, int] = {"xhs": 18, "douyin": 16}
TITLE_HARD_LIMIT = 20
XHS_BODY_TARGET = 940
XHS_TOTAL_LIMIT = 990
DOUYIN_BODY_TARGET = 900
DOUYIN_TOTAL_LIMIT = 990
MAX_IMAGES = 18
MAX_TAGS = 4
TAG_MAX_LEN = 12
DOUYIN_TAG_MAX_LEN = 10

IMAGE_SUFFIXES: tuple[str, ...] = (".png", ".jpg", ".jpeg", ".webp")
SHOT_SUFFIXES: tuple[str, ...] = (".png",)

#: 抖音标题需要剥掉的装饰符（plan/24 §1.3）。
DOUYIN_DECOR = "《》—【】｜|"

#: 标签信号词：命中即视为高信号（确定性打分，便于离线断言）。
TAG_HINT_WORDS: tuple[str, ...] = (
    "外刊",
    "英语",
    "精读",
    "学习",
    "听力",
    "阅读",
    "每日",
    "考研",
    "雅思",
    "托福",
    "口语",
    "翻译",
    "双语",
    "ai",
    "科技",
    "数学",
    "经济",
    "商业",
    "文化",
    "科普",
    "职场",
    "写作",
)

#: 平台合规文案的断行清理：结尾整段 `#标签` 行会被剥离（避免与 tags 重复计费）。
_TRAILING_TAG_LINES = re.compile(r"(?:\n[ \t]*[#＃][^\n]*)+[ \t]*\Z")
_MULTI_BLANK = re.compile(r"\n{3,}")
_WHITESPACE = re.compile(r"[ \t\u3000]+")
_HASHTAG_PREFIX = re.compile(r"^[#＃\s]+")
_ASCII_ONLY = re.compile(r"^[\x00-\x7f]+$")
_STEP_LINE = re.compile(r"\[(\d)/6\s+([a-z_]+)\]")

_TEXT_SUFFIXES: tuple[str, ...] = (".md", ".txt")
_MAX_SNIPPET_BYTES = 2 * 1024 * 1024


class SocialBridgeError(ValueError):
    """素材包 / 截图路径或台账参数不合法（调用方映射为 HTTP 422）。"""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    """本地时间 ISO 串（秒级），与素材包 manifest 的 ``generated_at`` 同格式。"""

    return datetime.now().replace(microsecond=0).isoformat()


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def canonical_platform(platform: str) -> str:
    """把 ``xhs`` / ``douyin`` / ``zhihu`` 等别名归一为 4 个标准平台 ID。"""

    key = _as_text(platform).strip().lower()
    if key not in PLATFORM_ALIASES:
        raise SocialBridgeError(
            f"未知平台 `{platform}`，只支持 {', '.join(PLATFORMS)}（别名：xhs / douyin）"
        )
    return PLATFORM_ALIASES[key]


def normalize_draft_platform(platform: str) -> str:
    """草稿执行平台只能是 ``xhs`` / ``douyin``。"""

    key = _as_text(platform).strip().lower()
    if key in ("xhs", "xiaohongshu", "redbook"):
        return "xhs"
    if key in ("douyin", "dy"):
        return "douyin"
    raise SocialBridgeError(f"草稿平台只支持 xhs / douyin，收到 `{platform}`")


def blank_platform_state() -> dict[str, str]:
    """单平台状态对象（字段顺序与 plan/24 §1.2 一致）。"""

    return {field: "" for field in PLATFORM_STATE_FIELDS} | {"status": "pending"}


def _coerce_state(raw: Any) -> dict[str, str]:
    state = blank_platform_state()
    if isinstance(raw, dict):
        status = _as_text(raw.get("status")).strip().lower()
        if status in STATUSES:
            state["status"] = status
        for field in PLATFORM_STATE_FIELDS:
            if field == "status":
                continue
            value = raw.get(field)
            if value is None:
                continue
            state[field] = _as_text(value)
        raw_metrics = raw.get("metrics")
        if isinstance(raw_metrics, dict):
            clean_metrics: dict[str, int] = {}
            for mkey in ("views", "likes", "saves"):
                if mkey in raw_metrics and raw_metrics[mkey] is not None:
                    try:
                        clean_metrics[mkey] = max(0, int(raw_metrics[mkey]))
                    except (TypeError, ValueError):
                        pass
            if clean_metrics:
                state["metrics"] = clean_metrics  # type: ignore[assignment]
    return state


# ---------------------------------------------------------------------------
# Phase 1 · 路径安全
# ---------------------------------------------------------------------------


def _safe_pack_name(pack_name: str) -> str:
    """素材包必须是单级安全目录名（禁止分隔符 / 盘符 / ``..``）。"""

    raw = _as_text(pack_name).strip()
    if not raw:
        raise SocialBridgeError("素材包名称不能为空")
    if "/" in raw or "\\" in raw:
        raise SocialBridgeError("素材包名称不允许包含路径分隔符")
    if raw in (".", "..") or ".." in raw:
        raise SocialBridgeError("素材包名称不允许包含 `..`")
    if ":" in raw:
        raise SocialBridgeError("素材包名称不允许包含盘符或冒号")
    if raw.startswith("~"):
        raise SocialBridgeError("素材包名称不允许使用 ~ 展开")
    if Path(raw).is_absolute() or Path(raw).name != raw:
        raise SocialBridgeError("素材包名称必须是单级目录名")
    return raw


def resolve_pack_dir(pack_name: str, output_root: Path | None = None) -> Path:
    """把素材包名解析成 ``output/creator/<pack_name>`` 内的真实目录。

    只接受单级安全目录名，解析后必须仍在 ``output_root`` 内且存在 ``manifest.json``；
    任何不合规输入都抛 :class:`SocialBridgeError`（ValueError 子类）。
    """

    name = _safe_pack_name(pack_name)
    base = Path(output_root) if output_root is not None else CREATOR_OUTPUT_DIR
    try:
        base_resolved = base.resolve()
    except OSError as exc:  # pragma: no cover - 极端非法路径
        raise SocialBridgeError(f"素材目录无法解析：{exc}") from exc
    if not base_resolved.is_dir():
        raise SocialBridgeError(f"素材目录不存在：{base}")

    resolved = (base_resolved / name).resolve()
    if not resolved.is_relative_to(base_resolved):
        raise SocialBridgeError("素材包路径越出 output/creator/ 目录")
    if not (resolved / "manifest.json").is_file():
        raise SocialBridgeError(f"素材包不存在或缺少 manifest.json：{name}")
    return resolved


def resolve_shot_path(raw_path: str, output_root: Path | None = None) -> Path:
    """安全解析截图路径：必须位于 ``output/creator/`` 内且后缀为 ``.png``。

    支持相对路径（相对 ``output/creator/``）与已位于该目录内的绝对路径；
    拒绝 ``..`` 穿越、盘符注入与任意后缀，杜绝任意文件读取。
    """

    text = _as_text(raw_path).strip()
    if not text:
        raise SocialBridgeError("截图路径不能为空")
    if "\x00" in text:
        raise SocialBridgeError("截图路径包含非法字符")

    normalized = text.replace("\\", "/")
    if ".." in normalized.split("/"):
        raise SocialBridgeError("截图路径不允许包含 `..`")

    base = Path(output_root) if output_root is not None else CREATOR_OUTPUT_DIR
    try:
        base_resolved = base.resolve()
    except OSError as exc:  # pragma: no cover
        raise SocialBridgeError(f"素材目录无法解析：{exc}") from exc

    candidate = Path(text)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        if ":" in normalized:
            raise SocialBridgeError("截图路径不允许包含盘符")
        resolved = (base_resolved / normalized).resolve()

    if not resolved.is_relative_to(base_resolved):
        raise SocialBridgeError("截图路径越出 output/creator/ 目录")
    if resolved.suffix.lower() not in SHOT_SUFFIXES:
        raise SocialBridgeError("只允许读取 .png 截图")
    return resolved


def relative_to_root(path: Path, output_root: Path | None = None) -> str:
    """把素材目录内路径转成 posix 相对串（台账里不写机器绝对路径）。"""

    base = Path(output_root) if output_root is not None else CREATOR_OUTPUT_DIR
    try:
        return Path(path).resolve().relative_to(base.resolve()).as_posix()
    except (OSError, ValueError):
        return Path(path).as_posix()


# ---------------------------------------------------------------------------
# Phase 1 · 平台合规文案适配器（SocialPayloadAdapter）
# ---------------------------------------------------------------------------


def _strip_trailing_tag_lines(text: str) -> str:
    """去掉结尾的整段 ``#标签`` 行，并压缩多余空行。"""

    body = _as_text(text).replace("\r\n", "\n").replace("\r", "\n").strip()
    previous = None
    while previous != body:
        previous = body
        body = _TRAILING_TAG_LINES.sub("", body).strip()
    return _MULTI_BLANK.sub("\n\n", body).strip()


def _clean_title(text: str, limit: int, *, strip_decor: bool = False) -> str:
    title = _as_text(text).replace("\r", "\n")
    if strip_decor:
        title = "".join(" " if ch in DOUYIN_DECOR else ch for ch in title)
    title = _WHITESPACE.sub(" ", title.replace("\n", " "))
    title = re.sub(r"\s{2,}", " ", title).strip()
    if len(title) > limit:
        title = title[:limit]
        title = title.rstrip(" \t，,。.、；;：:·-–—…！!？?")
    return title.strip()


def _clean_tag(raw: Any, max_len: int) -> str:
    tag = _HASHTAG_PREFIX.sub("", _as_text(raw).strip())
    tag = _WHITESPACE.sub(" ", tag.replace("\n", " ")).strip()
    if not tag or tag.lower().startswith("http"):
        return ""
    if len(tag) > max_len:
        tag = tag[:max_len].rstrip(" ，,。.、；;：:·-")
    return tag


def _tag_score(tag: str) -> int:
    low = tag.casefold()
    score = 0
    if any(hint in low for hint in TAG_HINT_WORDS):
        score += 3
    if 2 <= len(tag) <= 8:
        score += 2
    elif len(tag) > 10:
        score -= 1
    if _ASCII_ONLY.match(tag):
        score -= 1 if len(tag) > 6 else 0
    if tag.isdigit():
        score -= 3
    return score


def select_tags(candidates: Iterable[Any] | None, *, limit: int = MAX_TAGS, max_len: int = TAG_MAX_LEN) -> list[str]:
    """精选高信号标签：去 ``#``、去重、截断长度，稳定排序后最多 ``limit`` 个。"""

    seen: set[str] = set()
    scored: list[tuple[int, int, str]] = []
    for index, raw in enumerate(list(candidates or [])):
        tag = _clean_tag(raw, max_len)
        if not tag:
            continue
        key = tag.casefold()
        if key in seen:
            continue
        seen.add(key)
        scored.append((-_tag_score(tag), index, tag))
    scored.sort()
    return [tag for _, _, tag in scored[: max(0, limit)]]


def _fit_body(body: str, tags: Sequence[str], *, body_target: int, total_limit: int) -> str:
    """裁剪正文，保证 ``len(body) + Σ(len(tag)+2) <= total_limit``。"""

    text = _strip_trailing_tag_lines(body)
    tags_cost = sum(len(tag) + 2 for tag in tags)
    allowed = max(0, min(body_target, total_limit - tags_cost))
    if len(text) <= allowed:
        return text
    clipped = text[:allowed]
    cut = max(
        clipped.rfind("\n"),
        clipped.rfind("。"),
        clipped.rfind("！"),
        clipped.rfind("？"),
        clipped.rfind("；"),
    )
    if cut >= int(allowed * 0.6):
        clipped = clipped[:cut]
    return clipped.strip()


def _existing_images(paths: Iterable[Any] | None, *, limit: int = MAX_IMAGES) -> list[str]:
    """过滤出真实存在的图片文件，按文件名排序并限制数量。"""

    found: list[str] = []
    for raw in list(paths or []):
        text = _as_text(raw).strip()
        if not text:
            continue
        path = Path(text)
        if path.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        try:
            if not path.is_file():
                continue
        except OSError:  # pragma: no cover - 极端非法路径
            continue
        found.append(str(path))
    found.sort(key=lambda item: Path(item).name)
    return found[: max(1, limit)]


def _douyin_image_sources(manifest: dict[str, Any]) -> list[Any]:
    """抖音优先 9:16 卡片，否则复用 ``cards/*.png``。"""

    cards = manifest.get("cards") if isinstance(manifest.get("cards"), dict) else {}
    for key in ("douyin_card_files", "vertical_card_files", "douyin_images"):
        value = cards.get(key)
        if isinstance(value, list) and value:
            return value
    payload = manifest.get("douyin_payload") if isinstance(manifest.get("douyin_payload"), dict) else {}
    images = payload.get("images")
    if isinstance(images, list) and images:
        return images
    files = cards.get("card_files")
    return files if isinstance(files, list) else []


def _xhs_image_sources(manifest: dict[str, Any]) -> list[Any]:
    cards = manifest.get("cards") if isinstance(manifest.get("cards"), dict) else {}
    files = cards.get("card_files")
    if isinstance(files, list) and files:
        return files
    payload = manifest.get("xhs_payload") if isinstance(manifest.get("xhs_payload"), dict) else {}
    images = payload.get("images")
    return images if isinstance(images, list) else []


def _payload_section(manifest: dict[str, Any], key: str) -> dict[str, Any]:
    section = manifest.get(key)
    return section if isinstance(section, dict) else {}


def _override_tags(overrides: dict[str, Any]) -> list[Any] | None:
    if "tags" not in overrides:
        return None
    value = overrides.get("tags")
    if value is None:
        return []
    if isinstance(value, str):
        return [chunk for chunk in re.split(r"[,，\s]+", value) if chunk.strip()]
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _extract_card_parts(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """提取 manifest 中的超 18 图连载拆篇信息（兼容顶层 card_parts 与 cards.parts）。"""

    raw = manifest.get("card_parts")
    if not isinstance(raw, list) or not raw:
        cards = manifest.get("cards") if isinstance(manifest.get("cards"), dict) else {}
        raw = cards.get("parts")
    if not isinstance(raw, list):
        return []
    parts: list[dict[str, Any]] = []
    for idx, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            continue
        pnum = int(item.get("part") or idx)
        parts.append({**item, "part": pnum})
    return parts


def _part_suffix(part_num: int, total_parts: int) -> str:
    if total_parts == 2:
        return "（上）" if part_num == 1 else "（下）"
    return f"（{part_num}/{total_parts}）"


def build_draft_payload(
    manifest: dict[str, Any],
    platform: str,
    overrides: dict[str, Any] | None = None,
    *,
    part: int | None = None,
) -> dict[str, Any]:
    """把素材包 manifest 适配成可直接填进创作者后台的合规草稿文案。

    支持 v3.3 连载拆篇 ``part``（1..N）：当素材包包含 ``card_parts`` 且指定 ``part`` 时，
    自动切至对应分篇的图集（≤18 张）与连载标题。
    """

    key = normalize_draft_platform(platform)
    over = overrides if isinstance(overrides, dict) else {}
    manifest = manifest if isinstance(manifest, dict) else {}

    card_parts = _extract_card_parts(manifest)
    available_parts = [int(p["part"]) for p in card_parts]
    selected_part_entry: dict[str, Any] | None = None
    selected_part_num: int | None = None
    if part is not None:
        try:
            req_part = int(part)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"无效的分篇编号：{part!r}") from exc
        for entry in card_parts:
            if int(entry["part"]) == req_part:
                selected_part_entry = entry
                selected_part_num = req_part
                break
        if selected_part_entry is None and card_parts:
            raise ValueError(f"未找到第 {req_part} 篇分篇（可用：{available_parts}）")

    payload = _payload_section(manifest, "xhs_payload")
    raw_title = over.get("title") or ""
    if not raw_title and selected_part_entry is not None:
        cands = selected_part_entry.get("title_candidates") or selected_part_entry.get("titles")
        if isinstance(cands, list) and cands and str(cands[0]).strip():
            raw_title = str(cands[0]).strip()
        else:
            base_t = str(payload.get("title") or manifest.get("title") or "").strip()
            suffix = _part_suffix(selected_part_num or 1, len(card_parts))
            raw_title = f"{base_t}{suffix}" if base_t and suffix not in base_t else (base_t or f"外刊精读{suffix}")
    if not raw_title:
        raw_title = payload.get("title") or manifest.get("title") or ""

    raw_body = over.get("body")
    if raw_body is None:
        raw_body = payload.get("body") or ""
        if selected_part_entry is not None and raw_body:
            total_p = len(card_parts)
            p_idx = selected_part_num or 1
            hint = (
                "（本篇为连载上篇，下篇继续精读后半部分与核心词测验）"
                if p_idx == 1 and total_p >= 2
                else f"（连载第 {p_idx}/{total_p} 篇，可主页回看前篇）"
            )
            if hint not in raw_body:
                raw_body = f"{raw_body.rstrip()}\n\n{hint}"

    tags_source = _override_tags(over)
    if tags_source is None:
        tags_source = payload.get("tags") or []

    title_limit = TITLE_TARGET.get(key, 18)
    part_files = (
        (selected_part_entry.get("files") or selected_part_entry.get("card_files") or [])
        if selected_part_entry is not None
        else None
    )
    if key == "xhs":
        title = _clean_title(raw_title, title_limit)
        tags = select_tags(tags_source, limit=MAX_TAGS, max_len=TAG_MAX_LEN)
        body = _fit_body(raw_body, tags, body_target=XHS_BODY_TARGET, total_limit=XHS_TOTAL_LIMIT)
        images = _existing_images(part_files if part_files is not None else _xhs_image_sources(manifest))
        window_keyword = "创作"
    else:
        title = _clean_title(raw_title, title_limit, strip_decor=True)
        tags = select_tags(tags_source, limit=MAX_TAGS, max_len=DOUYIN_TAG_MAX_LEN)
        body = _fit_body(raw_body, tags, body_target=DOUYIN_BODY_TARGET, total_limit=DOUYIN_TOTAL_LIMIT)
        images = _existing_images(part_files if part_files is not None else _douyin_image_sources(manifest))
        window_keyword = "抖音创作者"

    if not title:
        title = _clean_title(manifest.get("title") or "今日外刊精读", title_limit, strip_decor=(key == "douyin"))
    if not body:
        # 无正文时回退到导读摘要，并同样走长度裁剪，绝不放宽 1000 字红线。
        body = _fit_body(
            manifest.get("summary_zh") or "",
            tags,
            body_target=XHS_BODY_TARGET if key == "xhs" else DOUYIN_BODY_TARGET,
            total_limit=XHS_TOTAL_LIMIT if key == "xhs" else DOUYIN_TOTAL_LIMIT,
        )

    tags_cost = sum(len(tag) + 2 for tag in tags)
    return {
        "platform": key,
        "window_keyword": window_keyword,
        "url": DRAFT_URLS[key],
        "title": title,
        "body": body,
        "tags": tags,
        "images": images,
        "part": selected_part_num,
        "available_parts": available_parts,
        "char_counts": {
            "title": len(title),
            "body": len(body),
            "total_with_tags": len(body) + tags_cost,
        },
    }


def _read_text_file(path: Any) -> str:
    """只读取素材目录内的轻量文本（``.md`` / ``.txt``，≤2MB）。"""

    text = _as_text(path).strip()
    if not text:
        return ""
    candidate = Path(text)
    if candidate.suffix.lower() not in _TEXT_SUFFIXES:
        return ""
    try:
        if not candidate.is_file() or candidate.stat().st_size > _MAX_SNIPPET_BYTES:
            return ""
    except OSError:
        return ""
    try:
        return candidate.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def build_copy_snippet(manifest: dict[str, Any], platform: str) -> dict[str, Any]:
    """喜马拉雅 / 公众号的一键复制片段（标题 + 正文 + 音频/封面路径清单）。"""

    key = canonical_platform(platform)
    if key in ("xiaohongshu", "douyin"):
        raise SocialBridgeError("小红书 / 抖音走 draft-preview 接口，不使用复制片段")
    manifest = manifest if isinstance(manifest, dict) else {}
    copy_map = _payload_section(manifest, "copywriting")
    cards = _payload_section(manifest, "cards")
    xima = _payload_section(manifest, "ximalaya_payload")

    if key == "ximalaya":
        title = _clean_title(xima.get("title") or manifest.get("title") or "", 60)
        body = _as_text(xima.get("description") or "").strip()
        tags = select_tags(xima.get("tags") or [], limit=5, max_len=TAG_MAX_LEN)
        cover = _as_text(xima.get("cover") or cards.get("ximalaya_cover") or "")
        audio_paths = [
            _as_text(xima.get(field) or (manifest.get("audio") or {}).get(field) or "")
            for field in ("audio_bilingual", "audio_en")
        ]
        audio_paths = [p for p in audio_paths if p]
        images = _existing_images([cover] if cover else [])
        copy_path = _as_text(copy_map.get("ximalaya") or "")
        body_path = _as_text(copy_map.get("script_bilingual") or "")
    else:
        title = _clean_title(manifest.get("title") or xima.get("title") or "", 80)
        body = _read_text_file(copy_map.get("article_bilingual")) or _as_text(xima.get("description") or "")
        tags = select_tags(_payload_section(manifest, "xhs_payload").get("tags") or [], limit=5)
        cover = _as_text(cards.get("ximalaya_cover") or "")
        audio_paths = []
        images = _existing_images(cards.get("card_files") or [])
        copy_path = _as_text(copy_map.get("article_bilingual") or "")
        body_path = _as_text(copy_map.get("script_bilingual") or "")

    return {
        "platform": key,
        "label": PLATFORM_LABELS[key],
        "title": title,
        "body": body,
        "tags": tags,
        "images": images,
        "cover": cover,
        "audio": audio_paths,
        "copy_path": copy_path,
        "script_path": body_path,
        "char_counts": {"title": len(title), "body": len(body), "total_with_tags": len(body) + len(tags)},
    }


def build_wechat_rich_html(manifest: dict[str, Any], pack_dir: Path) -> str:
    """把素材包渲染为 100% 内联样式的公众号富文本（无 ``<style>`` / ``<script>``）。

    直接粘贴到微信公众平台编辑器即可保留排版；读取 ``article_bilingual.md`` 与
    ``manifest.json`` 关键字段，纯标准库实现，路径限制在素材包内。
    """

    data = manifest if isinstance(manifest, dict) else {}
    base = Path(pack_dir)
    copy_map = _payload_section(data, "copywriting")

    # v3.3：周刊合集包自带纯内联公众号周报富文本，优先直接读取（严格限制在素材包内）
    if str(data.get("pack_type") or "") == "weekly_digest":
        rich_candidates = [
            base / "copywriting" / "wechat_rich.html",
        ]
        rich_ref = str(copy_map.get("wechat_rich") or "").strip()
        if rich_ref:
            ref_path = Path(rich_ref)
            rich_candidates.insert(0, ref_path if ref_path.is_absolute() else base / ref_path)
        for cand in rich_candidates:
            try:
                resolved = cand.resolve()
                if resolved.is_relative_to(base.resolve()) and resolved.is_file() and resolved.stat().st_size <= 2_000_000:
                    return resolved.read_text(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                continue

    article_ref = str(copy_map.get("article_bilingual") or "").strip()
    candidates: list[Path] = []
    if article_ref:
        reference = Path(article_ref)
        # manifest 里既有绝对路径也有包内相对路径：两种都支持，且始终限制在素材包内。
        if reference.is_absolute():
            candidates.append(reference)
        else:
            candidates.append(base / reference)
        candidates.append(base / reference.name)
    candidates.append(base / "copywriting" / "article_bilingual.md")
    article_md = ""
    for article_path in candidates:
        try:
            resolved = article_path.resolve()
            if not resolved.is_relative_to(base.resolve()) or not resolved.is_file():
                continue
            if resolved.stat().st_size <= 2_000_000:
                article_md = resolved.read_text(encoding="utf-8", errors="replace")
                break
        except (OSError, ValueError):
            continue

    esc = html.escape
    title_zh = _clean_title(data.get("cover_title_zh") or data.get("title") or "", 60) or "外刊双语精读"
    title_en = _clean_title(data.get("title") or "", 120)
    difficulty = _as_text(data.get("difficulty") or "")
    word_count = _as_text(data.get("word_count") or "")
    source = _as_text(data.get("source") or "")
    pdf = data.get("pdf") if isinstance(data.get("pdf"), dict) else {}

    section = ""
    heading = ""
    summary_lines: list[str] = []
    paragraphs: list[tuple[str, str]] = []
    vocab_lines: list[str] = []
    current_en = ""
    for raw_line in article_md.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("# "):
            title_zh = _clean_title(line[2:], 60) or title_zh
            heading = ""
            continue
        if line.startswith("## "):
            section = line[3:].strip()
            heading = ""
            continue
        if line.startswith("> 英文原题："):
            title_en = line.split("：", 1)[1].strip() or title_en
            continue
        if line.startswith("> "):
            continue
        if "核心导读" in section:
            summary_lines.append(line)
            continue
        if "正文" in section:
            match = re.match(r"\*\*¶\d+\*\*\s*(.+)$", line)
            if match:
                if current_en:
                    paragraphs.append((current_en, heading))
                current_en, heading = match.group(1).strip(), ""
            elif current_en and not line.startswith("- "):
                heading = (heading + " " + line).strip()
            continue
        if "词汇" in section and line.startswith("- "):
            vocab_lines.append(line[2:].strip())
    if current_en:
        paragraphs.append((current_en, heading))
    summary = " ".join(summary_lines)[:300]

    # 页面骨架：所有样式直接写在标签 style 属性内，微信编辑器 100% 兼容。
    parts: list[str] = []
    parts.append(
        '<section style="max-width:677px;margin:0 auto;padding:20px 16px 36px;'
        "font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;"
        'color:#1d1d1f;background:#ffffff;line-height:1.75;">'
    )
    parts.append(
        '<section style="border-top:3px solid #1d1d1f;padding-top:12px;margin-bottom:22px;'
        'display:flex;align-items:center;justify-content:space-between;">'
        f'<span style="font-size:13px;letter-spacing:2px;color:#6e6e73;">LEXIPRESS · DAILY READING</span>'
        f'<span style="font-size:12px;color:#86868b;">{esc(source)}</span></section>'
    )
    parts.append(
        f'<h1 style="font-size:25px;line-height:1.35;margin:0 0 6px;font-weight:700;color:#1d1d1f;">{esc(title_zh)}</h1>'
    )
    if title_en:
        parts.append(
            f'<p style="font-family:Georgia,serif;font-size:14px;color:#6e6e73;margin:0 0 12px;font-style:italic;">{esc(title_en)}</p>'
        )
    pills = "".join(
        f'<span style="display:inline-block;padding:3px 10px;margin:0 6px 8px 0;border-radius:999px;'
        f'background:#f2f2f7;color:#424245;font-size:12px;">{esc(item)}</span>'
        for item in (difficulty, f"{word_count} 词" if word_count else "", "双语精读")
        if item
    )
    parts.append(f'<section style="margin-bottom:18px;">{pills}</section>')
    if summary:
        parts.append(
            '<section style="background:#f7f7f5;border-radius:14px;padding:16px 18px;margin-bottom:24px;">'
            '<p style="margin:0 0 6px;font-size:12px;letter-spacing:1px;color:#0071e3;font-weight:700;">核心导读</p>'
            f'<p style="margin:0;font-size:14px;color:#424245;line-height:1.8;">{esc(summary)}</p></section>'
        )
    for idx, (en, zh) in enumerate(paragraphs, start=1):
        parts.append(
            '<section style="margin-bottom:22px;padding-left:38px;position:relative;">'
            f'<span style="position:absolute;left:0;top:2px;display:inline-block;width:26px;height:26px;'
            f'line-height:26px;text-align:center;border-radius:50%;background:#1d1d1f;color:#ffffff;'
            f'font-size:12px;font-weight:700;">{idx:02d}</span>'
            f'<p style="margin:0 0 8px;font-family:Georgia,serif;font-size:15px;line-height:1.72;color:#1d1d1f;">{esc(en)}</p>'
            + (
                f'<p style="margin:0;font-size:14px;line-height:1.85;color:#6e6e73;">{esc(zh)}</p>'
                if zh else ""
            )
            + "</section>"
        )
    if vocab_lines:
        parts.append(
            '<section style="margin:28px 0;padding:18px;border-radius:14px;background:#fafaf8;border:1px solid #ececec;">'
            '<p style="margin:0 0 12px;font-size:15px;font-weight:700;color:#1d1d1f;">核心词汇速记</p>'
        )
        for item in vocab_lines[:12]:
            parts.append(
                f'<p style="margin:0 0 8px;font-size:13px;color:#424245;line-height:1.7;">{esc(item)}</p>'
            )
        parts.append("</section>")
    pdf_names = [
        ("双语精读 PDF（带翻译）", pdf.get("bilingual_pdf")),
        ("纯英文盲读 PDF（无翻译）", pdf.get("en_only_pdf")),
        ("分栏笔记版 PDF（iPad/打印）", pdf.get("notes_pdf")),
    ]
    pdf_items = "".join(
        f'<li style="margin-bottom:6px;">{esc(label)}</li>' for label, path in pdf_names if path
    )
    parts.append(
        '<section style="margin-top:28px;padding:20px;border-radius:14px;background:#1d1d1f;color:#ffffff;">'
        '<p style="margin:0 0 8px;font-size:15px;font-weight:700;">获取本文双语精读资料</p>'
        f'<ul style="margin:0 0 14px;padding-left:20px;font-size:13px;line-height:1.8;">{pdf_items}</ul>'
        '<p style="margin:0;font-size:12px;color:#c7c7cc;">关注后留言「精读」获取全套 PDF · 仅供个人学习交流</p>'
        "</section>"
    )
    parts.append("</section>")
    return "".join(parts)


def build_draft_job(payload: dict[str, Any], coords: dict[str, Any] | None = None) -> dict[str, Any]:
    """把合规文案拼成 ``publish_draft.py --config`` 需要的 job JSON。"""

    job: dict[str, Any] = {
        "url": _as_text(payload.get("url") or DRAFT_URLS["xhs"]),
        "window_keyword": _as_text(payload.get("window_keyword") or ""),
        "title": _as_text(payload.get("title") or ""),
        "body": _as_text(payload.get("body") or ""),
        "tags": [str(tag) for tag in (payload.get("tags") or [])],
        "images": [str(path) for path in (payload.get("images") or [])],
    }
    if coords:
        job["coords"] = {str(k): list(v) for k, v in coords.items() if isinstance(v, (list, tuple))}
    return job


# ---------------------------------------------------------------------------
# Phase 1 · 多平台发布台账（PublishingLedger）
# ---------------------------------------------------------------------------

_LEDGER_LOCK = threading.Lock()
LEDGER_SCHEMA_VERSION = 1


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def list_pack_dirs(output_root: Path | None = None) -> list[Path]:
    """按 ``generated_at`` 倒序列出素材包目录（CLI 默认取最新的 1 个）。"""

    base = Path(output_root) if output_root is not None else CREATOR_OUTPUT_DIR
    if not base.is_dir():
        return []
    packs: list[tuple[str, str, str, Path]] = []
    for manifest in base.glob("*/manifest.json"):
        data = _read_json(manifest)
        packs.append(
            (
                _as_text(data.get("generated_at")),
                _as_text(data.get("date")),
                manifest.parent.name,
                manifest.parent,
            )
        )
    packs.sort(reverse=True)
    return [item[3] for item in packs]


class PublishingLedger:
    """素材包多平台发布台账：manifest 双写 + 全局轻索引。"""

    def __init__(self, output_root: Path | None = None, ledger_path: Path | None = None) -> None:
        self.output_root = Path(output_root) if output_root is not None else CREATOR_OUTPUT_DIR
        self.ledger_path = Path(ledger_path) if ledger_path is not None else LEDGER_FILE

    # ---- 读取 ----

    def manifest_path(self, pack_name: str) -> Path:
        return resolve_pack_dir(pack_name, self.output_root) / "manifest.json"

    def read_manifest(self, pack_name: str) -> dict[str, Any]:
        return _read_json(self.manifest_path(pack_name))

    @staticmethod
    def status_map(manifest: dict[str, Any]) -> dict[str, dict[str, str]]:
        raw = manifest.get("publish_status") if isinstance(manifest.get("publish_status"), dict) else {}
        return {platform: _coerce_state(raw.get(platform)) for platform in PLATFORMS}

    def get(self, pack_name: str) -> dict[str, dict[str, str]]:
        """返回 4 个平台的状态表（缺省补齐 ``pending``，永不丢 key）。"""

        return self.status_map(self.read_manifest(pack_name))

    def summary(self, pack_name: str) -> dict[str, Any]:
        states = self.get(pack_name)
        counts = {status: 0 for status in STATUSES}
        for state in states.values():
            counts[state["status"]] = counts.get(state["status"], 0) + 1
        pending_drafts = sum(1 for state in states.values() if state["status"] == "pending")
        return {
            "counts": counts,
            "pending": pending_drafts,
            "done": all(state["status"] in ("published", "skipped") for state in states.values()),
        }

    def load_ledger(self) -> dict[str, Any]:
        data = _read_json(self.ledger_path)
        packs = data.get("packs")
        if not isinstance(packs, dict):
            packs = {}
        return {"version": LEDGER_SCHEMA_VERSION, "packs": packs}

    def overview(self) -> dict[str, Any]:
        """全局聚合：待存草稿 / 已存草稿 / 已发布 计数（后台列表快捷摘要用）。"""

        ledger = self.load_ledger()
        counts = {status: 0 for status in STATUSES}
        for entry in ledger["packs"].values():
            if not isinstance(entry, dict):
                continue
            for state in (entry.get("publish_status") or {}).values():
                if not isinstance(state, dict):
                    continue
                status = _as_text(state.get("status")).strip().lower()
                if status in counts:
                    counts[status] += 1
        return {"packs": len(ledger["packs"]), "counts": counts}

    # ---- 写入 ----

    def update(
        self,
        pack_name: str,
        platform: str,
        *,
        status: str | None = None,
        post_url: str | None = None,
        note: str | None = None,
        last_error: str | None = None,
        failed_step: str | None = None,
        draft_shots_dir: str | None = None,
        metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """原子更新单平台状态，并同步写回 manifest 与全局索引。

        只需传要变更的字段；``None`` 表示「保持原值」，空串表示「清空」。
        """

        key = canonical_platform(platform)
        if status is not None:
            normalized = _as_text(status).strip().lower()
            if normalized not in STATUSES:
                raise SocialBridgeError(f"未知状态 `{status}`，只支持 {', '.join(STATUSES)}")
            status = normalized

        with _LEDGER_LOCK:
            manifest_path = self.manifest_path(pack_name)
            manifest = _read_json(manifest_path)
            states = self.status_map(manifest)
            state = dict(states[key])
            if status is not None:
                state["status"] = status
            if post_url is not None:
                state["post_url"] = _as_text(post_url)
            if note is not None:
                state["note"] = _as_text(note)
            if last_error is not None:
                state["last_error"] = _as_text(last_error)
            if failed_step is not None:
                state["failed_step"] = _as_text(failed_step)
            if draft_shots_dir is not None:
                state["draft_shots_dir"] = _as_text(draft_shots_dir)
            if isinstance(metrics, dict):
                merged_metrics = dict(state.get("metrics") or {}) if isinstance(state.get("metrics"), dict) else {}
                for mkey in ("views", "likes", "saves"):
                    if mkey in metrics and metrics[mkey] is not None:
                        try:
                            merged_metrics[mkey] = max(0, int(metrics[mkey]))
                        except (TypeError, ValueError):
                            pass
                if merged_metrics:
                    state["metrics"] = merged_metrics  # type: ignore[assignment]
            state["updated_at"] = _now_iso()

            states[key] = _coerce_state(state)
            manifest["publish_status"] = {platform: states[platform] for platform in PLATFORMS}
            atomic_write_json(manifest_path, manifest)
            self._write_ledger_entry(pack_name, manifest, manifest["publish_status"])
            return dict(states[key])

    def _write_ledger_entry(
        self,
        pack_name: str,
        manifest: dict[str, Any],
        publish_status: dict[str, dict[str, str]],
    ) -> None:
        ledger = self.load_ledger()
        ledger["packs"][pack_name] = {
            "article_id": _as_text(manifest.get("article_id")),
            "title": _as_text(manifest.get("title")),
            "date": _as_text(manifest.get("date")),
            "updated_at": _now_iso(),
            "publish_status": publish_status,
        }
        ledger["version"] = LEDGER_SCHEMA_VERSION
        atomic_write_json(self.ledger_path, ledger)

    def mark_attempt(
        self,
        pack_name: str,
        platform: str,
        *,
        ok: bool,
        shots_dir: str = "",
        error: str = "",
        failed_step: str = "",
    ) -> dict[str, str]:
        """存草稿结束后的台账收口：成功置 ``draft_saved``，失败保留原状态并记录断点。"""

        if ok:
            return self.update(
                pack_name,
                platform,
                status="draft_saved",
                draft_shots_dir=shots_dir,
                last_error="",
                failed_step="",
            )
        return self.update(
            pack_name,
            platform,
            draft_shots_dir=shots_dir,
            last_error=error,
            failed_step=failed_step,
        )

    def export_csv(self) -> str:
        """v3.4 · 导出 UTF-8 BOM 复盘台账 CSV（Excel 直接打开无乱码）。"""

        import csv
        import io

        buf = io.StringIO()
        buf.write("\ufeff")
        writer = csv.writer(buf)
        writer.writerow(
            [
                "pack_name",
                "pack_type",
                "date",
                "title",
                "platform",
                "status",
                "post_url",
                "views",
                "likes",
                "saves",
                "note",
                "updated_at",
            ]
        )
        for pack_dir in list_pack_dirs(self.output_root):
            manifest = _read_json(pack_dir / "manifest.json")
            if not manifest:
                continue
            states = self.status_map(manifest)
            pack_type = _as_text(manifest.get("pack_type") or "article")
            pack_date = _as_text(manifest.get("date"))
            title = _as_text(manifest.get("title_zh") or manifest.get("title"))
            for plat in PLATFORMS:
                st = states.get(plat) or {}
                m = st.get("metrics") if isinstance(st.get("metrics"), dict) else {}
                writer.writerow(
                    [
                        pack_dir.name,
                        pack_type,
                        pack_date,
                        title,
                        plat,
                        _as_text(st.get("status") or "pending"),
                        _as_text(st.get("post_url")),
                        int(m.get("views", 0) or 0),
                        int(m.get("likes", 0) or 0),
                        int(m.get("saves", 0) or 0),
                        _as_text(st.get("note")),
                        _as_text(st.get("updated_at")),
                    ]
                )
        return buf.getvalue()


# ---------------------------------------------------------------------------
# Phase 2 · 坐标配置（CoordStore · data/draft_coords.json）
# ---------------------------------------------------------------------------

COORD_KEYS: tuple[str, ...] = ("upload", "title", "body", "tags_anchor", "save")
EXTRA_COORD_KEYS: tuple[str, ...] = ("blank_scroll",)
ALL_COORD_KEYS: tuple[str, ...] = COORD_KEYS + EXTRA_COORD_KEYS

BASE_RESOLUTION = "2560x1440"
KNOWN_RESOLUTIONS: dict[str, tuple[int, int]] = {
    "2560x1440": (2560, 1440),
    "1920x1080": (1920, 1080),
}

#: 内置默认坐标（基准 2560×1440 @ 100% 缩放）。
BASE_COORDS: dict[str, dict[str, list[int]]] = {
    "xhs": {
        "upload": [790, 500],
        "title": [900, 405],
        "body": [900, 448],
        "tags_anchor": [900, 500],
        "save": [1066, 1342],
    },
    "douyin": {
        # 注意：标题 y=320 / 正文 y=400，刻意避开 y≈210 的「快速填写」区。
        "upload": [1758, 480],
        "title": [1100, 320],
        "body": [1180, 400],
        "tags_anchor": [1180, 400],
        "blank_scroll": [700, 1200],
        "save": [1101, 1300],
    },
}


def _scale_point(point: Sequence[int], resolution: str) -> list[int]:
    base_w, base_h = KNOWN_RESOLUTIONS[BASE_RESOLUTION]
    width, height = KNOWN_RESOLUTIONS.get(resolution, KNOWN_RESOLUTIONS[BASE_RESOLUTION])
    # +0.5 后取整：与人工校准习惯一致（592.5 → 593，799.5 → 800）。
    return [
        max(0, int(point[0] * width / base_w + 0.5)),
        max(0, int(point[1] * height / base_h + 0.5)),
    ]


def _detect_resolution() -> str:
    """探测主屏分辨率（仅 Windows；其他平台返回空串，回退基准预设）。"""

    if os.name != "nt":
        return ""
    try:
        import ctypes  # 惰性导入：构建路径不加载

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        width = int(user32.GetSystemMetrics(0))
        height = int(user32.GetSystemMetrics(1))
    except Exception:  # noqa: BLE001 - 无桌面环境时静默回退
        return ""
    key = f"{width}x{height}"
    return key if key in KNOWN_RESOLUTIONS else ""


def _coerce_coord(value: Any, key: str) -> list[int]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise SocialBridgeError(f"坐标 `{key}` 必须是 [x, y] 两个整数")
    try:
        x, y = int(value[0]), int(value[1])
    except (TypeError, ValueError) as exc:
        raise SocialBridgeError(f"坐标 `{key}` 必须是整数") from exc
    if x < 0 or y < 0:
        raise SocialBridgeError(f"坐标 `{key}` 不能为负数")
    return [x, y]


class CoordStore:
    """分辨率与 5 个按钮坐标的读写（用户校准值优先于内置预设）。"""

    def __init__(self, coords_path: Path | None = None, resolution: str = "") -> None:
        self.coords_path = Path(coords_path) if coords_path is not None else COORDS_FILE
        self.resolution = resolution
        self._data: dict[str, Any] | None = None

    # ---- 读 ----

    def _load(self) -> dict[str, Any]:
        if self._data is None:
            data = _read_json(self.coords_path)
            platforms = data.get("platforms")
            self._data = platforms if isinstance(platforms, dict) else {}
        return self._data

    def default_coords(self, platform: str, resolution: str = "") -> dict[str, list[int]]:
        key = normalize_draft_platform(platform)
        target = resolution or self.resolution or BASE_RESOLUTION
        return {name: _scale_point(point, target) for name, point in BASE_COORDS[key].items()}

    def resolution_for(self, platform: str) -> str:
        entry = self._load().get(normalize_draft_platform(platform))
        stored = _as_text(entry.get("resolution")).strip() if isinstance(entry, dict) else ""
        return stored or self.resolution or _detect_resolution() or BASE_RESOLUTION

    def get(self, platform: str) -> dict[str, Any]:
        """返回 ``{platform, resolution, coords}``；用户校准值覆盖同名键。"""

        key = normalize_draft_platform(platform)
        resolution = self.resolution_for(key)
        coords = self.default_coords(key, resolution)
        entry = self._load().get(key)
        if isinstance(entry, dict):
            stored = entry.get("coords")
            if isinstance(stored, dict):
                for name, point in stored.items():
                    if name in ALL_COORD_KEYS:
                        try:
                            coords[name] = _coerce_coord(point, name)
                        except SocialBridgeError:
                            continue
        return {"platform": key, "resolution": resolution, "coords": coords}

    # ---- 写 ----

    def save(self, platform: str, coords: dict[str, Any], resolution: str = "") -> dict[str, Any]:
        key = normalize_draft_platform(platform)
        if not isinstance(coords, dict) or not coords:
            raise SocialBridgeError("坐标不能为空")
        unknown = sorted(set(coords) - set(ALL_COORD_KEYS))
        if unknown:
            raise SocialBridgeError(f"未知坐标键：{', '.join(unknown)}")
        cleaned = {name: _coerce_coord(coords[name], name) for name in coords}
        merged = self.default_coords(key, resolution or self.resolution_for(key))
        merged.update(cleaned)

        target_resolution = resolution or self.resolution_for(key)
        if target_resolution not in KNOWN_RESOLUTIONS:
            target_resolution = BASE_RESOLUTION

        with _LEDGER_LOCK:
            data = _read_json(self.coords_path)
            platforms = data.get("platforms")
            if not isinstance(platforms, dict):
                platforms = {}
            platforms[key] = {"resolution": target_resolution, "coords": merged}
            atomic_write_json(self.coords_path, {"version": 1, "platforms": platforms})
            self._data = platforms
        return {"platform": key, "resolution": target_resolution, "coords": merged}


# ---------------------------------------------------------------------------
# Phase 2 · Win32 草稿执行适配层（Win32DraftRunner）
# ---------------------------------------------------------------------------

#: ``(argv, timeout) -> (returncode, stdout, stderr)``，可注入以便离线单测。
ExecRunner = Callable[[Sequence[str], float], "tuple[int, str, str]"]

PREFLIGHT_ERROR = "未检测到已登录的创作者 Chrome 窗口，请先打开并登录"
SCRIPT_MISSING_ERROR = (
    "未找到 WorkBuddy 草稿脚本 publish_draft.py；请在 Windows 本地配置 "
    f"`{DRAFT_SCRIPT_ENV}` 指向工作区 .agents/skills/xhs-douyin-draft-publisher/scripts/publish_draft.py"
)


def locate_draft_script(script_path: Path | str | None = None) -> Path | None:
    """定位草稿脚本：显式参数 → ``LEXIPRESS_DRAFT_SCRIPT`` → 工作区 .agents → skills_list。"""

    candidates: list[Any] = [script_path, os.environ.get(DRAFT_SCRIPT_ENV, "").strip()]
    candidates.append(ROOT_DIR.parent / SCRIPT_RELATIVE)
    candidates.append(ROOT_DIR.parent / FALLBACK_SCRIPT_RELATIVE)
    candidates.append(ROOT_DIR / SCRIPT_RELATIVE)
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(str(candidate)).expanduser()
        try:
            if path.is_file():
                return path.resolve()
        except OSError:  # pragma: no cover
            continue
    return None


class Win32DraftRunner:
    """只点「暂存离开」的草稿执行器。

    - 所有 Win32 副作用都发生在 ``publish_draft.py`` 子进程内；
    - 未检测到目标窗口时立即返回 ``failed_step="preflight"``，绝不盲目点击桌面；
    - ``exec_runner`` 可注入，单元测试 100% 离线。
    """

    def __init__(
        self,
        script_path: Path | str | None = None,
        *,
        python_exe: str | None = None,
        timeout: float = 180.0,
        exec_runner: ExecRunner | None = None,
        coords_store: CoordStore | None = None,
        output_root: Path | None = None,
    ) -> None:
        self.script_path = locate_draft_script(script_path)
        self.python_exe = python_exe or sys.executable
        self.timeout = float(timeout)
        self._exec_runner = exec_runner
        self.coords_store = coords_store or CoordStore()
        self.output_root = Path(output_root) if output_root is not None else CREATOR_OUTPUT_DIR

    # ---- 能力探测 ----

    @property
    def script_found(self) -> bool:
        return self.script_path is not None

    @property
    def available(self) -> bool:
        return self.script_found

    def _exec(self, argv: Sequence[str], timeout: float | None = None) -> tuple[int, str, str]:
        limit = float(timeout if timeout is not None else self.timeout)
        if self._exec_runner is not None:
            return self._exec_runner(list(argv), limit)
        try:
            proc = subprocess.run(
                list(argv),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=limit,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            )
        except subprocess.TimeoutExpired:
            return 124, "", f"子进程超时（{limit:.0f}s）"
        except OSError as exc:
            return 125, "", f"子进程启动失败：{exc}"
        return proc.returncode, proc.stdout or "", proc.stderr or ""

    def list_chrome_windows(self) -> list[dict[str, str]]:
        """调用 ``publish_draft.py --list-windows``，解析可见 Chrome 窗口列表。"""

        if not self.script_found:
            return []
        code, stdout, _stderr = self._exec(
            [self.python_exe, str(self.script_path), "--list-windows"], timeout=30.0
        )
        if code != 0:
            return []
        windows: list[dict[str, str]] = []
        for line in stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            windows.append(
                {
                    "hwnd": parts[0].strip(),
                    "rect": parts[1].strip(),
                    "title": "\t".join(parts[2:]).strip(),
                }
            )
        return windows

    @staticmethod
    def match_window(platform: str, windows: Sequence[dict[str, str]]) -> dict[str, str] | None:
        key = normalize_draft_platform(platform)
        keywords = WINDOW_KEYWORDS[key]
        for window in windows or []:
            title = _as_text(window.get("title")).casefold()
            if any(word.casefold() in title for word in keywords):
                return window
        return None

    def platform_state(self, platform: str, windows: Sequence[dict[str, str]] | None = None) -> dict[str, Any]:
        key = normalize_draft_platform(platform)
        wins = list(windows) if windows is not None else self.list_chrome_windows()
        match = self.match_window(key, wins)
        return {
            "ready": match is not None,
            "url": DRAFT_URLS[key],
            "window_title": _as_text(match.get("title")) if match else "",
            "hwnd": _as_text(match.get("hwnd")) if match else "",
            "hint": WINDOW_HINTS[key],
        }

    def probe(self, coords_store: CoordStore | None = None) -> dict[str, Any]:
        """平台草稿桥接能力快照（供 ``GET /api/social/status`` 与 ``--check-only``）。"""

        store = coords_store or self.coords_store
        windows = self.list_chrome_windows()
        platforms = {key: self.platform_state(key, windows) for key in DRAFT_PLATFORMS}
        available = self.script_found and any(state["ready"] for state in platforms.values())
        message = ""
        if not self.script_found:
            message = SCRIPT_MISSING_ERROR
        elif not any(state["ready"] for state in platforms.values()):
            message = PREFLIGHT_ERROR
        return {
            "available": available,
            "script_found": self.script_found,
            "script_path": str(self.script_path or ""),
            "message": message,
            "windows": windows,
            "platforms": platforms,
            "coords": {key: store.get(key) for key in DRAFT_PLATFORMS},
        }

    # ---- 校准截图 ----

    def capture_calibration(self, platform: str, out_png: Path | str) -> dict[str, Any]:
        key = normalize_draft_platform(platform)
        if not self.script_found:
            return {"ok": False, "platform": key, "path": "", "error": SCRIPT_MISSING_ERROR}
        target = Path(out_png)
        target.parent.mkdir(parents=True, exist_ok=True)
        code, stdout, stderr = self._exec(
            [self.python_exe, str(self.script_path), "--platform", key, "--screenshot", str(target)],
            timeout=60.0,
        )
        ok = code == 0 and target.is_file()
        return {
            "ok": ok,
            "platform": key,
            "path": str(target) if ok else "",
            "stdout": stdout.strip(),
            "error": "" if ok else (stderr.strip() or f"校准截图失败（退出码 {code}）"),
        }

    # ---- 草稿执行 ----

    def execute_draft(
        self,
        platform: str,
        job_config: dict[str, Any],
        shot_dir: Path | str,
        *,
        start_from: str = "nav",
        no_nav: bool = False,
        pack_name: str = "",
        ledger: PublishingLedger | None = None,
    ) -> dict[str, Any]:
        """执行「填表 → 截屏 → 暂存离开」，并按结果回写发布台账。"""

        key = normalize_draft_platform(platform)
        step = _as_text(start_from).strip().lower() or "nav"
        if step not in DRAFT_STEPS:
            raise SocialBridgeError(f"未知断点步骤 `{start_from}`，只支持 {', '.join(DRAFT_STEPS)}")

        target_dir = Path(shot_dir)

        def _fail(error: str, failed_step: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
            result = {
                "ok": False,
                "platform": key,
                "status": "",
                "shots": [],
                "failed_step": failed_step,
                "error": error,
                "start_from": step,
                "no_nav": bool(no_nav),
                "duration_sec": 0.0,
            }
            if extra:
                result.update(extra)
            if pack_name and ledger is not None:
                ledger.mark_attempt(
                    pack_name,
                    key,
                    ok=False,
                    shots_dir=relative_to_root(target_dir, self.output_root) if target_dir.exists() else "",
                    error=error,
                    failed_step=failed_step,
                )
            return result

        if not self.script_found:
            return _fail(SCRIPT_MISSING_ERROR, "preflight")

        windows = self.list_chrome_windows()
        if self.match_window(key, windows) is None:
            return _fail(PREFLIGHT_ERROR, "preflight")

        target_dir.mkdir(parents=True, exist_ok=True)
        job_path = target_dir / "draft_job.json"
        atomic_write_json(job_path, job_config)

        argv = [
            self.python_exe,
            str(self.script_path),
            "--platform",
            key,
            "--config",
            str(job_path),
            "--shot-dir",
            str(target_dir),
            "--from",
            step,
        ]
        if no_nav:
            argv.append("--no-nav")

        started = time.monotonic()
        started_at = time.time() - 1.0
        code, stdout, stderr = self._exec(argv)
        elapsed = round(time.monotonic() - started, 2)

        # 只收集本次执行产生的截图：旧一轮验收图留作历史，但不能冒充本次证据。
        shots = sorted(
            str(path)
            for path in target_dir.glob("*.png")
            if path.stat().st_mtime >= started_at
        )
        relative_shots = [relative_to_root(Path(path), self.output_root) for path in shots]
        shots_dir_rel = relative_to_root(target_dir, self.output_root)

        if code == 0 and shots:
            if pack_name and ledger is not None:
                ledger.mark_attempt(pack_name, key, ok=True, shots_dir=shots_dir_rel)
            return {
                "ok": True,
                "platform": key,
                "status": "draft_saved",
                "shots": relative_shots,
                "shot_paths": shots,
                "failed_step": "",
                "error": "",
                "start_from": step,
                "no_nav": bool(no_nav),
                "duration_sec": elapsed,
                "stdout": stdout.strip(),
            }

        failed_step = _parse_failed_step(stdout, fallback=step)
        error = stderr.strip() or stdout.strip() or f"草稿脚本执行失败（退出码 {code}）"
        if code == 0 and not shots:
            error = "脚本执行完成但未产出验收截图，已按失败处理（请检查 shot-dir 权限）"
        if pack_name and ledger is not None:
            ledger.mark_attempt(pack_name, key, ok=False, shots_dir=shots_dir_rel, error=error, failed_step=failed_step)
        return {
            "ok": False,
            "platform": key,
            "status": "",
            "shots": relative_shots,
            "shot_paths": shots,
            "failed_step": failed_step,
            "error": error,
            "exit_code": code,
            "start_from": step,
            "no_nav": bool(no_nav),
            "duration_sec": elapsed,
            "stdout": stdout.strip(),
        }


def _parse_failed_step(stdout: str, *, fallback: str = "nav") -> str:
    """从脚本输出里定位最后一个进入的步骤（即失败点）。"""

    last = ""
    for match in _STEP_LINE.finditer(_as_text(stdout)):
        step = match.group(2)
        if step in DRAFT_STEPS:
            last = step
    return last or (fallback if fallback in DRAFT_STEPS else "nav")


# ---------------------------------------------------------------------------
# Phase 2 · 编排入口（API / CLI 共用）
# ---------------------------------------------------------------------------


def probe_environment(
    runner: Win32DraftRunner | None = None,
    *,
    output_root: Path | None = None,
    coords_store: CoordStore | None = None,
) -> dict[str, Any]:
    """本机草稿桥接能力探测（不触碰鼠标键盘）。"""

    store = coords_store or CoordStore()
    active = runner or Win32DraftRunner(output_root=output_root, coords_store=store)
    probe = active.probe(store)
    probe["output_root"] = str(Path(output_root) if output_root is not None else CREATOR_OUTPUT_DIR)
    probe["platforms_order"] = list(DRAFT_PLATFORMS)
    return probe


def save_draft(
    pack_name: str,
    platform: str,
    overrides: dict[str, Any] | None = None,
    *,
    part: int | None = None,
    start_from: str = "nav",
    no_nav: bool = False,
    runner: Win32DraftRunner | None = None,
    ledger: PublishingLedger | None = None,
    output_root: Path | None = None,
    coords_store: CoordStore | None = None,
) -> dict[str, Any]:
    """「存草稿」全流程编排：合规裁剪 → 坐标 → 执行 → 台账。

    只调用脚本的「暂存离开」步骤；成功返回 ``status="draft_saved"`` 与截图清单。
    """

    key = normalize_draft_platform(platform)
    base = Path(output_root) if output_root is not None else CREATOR_OUTPUT_DIR
    pack_dir = resolve_pack_dir(pack_name, base)
    manifest = _read_json(pack_dir / "manifest.json")
    payload = build_draft_payload(manifest, key, overrides, part=part)

    store = coords_store or CoordStore()
    coords = store.get(key)
    job = build_draft_job(payload, coords["coords"])

    active_ledger = ledger or PublishingLedger(output_root=base)
    active_runner = runner or Win32DraftRunner(output_root=base, coords_store=store)

    shot_dir = pack_dir / "draft_shots" / key
    result = active_runner.execute_draft(
        key,
        job,
        shot_dir,
        start_from=start_from,
        no_nav=no_nav,
        pack_name=pack_dir.name,
        ledger=active_ledger,
    )
    result["pack_name"] = pack_dir.name
    result["resolution"] = coords["resolution"]
    result["payload"] = {
        "platform": payload["platform"],
        "title": payload["title"],
        "body": payload["body"],
        "tags": payload["tags"],
        "images": payload["images"],
        "char_counts": payload["char_counts"],
    }
    result["publish_status"] = active_ledger.get(pack_dir.name)
    return result


__all__ = [
    "BASE_COORDS",
    "BASE_RESOLUTION",
    "COORDS_FILE",
    "COORD_KEYS",
    "CREATOR_OUTPUT_DIR",
    "DRAFT_PLATFORMS",
    "DRAFT_STEPS",
    "DRAFT_URLS",
    "KNOWN_RESOLUTIONS",
    "LEDGER_FILE",
    "MAX_IMAGES",
    "MAX_TAGS",
    "PLATFORMS",
    "PLATFORM_LABELS",
    "PLATFORM_STATE_FIELDS",
    "PublishingLedger",
    "SHOT_SUFFIXES",
    "STATUSES",
    "STATUS_LABELS",
    "SocialBridgeError",
    "WINDOW_KEYWORDS",
    "Win32DraftRunner",
    "CoordStore",
    "blank_platform_state",
    "build_copy_snippet",
    "build_draft_job",
    "build_draft_payload",
    "canonical_platform",
    "list_pack_dirs",
    "locate_draft_script",
    "normalize_draft_platform",
    "probe_environment",
    "relative_to_root",
    "resolve_pack_dir",
    "resolve_shot_path",
    "save_draft",
    "select_tags",
]

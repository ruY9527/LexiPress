"""LexiPress 全局配置加载。

职责：
1. 定位项目根目录，读取 `config/settings.yaml` 与 `config/feeds.yaml`。
2. 读取 `.env`（python-dotenv），并把 `LLM_API_KEY` 等环境变量优先级置于 YAML 之上。
3. 提供路径常量与统一的可变配置对象，供采集器 / 解析器 / 构建器 / 后台共享。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import yaml
from dotenv import load_dotenv

from .models import SourceConfig, SourceType
from .runtime_paths import (
    bootstrap_user_home,
    get_bundle_root,
    get_runtime_mode,
    get_user_data_root,
    is_frozen,
)

# ---------------------------------------------------------------------------
# 路径（v3.1：只读程序资源 与 可写用户数据 彻底解耦）
#
# 源码态（未冻结且未设 LEXIPRESS_HOME）下：
#     BUNDLE_ROOT == USER_DATA_ROOT == 项目根目录
# 因此下方全部常量与 v3.0 的 `ROOT_DIR / subdir` 完全一致，100% 向后兼容。
#
# 冻结态（PyInstaller 安装包 / 便携版）下：
#     BUNDLE_ROOT   = sys._MEIPASS（只读，随安装目录分发）
#     USER_DATA_ROOT = %LOCALAPPDATA%\LexiPress 或 exe 同级目录（便携）
# ---------------------------------------------------------------------------

#: 只读程序资源根目录（templates / 默认 config / wordlists / assets）
BUNDLE_ROOT = get_bundle_root()
#: 可写用户数据根目录（配置副本 / 数据库 / 素材包 / 日志 / dist）
USER_DATA_ROOT = get_user_data_root()
#: 向后兼容别名：v3.0 及更早版本中的项目根目录语义（源码态恒等于源码根）
ROOT_DIR = BUNDLE_ROOT

# ---- 只读资源 ----
TEMPLATES_DIR = BUNDLE_ROOT / "templates"
SITE_TEMPLATES_DIR = TEMPLATES_DIR / "site"
ADMIN_TEMPLATES_DIR = TEMPLATES_DIR / "admin"
STATIC_SRC_DIR = TEMPLATES_DIR / "site" / "static"
WORDLISTS_DIR = BUNDLE_ROOT / "data" / "wordlists"
ASSETS_DIR = BUNDLE_ROOT / "assets"

# ---- 可写用户数据 ----
CONFIG_DIR = USER_DATA_ROOT / "config"
DATA_DIR = USER_DATA_ROOT / "data"
PARSED_DIR = DATA_DIR / "parsed"
DIST_DIR = USER_DATA_ROOT / "dist"
LOG_DIR = USER_DATA_ROOT / "logs"
OUTPUT_DIR = USER_DATA_ROOT / "output"

AUDIO_DIR = DATA_DIR / "audio"
MEDIA_DIR = DATA_DIR / "media"
DICT_CACHE_FILE = DATA_DIR / "dict_cache.json"
KNOWN_WORDS_FILE = DATA_DIR / "known_words.txt"

SETTINGS_FILE = CONFIG_DIR / "settings.yaml"
FEEDS_FILE = CONFIG_DIR / "feeds.yaml"
INDEX_FILE = DATA_DIR / "index.json"
DB_FILE = DATA_DIR / "lexipress.db"

#: `.env` 搜索顺序（用户数据目录优先，源码目录兜底以兼容既有开发习惯）
ENV_CANDIDATES: tuple[Path, ...] = tuple(
    dict.fromkeys((USER_DATA_ROOT / ".env", BUNDLE_ROOT / ".env"))
)


def ensure_dirs() -> None:
    """确保运行所需的可写目录存在（安装态下写入 USER_DATA_ROOT，不碰 Program Files）。"""

    for d in (CONFIG_DIR, DATA_DIR, PARSED_DIR, DIST_DIR, LOG_DIR, AUDIO_DIR, MEDIA_DIR):
        d.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# 配置对象
# ---------------------------------------------------------------------------


@dataclass
class SiteConfig:
    title: str = "LexiPress"
    subtitle: str = "Curated English Reading Studio"
    description: str = ""
    base_url: str = "/LexiPress"
    articles_per_page: int = 12
    default_theme: str = "paper"
    author: str = "LexiPress Studio"
    public_origin: str = ""
    tutor_transport: Literal["disabled", "local_preview", "same_origin"] = "local_preview"

    @property
    def normalized_base_url(self) -> str:
        """`/LexiPress` 形态：无末尾斜杠；空串代表根路径。"""

        b = (self.base_url or "").strip()
        if not b:
            return ""
        if not b.startswith("/"):
            b = "/" + b
        return b.rstrip("/")


@dataclass
class HarvesterConfig:
    max_concurrency: int = 5
    request_timeout_sec: int = 15
    max_retries: int = 2
    freshness_hours: int = 72
    min_word_count: int = 500
    max_word_count: int = 4500
    ideal_word_range: tuple[int, int] = (800, 2800)
    daily_publish_limit: int = 3
    per_source_limit: int = 12
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
    accept_language: str = "en-US,en;q=0.9"
    proxy: str = ""
    score_weight_source: float = 4.0
    score_weight_freshness: float = 3.0
    score_weight_length: float = 3.0

    def headers(self) -> dict[str, str]:
        return {
            "User-Agent": self.user_agent,
            "Accept-Language": self.accept_language,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }


@dataclass
class LLMConfig:
    enabled: bool = True
    base_url: str = "https://api.deepseek.com/v1"
    model: str = "deepseek-chat"
    temperature: float = 0.3
    translate_batch_size: int = 10
    max_retries: int = 2
    max_input_words: int = 3500
    vocab_min: int = 10
    vocab_max: int = 15
    sentence_min: int = 3
    sentence_max: int = 5
    api_key: str = ""
    currency: str = "CNY"
    price_input_per_1m: float = 1.0
    price_output_per_1m: float = 2.0
    profile: str = "editorial"
    translate_model: str = ""

    @property
    def currency_symbol(self) -> str:
        """把货币代码映射成展示符号（未知代码原样返回）。"""

        return {"CNY": "¥", "RMB": "¥", "USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥"}.get(
            (self.currency or "").upper(), (self.currency or "").upper()
        )

    def estimate_cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        """按百万 token 单价估算成本，保留 6 位小数避免浮点尾巴。"""

        cost = (prompt_tokens or 0) / 1_000_000 * (self.price_input_per_1m or 0.0)
        cost += (completion_tokens or 0) / 1_000_000 * (self.price_output_per_1m or 0.0)
        return round(cost, 6)

    @property
    def usable(self) -> bool:
        """是否真的可以走 LLM：开关打开且确实有 key。"""

        return bool(self.enabled and self.api_key.strip())


@dataclass
class TutorConfig:
    enabled: bool = True
    max_question_chars: int = 1200
    max_articles: int = 5
    max_input_chars: int = 24000
    max_output_tokens: int = 1800
    timeout_sec: int = 45
    max_concurrency: int = 2
    max_retries: int = 1


@dataclass
class AdminConfig:
    host: str = "127.0.0.1"
    port: int = 8088


@dataclass
class MediaConfig:
    """v2.6 Phase 1 · 媒体图片本地化配置（零新增构建期依赖）。"""

    enabled: bool = True
    max_images_per_article: int = 8
    max_width_px: int = 1440
    max_file_kb: int = 450
    quality: int = 82
    timeout_sec: int = 15


@dataclass
class TTSConfig:
    """神经语音播客配置（v2.2 NeuralPodcastTTS）。"""

    enabled: bool = True
    voice: str = "en-US-AndrewMultilingualNeural"
    rate: str = "+0%"
    output_subdir: str = "audio"
    public_audio_base_url: str = ""
    paragraph_pause_sec: float = 0.45

    def voice_options(self) -> list[dict[str, str]]:
        """后台音色下拉候选（多语言神经音色，覆盖男/女声）。"""

        return [
            {"id": "en-US-AndrewMultilingualNeural", "label": "Andrew · 沉稳男声（多语言）"},
            {"id": "en-US-AvaMultilingualNeural", "label": "Ava · 清亮女声（多语言）"},
            {"id": "en-US-EmmaMultilingualNeural", "label": "Emma · 温和女声（多语言）"},
            {"id": "en-US-BrianMultilingualNeural", "label": "Brian · 播客男声（多语言）"},
            {"id": "en-GB-RyanNeural", "label": "Ryan · 英式男声"},
            {"id": "en-GB-SoniaNeural", "label": "Sonia · 英式女声"},
        ]


@dataclass
class CreatorBrandConfig:
    """v3.2 · 卡片/PDF 品牌落款与超 18 图拆分策略。"""

    brand_name: str = "LexiPress"
    brand_subtitle: str = "每日外刊双语精读"
    footer_note: str = "仅供个人学习交流"
    overflow_mode: Literal["auto", "compact", "none"] = "auto"
    card_theme: str = "apple-minimal"
    ffmpeg_path: str = ""


@dataclass
class AutopilotConfig:
    """v3.3 · Daily Autopilot 定时调度与战报通知配置（Webhook URL 存 .env，绝不落 YAML）。"""

    enabled: bool = False
    time: str = "08:00"
    top: int = 5
    max_per_source: int = 2
    push: bool = False
    audio_mode: str = "both"
    template: str = "apple-minimal"
    pdf_notes: bool = False
    notify_desktop: bool = True
    notify_webhook: bool = False
    webhook_provider: str = "generic"
    weekly_enabled: bool = False
    weekly_day: str = "SUN"
    weekly_time: str = "20:00"
    weekly_top: int = 6
    weekly_days: int = 7


@dataclass
class Settings:
    site: SiteConfig = field(default_factory=SiteConfig)
    harvester: HarvesterConfig = field(default_factory=HarvesterConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    tutor: TutorConfig = field(default_factory=TutorConfig)
    admin: AdminConfig = field(default_factory=AdminConfig)
    tts: TTSConfig = field(default_factory=TTSConfig)
    media: MediaConfig = field(default_factory=MediaConfig)
    creator_brand: CreatorBrandConfig = field(default_factory=CreatorBrandConfig)
    autopilot: AutopilotConfig = field(default_factory=AutopilotConfig)

    @property
    def base_url(self) -> str:
        return self.site.normalized_base_url


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        return {}
    return data


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _clamp_int(value: Any, default: int, *, low: int, high: int) -> int:
    """整型配置读取 + 区间夹取：非法值回退默认值，越界值收敛到 `[low, high]`。"""

    parsed = _as_int(value, default)
    return max(low, min(high, parsed))


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


@lru_cache(maxsize=1)
def load_settings(reload: bool = False) -> Settings:
    """加载全局配置（进程内缓存，`reload=True` 强制重读）。"""

    if reload:
        load_settings.cache_clear()

    # 用户数据目录的 .env 优先；源码目录 .env 作为兼容兜底（同一路径时只会实际加载一次）。
    for env_file in ENV_CANDIDATES:
        if env_file.is_file():
            load_dotenv(env_file, override=False)

    raw = _read_yaml(SETTINGS_FILE)
    site_raw = raw.get("site") or {}
    harv_raw = raw.get("harvester") or {}
    llm_raw = raw.get("llm") or {}
    tutor_raw = raw.get("tutor") or {}
    admin_raw = raw.get("admin") or {}
    tts_raw = raw.get("tts") or {}
    media_raw = raw.get("media") or {}
    brand_raw = raw.get("creator_brand") or {}
    autopilot_raw = raw.get("autopilot") or {}

    site = SiteConfig(
        title=str(site_raw.get("title", "LexiPress")),
        subtitle=str(site_raw.get("subtitle", "Curated English Reading Studio")),
        description=str(site_raw.get("description", "")),
        base_url=str(site_raw.get("base_url", "/LexiPress") or ""),
        articles_per_page=_clamp_int(site_raw.get("articles_per_page"), 12, low=6, high=60),
        default_theme=str(site_raw.get("default_theme", "paper")),
        author=str(site_raw.get("author", "LexiPress Studio")),
        public_origin=str(site_raw.get("public_origin", "") or "").rstrip("/"),
        tutor_transport=str(site_raw.get("tutor_transport", "local_preview")),
    )
    if site.tutor_transport not in ("disabled", "local_preview", "same_origin"):
        raise ValueError("site.tutor_transport 必须为 disabled/local_preview/same_origin")
    if site.public_origin:
        origin = urlsplit(site.public_origin)
        if origin.scheme not in ("http", "https") or not origin.netloc or origin.username or origin.password or origin.path or origin.query or origin.fragment:
            raise ValueError("site.public_origin 必须为不含凭据、路径、查询和片段的 HTTP(S) origin")

    ideal = harv_raw.get("ideal_word_range") or [800, 2800]
    try:
        ideal_range = (int(ideal[0]), int(ideal[1]))
    except (TypeError, ValueError, IndexError):
        ideal_range = (800, 2800)

    weights = harv_raw.get("score_weights") or {}
    harvester = HarvesterConfig(
        max_concurrency=_as_int(harv_raw.get("max_concurrency"), 5),
        request_timeout_sec=_as_int(harv_raw.get("request_timeout_sec"), 15),
        max_retries=_as_int(harv_raw.get("max_retries"), 2),
        freshness_hours=_as_int(harv_raw.get("freshness_hours"), 72),
        min_word_count=_as_int(harv_raw.get("min_word_count"), 500),
        max_word_count=_as_int(harv_raw.get("max_word_count"), 4500),
        ideal_word_range=ideal_range,
        daily_publish_limit=_as_int(harv_raw.get("daily_publish_limit"), 3),
        per_source_limit=_as_int(harv_raw.get("per_source_limit"), 12),
        user_agent=str(harv_raw.get("user_agent", HarvesterConfig.user_agent)),
        accept_language=str(harv_raw.get("accept_language", "en-US,en;q=0.9")),
        proxy=str(harv_raw.get("proxy", "") or ""),
        score_weight_source=_as_float(weights.get("source_weight"), 4.0),
        score_weight_freshness=_as_float(weights.get("freshness"), 3.0),
        score_weight_length=_as_float(weights.get("length_fit"), 3.0),
    )

    vocab_target = llm_raw.get("vocab_target") or [10, 15]
    sent_target = llm_raw.get("sentence_target") or [3, 5]
    try:
        vmin, vmax = int(vocab_target[0]), int(vocab_target[1])
    except (TypeError, ValueError, IndexError):
        vmin, vmax = 10, 15
    try:
        smin, smax = int(sent_target[0]), int(sent_target[1])
    except (TypeError, ValueError, IndexError):
        smin, smax = 3, 5

    llm_profile = str(llm_raw.get("profile", "editorial") or "editorial").strip().lower()
    if llm_profile not in ("editorial", "ielts_toefl", "kaoyan", "briefing"):
        llm_profile = "editorial"
    llm = LLMConfig(
        enabled=bool(llm_raw.get("enabled", True)),
        base_url=os.getenv("LLM_BASE_URL") or str(llm_raw.get("base_url", "https://api.deepseek.com/v1")),
        model=os.getenv("LLM_MODEL") or str(llm_raw.get("model", "deepseek-chat")),
        temperature=_as_float(llm_raw.get("temperature"), 0.3),
        translate_batch_size=_as_int(llm_raw.get("translate_batch_size"), 10),
        max_retries=_as_int(llm_raw.get("max_retries"), 2),
        max_input_words=_as_int(llm_raw.get("max_input_words"), 3500),
        vocab_min=vmin,
        vocab_max=vmax,
        sentence_min=smin,
        sentence_max=smax,
        api_key=(os.getenv("LLM_API_KEY") or "").strip(),
        currency=str(llm_raw.get("currency", "CNY") or "CNY"),
        price_input_per_1m=_as_float(llm_raw.get("price_input_per_1m"), 1.0),
        price_output_per_1m=_as_float(llm_raw.get("price_output_per_1m"), 2.0),
        profile=llm_profile,
        translate_model=(os.getenv("LLM_TRANSLATE_MODEL") or str(llm_raw.get("translate_model", "") or "")).strip(),
    )

    tutor = TutorConfig(
        enabled=bool(tutor_raw.get("enabled", True)),
        max_question_chars=_as_int(tutor_raw.get("max_question_chars"), 1200),
        max_articles=_as_int(tutor_raw.get("max_articles"), 5),
        max_input_chars=_as_int(tutor_raw.get("max_input_chars"), 24000),
        max_output_tokens=_as_int(tutor_raw.get("max_output_tokens"), 1800),
        timeout_sec=_as_int(tutor_raw.get("timeout_sec"), 45),
        max_concurrency=_as_int(tutor_raw.get("max_concurrency"), 2),
        max_retries=_as_int(tutor_raw.get("max_retries"), 1),
    )
    if not (1 <= tutor.max_articles <= 5 and tutor.max_question_chars > 0 and tutor.max_input_chars > 0 and tutor.max_output_tokens > 0 and tutor.timeout_sec > 0 and tutor.max_concurrency > 0 and 0 <= tutor.max_retries <= 1):
        raise ValueError("tutor 限制配置无效")

    admin = AdminConfig(
        host=os.getenv("ADMIN_HOST") or str(admin_raw.get("host", "127.0.0.1")),
        port=_as_int(os.getenv("ADMIN_PORT"), _as_int(admin_raw.get("port"), 8088)),
    )

    tts = TTSConfig(
        enabled=bool(tts_raw.get("enabled", True)),
        voice=str(tts_raw.get("voice", "en-US-AndrewMultilingualNeural") or "en-US-AndrewMultilingualNeural"),
        rate=str(tts_raw.get("rate", "+0%") or "+0%"),
        output_subdir=str(tts_raw.get("output_subdir", "audio") or "audio").strip("/\\") or "audio",
        public_audio_base_url=str(tts_raw.get("public_audio_base_url", "") or "").rstrip("/"),
        paragraph_pause_sec=_as_float(tts_raw.get("paragraph_pause_sec"), 0.45),
    )
    if tts.public_audio_base_url:
        origin = urlsplit(tts.public_audio_base_url)
        if origin.scheme not in ("http", "https") or not origin.netloc or origin.username or origin.password:
            raise ValueError("tts.public_audio_base_url 必须为不含凭据的 HTTP(S) 地址")

    media = MediaConfig(
        enabled=bool(media_raw.get("enabled", True)),
        max_images_per_article=max(0, _as_int(media_raw.get("max_images_per_article"), 8)),
        max_width_px=max(320, _as_int(media_raw.get("max_width_px"), 1440)),
        max_file_kb=max(32, _as_int(media_raw.get("max_file_kb"), 450)),
        quality=min(95, max(30, _as_int(media_raw.get("quality"), 82))),
        timeout_sec=max(1, _as_int(media_raw.get("timeout_sec"), 15)),
    )

    overflow_mode = str(brand_raw.get("overflow_mode", "auto") or "auto").strip().lower()
    if overflow_mode not in ("auto", "compact", "none"):
        overflow_mode = "auto"
    creator_brand = CreatorBrandConfig(
        brand_name=str(brand_raw.get("brand_name", "LexiPress") or "LexiPress"),
        brand_subtitle=str(brand_raw.get("brand_subtitle", "每日外刊双语精读") or "每日外刊双语精读"),
        footer_note=str(brand_raw.get("footer_note", "仅供个人学习交流") or "仅供个人学习交流"),
        overflow_mode=overflow_mode,  # type: ignore[arg-type]
        card_theme=str(brand_raw.get("card_theme", "apple-minimal") or "apple-minimal"),
        ffmpeg_path=str(brand_raw.get("ffmpeg_path", "") or "").strip(),
    )

    ap_audio = str(autopilot_raw.get("audio_mode", "both") or "both").strip().lower()
    if ap_audio not in ("none", "en", "zh", "both"):
        ap_audio = "both"
    ap_provider = str(autopilot_raw.get("webhook_provider", "generic") or "generic").strip().lower()
    if ap_provider not in ("generic", "feishu", "dingtalk", "wecom", "telegram"):
        ap_provider = "generic"
    ap_time = str(autopilot_raw.get("time", "08:00") or "08:00").strip()
    ap_weekly_day = str(autopilot_raw.get("weekly_day", "SUN") or "SUN").strip().upper()
    if ap_weekly_day not in ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"):
        ap_weekly_day = "SUN"
    ap_weekly_time = str(autopilot_raw.get("weekly_time", "20:00") or "20:00").strip()
    autopilot = AutopilotConfig(
        enabled=bool(autopilot_raw.get("enabled", False)),
        time=ap_time,
        top=_clamp_int(autopilot_raw.get("top"), 5, low=1, high=20),
        max_per_source=_clamp_int(autopilot_raw.get("max_per_source"), 2, low=1, high=10),
        push=bool(autopilot_raw.get("push", False)),
        audio_mode=ap_audio,
        template=str(autopilot_raw.get("template", "apple-minimal") or "apple-minimal"),
        pdf_notes=bool(autopilot_raw.get("pdf_notes", False)),
        notify_desktop=bool(autopilot_raw.get("notify_desktop", True)),
        notify_webhook=bool(autopilot_raw.get("notify_webhook", False)),
        webhook_provider=ap_provider,
        weekly_enabled=bool(autopilot_raw.get("weekly_enabled", False)),
        weekly_day=ap_weekly_day,
        weekly_time=ap_weekly_time,
        weekly_top=_clamp_int(autopilot_raw.get("weekly_top"), 6, low=3, high=10),
        weekly_days=_clamp_int(autopilot_raw.get("weekly_days"), 7, low=3, high=14),
    )

    return Settings(
        site=site,
        harvester=harvester,
        llm=llm,
        tutor=tutor,
        admin=admin,
        tts=tts,
        media=media,
        creator_brand=creator_brand,
        autopilot=autopilot,
    )


# ---------------------------------------------------------------------------
# feeds.yaml 读写
# ---------------------------------------------------------------------------


def load_feeds() -> list[SourceConfig]:
    """读取 `config/feeds.yaml` 中的源列表。"""

    raw = _read_yaml(FEEDS_FILE)
    items = raw.get("sources") or []
    sources: list[SourceConfig] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            src = SourceConfig(**item)
        except Exception:  # noqa: BLE001 - 单条坏配置不应阻断整体加载
            continue
        if src.id in seen:
            continue
        seen.add(src.id)
        sources.append(src)
    return sources


def _source_to_yaml_dict(src: SourceConfig) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": src.id,
        "name": src.name,
        "type": src.type.value,
        "url": src.url,
        "category": src.category,
        "weight": round(float(src.weight), 4),
        "enabled": bool(src.enabled),
    }
    if src.type is SourceType.HACKERNEWS:
        data["min_score"] = src.min_score
        data["limit"] = src.limit
    return data


def save_feeds(sources: list[SourceConfig]) -> None:
    """原子写回 `config/feeds.yaml`（保留文件头注释）。"""

    header = (
        "# LexiPress 外刊源配置\n"
        "# type: rss | hackernews\n"
        "# 每个源均由 src/harvester 下的同名适配器接管；此文件与本地 SQLite sources 表双向同步。\n"
        "# 本文件由 LexiPress Admin 自动维护，手工编辑同样生效。\n\n"
    )
    payload = {"sources": [_source_to_yaml_dict(s) for s in sources]}
    text = header + yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)
    tmp = FEEDS_FILE.with_suffix(".yaml.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, FEEDS_FILE)


def atomic_write_text(path: Path, text: str) -> None:
    """原子落盘：先写 `.tmp` 再 `os.replace()`。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def atomic_write_json(path: Path, payload: Any) -> None:
    """原子写入 JSON。"""

    import json

    text = json.dumps(payload, ensure_ascii=False, indent=2)
    atomic_write_text(path, text + "\n")

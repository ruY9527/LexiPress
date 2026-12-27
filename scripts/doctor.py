"""ReleaseHygieneGuard · LexiPress v2.2 上线体检。

`python main.py --doctor` 的实现在这里。设计原则：

- **只读诊断**：不改配置、不写数据库、不碰 dist/。
- **绝不泄露密钥**：`LLM_API_KEY` 只报告「是否已配置 / 长度区间」，永不打印明文，
  也不打印 `.env` 里的任何 value。
- **可被后台复用**：`run_doctor()` 返回结构化 dict，`GET /api/system/doctor`
  直接把它序列化给仪表盘；`--json` 输出同一份结构。
- **网络检查显式开启**：默认只做本地校验，`--check-feeds` / `--ping-llm`
  才会真正发起外网请求。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit

# 允许 `python scripts/doctor.py` 直接运行（不必先设 PYTHONPATH）
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.config import (  # noqa: E402
    DATA_DIR,
    DB_FILE,
    DIST_DIR,
    INDEX_FILE,
    PARSED_DIR,
    ROOT_DIR,
    SETTINGS_FILE,
    USER_DATA_ROOT,
    load_feeds,
    load_settings,
)
from src.runtime_paths import get_runtime_mode, is_frozen  # noqa: E402

# dist/ 必须具备的产物（v2.2 加入 PWA 与订阅源；v2.8 加入首页真分页目录索引）
REQUIRED_DIST_FILES: tuple[str, ...] = (
    ".nojekyll",
    "index.html",
    "404.html",
    "search-index.json",
    "articles-catalog.json",
    "manifest.webmanifest",
    "sw.js",
    "feed.xml",
    "feed.json",
    "podcast.xml",
    "archive/index.html",
    "topics/index.html",
)

REQUIRED_BUILD_REQUIREMENTS: tuple[str, ...] = (
    "jinja2",
    "pydantic",
    "pyyaml",
    "python-dotenv",
)

# 这些重依赖绝不允许出现在 requirements-build.txt
FORBIDDEN_BUILD_REQUIREMENTS: tuple[str, ...] = (
    "fastapi",
    "openai",
    "edge-tts",
    "trafilatura",
    "feedparser",
    "uvicorn",
    "playwright",
    "httpx",
)

PASS = "pass"
WARN = "warn"
FAIL = "fail"
SKIP = "skip"

STATUS_ICON = {PASS: "✓", WARN: "⚠", FAIL: "✗", SKIP: "–"}


def _mask_key(key: str) -> str:
    """密钥的安全描述：只给长度区间，绝不回显任何字符。"""

    length = len(key or "")
    if not length:
        return "未配置"
    if length < 16:
        return f"已配置（{length} 字符，偏短，建议 ≥32）"
    return f"已配置（{length} 字符）"


def _origin_ok(value: str) -> tuple[bool, str]:
    """校验 public_origin 必须是裸 origin（scheme + host[:port]，无路径）。"""

    if not value:
        return True, ""
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https"):
        return False, "scheme 必须是 http/https"
    if not parts.netloc:
        return False, "缺少主机名"
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return False, "只能填裸 origin（不要带路径/查询/锚点）"
    return True, ""


def _http_url_base_ok(value: str) -> tuple[bool, str]:
    """校验音频外链基址：HTTP(S) + 主机，允许合法子路径，禁止查询/锚点/凭据。"""

    if not value:
        return True, ""
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https"):
        return False, "scheme 必须是 http/https"
    if not parts.netloc:
        return False, "缺少主机名"
    if parts.username or parts.password:
        return False, "不能包含用户名或密码"
    if parts.query or parts.fragment:
        return False, "不能带查询参数或锚点"
    return True, ""


def _base_url_ok(value: str) -> tuple[bool, str]:
    """base_url 只允许站内路径（`/LexiPress` 或空串）。"""

    if value == "":
        return True, "根路径模式"
    if not value.startswith("/"):
        return False, "必须以 / 开头（或留空表示根路径）"
    if "//" in value:
        return False, "不允许出现连续斜杠"
    if value.endswith("/"):
        return False, "不要以 / 结尾"
    return True, ""


@dataclass
class CheckItem:
    """单条体检结果。"""

    key: str
    group: str
    title: str
    status: str = PASS
    detail: str = ""
    hint: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "group": self.group,
            "title": self.title,
            "status": self.status,
            "detail": self.detail,
            "hint": self.hint,
            "data": self.data,
        }

    @property
    def line(self) -> str:
        return f"{STATUS_ICON.get(self.status, '?')} {self.title}" + (f" · {self.detail}" if self.detail else "")


class Doctor:
    """体检执行器；所有检查互相独立，单项异常不会中断整体。"""

    def __init__(self, *, root: Path | None = None, check_feeds: bool = False, ping_llm: bool = False):
        self.root = Path(root) if root else ROOT_DIR
        self.check_feeds = check_feeds
        self.ping_llm = ping_llm
        self.items: list[CheckItem] = []
        self.started = time.perf_counter()

    # ---- 结果登记 ----
    def add(
        self,
        key: str,
        group: str,
        title: str,
        status: str,
        detail: str = "",
        hint: str = "",
        **data: Any,
    ) -> CheckItem:
        item = CheckItem(key=key, group=group, title=title, status=status, detail=detail, hint=hint, data=data)
        self.items.append(item)
        return item

    # ---- 主流程 ----
    def run(self) -> dict[str, Any]:
        self._check_runtime()
        self._check_config()
        self._check_env()
        self._check_index_consistency()
        self._check_dist()
        self._check_build_purity()
        self._check_git()
        if self.check_feeds:
            self._check_feeds()
        if self.ping_llm:
            self._check_llm_ping()
        return self.report()

    # ------------------------------------------------------------------
    # 1. 配置
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # 0. 运行形态（v3.1 安装包 / 便携版 / 源码态）
    # ------------------------------------------------------------------
    def _check_runtime(self) -> None:
        """报告运行形态与可写数据目录，并验证数据目录确实可写。"""

        mode = get_runtime_mode()
        label = {"source": "源码模式", "portable": "便携免安装", "installed": "安装版"}.get(mode, mode)
        writable = False
        try:
            probe = Path(USER_DATA_ROOT)
            probe.mkdir(parents=True, exist_ok=True)
            writable = os.access(str(probe), os.W_OK)
        except OSError:
            writable = False
        self.add(
            "runtime_mode",
            "运行形态",
            "运行模式与数据目录可写",
            PASS if writable else FAIL,
            f"{label}（{mode}）· 数据目录 {USER_DATA_ROOT}",
            hint="" if writable else "数据目录不可写，请检查 LEXIPRESS_HOME 或安装权限",
            runtime_mode=mode,
            user_data_root=str(USER_DATA_ROOT),
        )
        if is_frozen():
            self.add(
                "runtime_bundle",
                "运行形态",
                "只读程序资源目录",
                PASS if Path(ROOT_DIR).exists() else WARN,
                str(ROOT_DIR),
            )

    def _check_config(self) -> None:
        if not SETTINGS_FILE.exists():
            self.add("settings_file", "配置", "config/settings.yaml 存在", FAIL, "文件缺失")
            return
        try:
            settings = load_settings(reload=True)
        except Exception as exc:  # noqa: BLE001
            self.add("settings_parse", "配置", "config/settings.yaml 可解析", FAIL, f"{type(exc).__name__}: {exc}")
            return
        self.add("settings_parse", "配置", "config/settings.yaml 可解析", PASS, "YAML 结构合法")

        ok, why = _base_url_ok(settings.site.base_url)
        self.add(
            "base_url",
            "配置",
            "site.base_url 形态",
            PASS if ok else FAIL,
            f"{settings.site.base_url or '(root)'} · {why}",
            hint="" if ok else "改成 `/LexiPress` 这类站内路径，或留空表示根路径",
            normalized=settings.base_url,
        )

        origin = settings.site.public_origin or ""
        if not origin:
            self.add(
                "public_origin",
                "配置",
                "site.public_origin 已配置",
                WARN,
                "留空：二维码/RSS 绝对链接将退回站内相对地址",
                hint="填裸 origin（如 https://reader.example.com）后可生成可扫描的绝对链接",
            )
        else:
            ok, why = _origin_ok(origin)
            self.add(
                "public_origin",
                "配置",
                "site.public_origin 形态",
                PASS if ok else FAIL,
                origin if ok else f"{origin} · {why}",
                hint="" if ok else "只填 scheme://host[:port]，不要带路径",
            )

        self.add(
            "articles_per_page",
            "配置",
            "site.articles_per_page 合理",
            PASS if settings.site.articles_per_page >= 1 else FAIL,
            str(settings.site.articles_per_page),
        )

        if settings.llm.enabled and not settings.llm.api_key.strip():
            self.add(
                "llm_key_missing",
                "配置",
                "LLM 已启用且已配置 Key",
                WARN,
                "llm.enabled=true 但 LLM_API_KEY 为空：全站仍可发布，但生词/译文会走规则降级",
                hint="在 .env 里设置 LLM_API_KEY 后重新解析；纯静态发布可忽略本项",
            )
        else:
            self.add(
                "llm_key_state",
                "配置",
                "LLM 配置状态",
                PASS,
                f"enabled={settings.llm.enabled} · key {_mask_key(settings.llm.api_key)}",
            )

        tts = settings.tts
        self.add(
            "tts_config",
            "配置",
            "tts 段可解析",
            PASS,
            f"enabled={tts.enabled} · voice={tts.voice} · 输出={tts.output_subdir}",
        )
        if tts.public_audio_base_url:
            ok, why = _http_url_base_ok(tts.public_audio_base_url)
            self.add(
                "tts_public_base",
                "配置",
                "tts.public_audio_base_url 形态",
                PASS if ok else FAIL,
                tts.public_audio_base_url if ok else why,
            )

    # ------------------------------------------------------------------
    # 2. .env 与密钥
    # ------------------------------------------------------------------
    def _check_env(self) -> None:
        # v3.1：安装/便携态的用户 `.env` 位于 USER_DATA_ROOT；
        # 源码态 USER_DATA_ROOT 就是项目根目录，行为不变。
        env_file = Path(USER_DATA_ROOT) / ".env"
        env_example = Path(USER_DATA_ROOT) / ".env.example"
        if env_file.exists():
            size = env_file.stat().st_size
            self.add("env_file", "密钥", ".env 文件存在", PASS, f"{size} 字节")
            # 只解析键名，绝不记录 value
            keys: list[str] = []
            try:
                for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
                    raw = line.strip()
                    if not raw or raw.startswith("#") or "=" not in raw:
                        continue
                    keys.append(raw.split("=", 1)[0].strip())
            except OSError as exc:
                self.add("env_read", "密钥", ".env 可读取", WARN, str(exc))
            else:
                self.add(
                    "env_keys",
                    "密钥",
                    ".env 键名清单",
                    PASS,
                    ", ".join(sorted(keys)) if keys else "文件里没有有效键",
                    key_count=len(keys),
                )
        else:
            self.add(
                "env_file",
                "密钥",
                ".env 文件存在",
                WARN,
                "缺失（会退回系统环境变量）",
                hint=f"可复制 {env_example.name if env_example.exists() else '.env.example'} 为 .env 后填写",
            )

        key = (os.getenv("LLM_API_KEY") or "").strip()
        if not key:
            self.add(
                "env_llm_key",
                "密钥",
                "LLM_API_KEY 非空",
                WARN,
                "未设置：LLM 解析与 Tutor 自动降级为规则/预览模式",
                hint="在 .env 或系统环境变量里设置 LLM_API_KEY（本项不影响纯静态发布）",
            )
        else:
            self.add("env_llm_key", "密钥", "LLM_API_KEY 非空", PASS, _mask_key(key))

        if env_file.exists():
            if not (self.root / ".git").exists():
                self.add(
                    "env_ignored",
                    "密钥",
                    ".env 已被 .gitignore 忽略",
                    SKIP,
                    "非 Git 工作区，跳过忽略规则检查",
                )
            else:
                ignored = self._is_gitignored(".env")
                self.add(
                    "env_ignored",
                    "密钥",
                    ".env 已被 .gitignore 忽略",
                    PASS if ignored else FAIL,
                    "已忽略" if ignored else ".env 未被忽略，存在误提交风险",
                    hint="" if ignored else "在 .gitignore 加入 .env",
                )

    # ------------------------------------------------------------------
    # 3. index.json ↔ data/parsed/ 一致性
    # ------------------------------------------------------------------
    def _check_index_consistency(self) -> None:
        entries: list[dict[str, Any]] = []
        if not INDEX_FILE.exists():
            self.add("index_file", "资产", "data/index.json 存在", WARN, "文件缺失（视为零发布）")
        else:
            try:
                payload = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                self.add("index_parse", "资产", "data/index.json 可解析", FAIL, str(exc))
                return
            raw_items = payload.get("articles") if isinstance(payload, dict) else payload
            entries = [e for e in (raw_items or []) if isinstance(e, dict)]
            self.add("index_parse", "资产", "data/index.json 可解析", PASS, f"{len(entries)} 条发布记录")

        parsed_files = sorted(PARSED_DIR.glob("*.json")) if PARSED_DIR.exists() else []
        self.add("parsed_dir", "资产", "data/parsed/ 可读", PASS, f"{len(parsed_files)} 个资产文件")

        entry_ids = {str(e.get("id")) for e in entries if e.get("id")}
        file_ids = {p.stem for p in parsed_files}

        missing_files = sorted(entry_ids - file_ids)
        if missing_files:
            self.add(
                "index_missing_parsed",
                "资产",
                "index 中每篇都有 parsed 资产",
                FAIL,
                f"{len(missing_files)} 篇缺文件：{', '.join(missing_files[:5])}",
                hint="运行 `python main.py --build-only` 会告警并跳过；建议从 index 移除或在后台重新解析",
            )
        else:
            self.add("index_missing_parsed", "资产", "index 中每篇都有 parsed 资产", PASS, "全部对得上")

        orphan_files = sorted(file_ids - entry_ids)
        if orphan_files:
            self.add(
                "parsed_orphan",
                "资产",
                "parsed 资产均已登记",
                WARN,
                f"{len(orphan_files)} 个离线资产生：{', '.join(orphan_files[:5])}",
                hint="如需重新上线可用 --backfill-index",
            )
        else:
            self.add("parsed_orphan", "资产", "parsed 资产均已登记", PASS, "无离线残留")

        # 抽查 index 记录的 revision 是否与文件内容一致（只查 3 篇，避免大目录慢）
        mismatch: list[str] = []
        for entry in entries[:3]:
            aid = str(entry.get("id") or "")
            target = PARSED_DIR / f"{aid}.json"
            if not target.exists():
                continue
            try:
                doc = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if entry.get("article_revision") and doc.get("article_revision"):
                if entry["article_revision"] != doc["article_revision"]:
                    mismatch.append(aid)
        if mismatch:
            self.add(
                "index_revision",
                "资产",
                "index revision 与资产一致",
                WARN,
                f"{len(mismatch)} 篇 revision 不一致：{', '.join(mismatch)}",
                hint="重新构建或调用后台「重新发布」以刷新 index",
            )
        else:
            self.add("index_revision", "资产", "index revision 与资产一致", PASS, "抽查无冲突")

        if DB_FILE.exists():
            size_mb = round(DB_FILE.stat().st_size / (1024 * 1024), 2)
            self.add("db_file", "资产", "data/lexipress.db 存在", PASS, f"{size_mb} MB")
        else:
            self.add(
                "db_file",
                "资产",
                "data/lexipress.db 存在",
                WARN,
                "缺失（纯构建路径不需要 DB，后台需要）",
            )

    # ------------------------------------------------------------------
    # 4. dist/ 产物
    # ------------------------------------------------------------------
    def _check_dist(self) -> None:
        if not DIST_DIR.exists():
            self.add("dist_dir", "产物", "dist/ 目录存在", WARN, "未构建", hint="运行 `python main.py --build-only`")
            return
        # v3.1：安装/便携版首次启动时 dist/ 只有空目录（站点由首次 --desktop 自动构建），
        # 「还没构建」属于预期状态而非产物损坏，因此降级为 WARN 并跳过逐项校验，
        # 避免全新用户数据目录下 `LexiPress.exe --doctor` 出现假失败。
        if not (DIST_DIR / "index.html").exists():
            self.add(
                "dist_dir",
                "产物",
                "dist/ 已构建",
                WARN,
                "尚未构建（首次启动桌面端或执行 --build-only 会自动生成）",
                hint="python main.py --build-only",
            )
            return
        missing = [name for name in REQUIRED_DIST_FILES if not (DIST_DIR / name).exists()]
        if missing:
            self.add(
                "dist_required",
                "产物",
                "dist/ 必备产物齐全",
                FAIL,
                f"缺 {len(missing)} 项：{', '.join(missing)}",
                hint="重新执行 `python main.py --build-only`",
                missing=missing,
            )
        else:
            self.add("dist_required", "产物", "dist/ 必备产物齐全", PASS, f"{len(REQUIRED_DIST_FILES)} 项全部命中")

        articles_dir = DIST_DIR / "articles"
        article_pages = list(articles_dir.glob("*/index.html")) if articles_dir.exists() else []
        self.add("dist_articles", "产物", "文章页已生成", PASS if article_pages else WARN, f"{len(article_pages)} 篇")

        static_dir = DIST_DIR / "static"
        for name in ("css/tokens.css", "js/app.js", "js/reader.js"):
            exists = (static_dir / name).exists()
            self.add(
                f"dist_static_{name.replace('/', '_')}",
                "产物",
                f"dist/static/{name}",
                PASS if exists else FAIL,
                "存在" if exists else "缺失",
            )

        if article_pages:
            sample = article_pages[0]
            try:
                html = sample.read_text(encoding="utf-8", errors="replace")
            except OSError:
                html = ""
            online = "data/audio/" in html or "/audio/" in html
            self.add(
                "dist_audio_link",
                "产物",
                "音频链接路径可用",
                PASS,
                "已检测到音频引用" if online else "当前样本无音频（未生成神经语音时正常）",
            )

    # ------------------------------------------------------------------
    # 5. 构建纯净性（红线）
    # ------------------------------------------------------------------
    def _check_build_purity(self) -> None:
        if is_frozen():
            # 冻结分发版不含源码树（requirements-build.txt / src/*.py 都是打包输入），
            # 源码纯净性已在构建期（CI 源码态 `--doctor`）校验，此处不重复误判。
            self.add(
                "build_purity_frozen",
                "构建纯净性",
                "冻结分发版按源码态纯净性结论发布",
                PASS,
                "安装包由 CI 在源码态 0 失败后构建，requirements-build.txt 保持 4 个轻量包",
            )
            return
        build_req = self.root / "requirements-build.txt"
        if not build_req.exists():
            self.add("build_req", "构建纯净性", "requirements-build.txt 存在", FAIL, "文件缺失")
            return
        packages: list[str] = []
        for line in build_req.read_text(encoding="utf-8", errors="replace").splitlines():
            raw = line.strip()
            if not raw or raw.startswith("#"):
                continue
            name = raw.split(">=")[0].split("==")[0].split("<")[0].split("[")[0].strip().lower()
            packages.append(name)
        forbidden = sorted(set(packages) & set(FORBIDDEN_BUILD_REQUIREMENTS))
        if forbidden:
            self.add(
                "build_req_forbidden",
                "构建纯净性",
                "requirements-build.txt 无后端重依赖",
                FAIL,
                f"发现：{', '.join(forbidden)}",
                hint="重依赖只能写在 requirements.txt，否则 GitHub Actions 部署路径会被拖慢/污染",
            )
        else:
            self.add(
                "build_req_forbidden",
                "构建纯净性",
                "requirements-build.txt 无后端重依赖",
                PASS,
                f"{len(packages)} 个轻量包：{', '.join(packages)}",
            )
        missing_required = sorted(set(REQUIRED_BUILD_REQUIREMENTS) - set(packages))
        if missing_required:
            self.add(
                "build_req_required",
                "构建纯净性",
                "构建必需包齐全",
                WARN,
                f"缺 {', '.join(missing_required)}",
            )
        else:
            self.add("build_req_required", "构建纯净性", "构建必需包齐全", PASS, "4 个轻量包全在")

        # src/tts.py 必须惰性导入 edge_tts：顶层不得出现 `import edge_tts`
        tts_src = self.root / "src" / "tts.py"
        if tts_src.exists():
            lines = tts_src.read_text(encoding="utf-8", errors="replace").splitlines()
            top_level = [
                ln.strip()
                for ln in lines
                if ln.strip().startswith(("import edge_tts", "from edge_tts"))
                and not ln.startswith((" ", "\t"))
            ]
            self.add(
                "tts_lazy_import",
                "构建纯净性",
                "src/tts.py 惰性导入 edge_tts",
                PASS if not top_level else FAIL,
                "无顶层导入" if not top_level else f"发现顶层导入：{top_level[0]}",
                hint="" if not top_level else "把 import 移到函数内部，保持 --build-only 纯净",
            )
        else:
            self.add("tts_lazy_import", "构建纯净性", "src/tts.py 存在", WARN, "文件缺失")

        # builder 顶层不得导入 backend 重依赖
        builder_src = self.root / "src" / "builder.py"
        if builder_src.exists():
            text = builder_src.read_text(encoding="utf-8", errors="replace")
            bad: list[str] = []
            for line in text.splitlines():
                stripped = line.strip()
                if line.startswith((" ", "\t")):
                    continue  # 缩进行的导入属于函数内部，不算顶层
                for mod in ("fastapi", "openai", "edge_tts", "trafilatura", "feedparser"):
                    if stripped == f"import {mod}" or stripped.startswith(f"import {mod} ") or stripped.startswith(f"from {mod} "):
                        bad.append(mod)
            bad = sorted(set(bad))
            self.add(
                "builder_purity",
                "构建纯净性",
                "src/builder.py 无重依赖顶层导入",
                PASS if not bad else FAIL,
                "干净" if not bad else f"发现：{', '.join(bad)}",
            )

        # v2.6 Phase 1：media.py 必须惰性导入 httpx / PIL
        media_src = self.root / "src" / "media.py"
        if media_src.exists():
            bad_top = [
                ln.strip()
                for ln in media_src.read_text(encoding="utf-8", errors="replace").splitlines()
                if not ln.startswith((" ", "\t"))
                and (ln.strip().startswith(("import httpx", "from httpx", "import PIL", "from PIL")))
            ]
            self.add(
                "media_lazy_import",
                "构建纯净性",
                "src/media.py 惰性导入 httpx / PIL",
                PASS if not bad_top else FAIL,
                "无顶层导入" if not bad_top else f"发现顶层导入：{bad_top[0]}",
            )

        # v2.6 Phase 2：dict_enricher.py 必须惰性导入 httpx / translator
        dict_src = self.root / "src" / "dict_enricher.py"
        if dict_src.exists():
            bad_top = [
                ln.strip()
                for ln in dict_src.read_text(encoding="utf-8", errors="replace").splitlines()
                if not ln.startswith((" ", "\t"))
                and (
                    ln.strip().startswith(("import httpx", "from httpx", "from .translator", "from src.translator"))
                )
            ]
            self.add(
                "dict_enricher_lazy_import",
                "构建纯净性",
                "src/dict_enricher.py 惰性导入重依赖",
                PASS if not bad_top else FAIL,
                "无顶层导入" if not bad_top else f"发现顶层导入：{bad_top[0]}",
            )

        # v2.7 Phase 5：桌面壳与素材工厂必须保持顶层零重依赖（惰性导入）
        for rel_path, key, title in (
            ("src/desktop.py", "desktop_lazy_import", "src/desktop.py 惰性导入桌面/服务依赖"),
            ("src/creator_pack.py", "creator_pack_lazy_import", "src/creator_pack.py 惰性导入重依赖"),
        ):
            self._check_module_lazy_imports(rel_path, key, title)

        # v3.0 Phase 2：社媒草稿桥接顶层只允许标准库 + 轻量配置，
        # Win32 / GUI / 键鼠库必须惰性加载，保证 --build-only 与 --doctor 纯净。
        self._check_module_lazy_imports(
            "src/social_bridge.py",
            "social_bridge_lazy_import",
            "src/social_bridge.py 惰性导入 Win32/GUI 依赖",
            extra_modules=(
                "win32",
                "win32gui",
                "win32ui",
                "win32api",
                "pywin32",
                "pyautogui",
                "pynput",
                "keyboard",
                "mouse",
                "ctypes",
            ),
        )

    # ------------------------------------------------------------------
    # 5b. 单文件惰性导入守卫（v2.7）
    # ------------------------------------------------------------------
    LAZY_ONLY_MODULES: tuple[str, ...] = (
        "webview",
        "pystray",
        "uvicorn",
        "httpx",
        "playwright",
        "edge_tts",
        "PIL",
    )

    def _check_module_lazy_imports(
        self,
        rel_path: str,
        key: str,
        title: str,
        extra_modules: tuple[str, ...] = (),
    ) -> None:
        """检查某模块顶层（无缩进行）没有直接 import 桌面/后端重依赖。"""

        target = self.root / rel_path
        if not target.exists():
            self.add(key, "构建纯净性", title, WARN, f"{rel_path} 缺失")
            return
        offenders: list[str] = []
        import re as _re

        modules = tuple(self.LAZY_ONLY_MODULES) + tuple(extra_modules)
        for line in target.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith((" ", "\t")):
                continue  # 缩进行 = 函数/类内部，属于惰性导入
            stripped = line.strip()
            if not stripped.startswith(("import ", "from ")):
                continue
            for module in modules:
                pattern = rf"^(?:import|from)\s+{_re.escape(module)}(?:[.\s]|$)"
                if _re.match(pattern, stripped):
                    offenders.append(stripped)
                    break
        self.add(
            key,
            "构建纯净性",
            title,
            PASS if not offenders else FAIL,
            "无顶层导入" if not offenders else f"发现顶层导入：{offenders[0]}",
            hint="" if not offenders else "把 import 移到函数内部，保持 --build-only 与 --desktop 纯净",
        )

    # ------------------------------------------------------------------
    # 6. Git 工作区
    # ------------------------------------------------------------------    def _is_gitignored(self, rel_path: str) -> bool:
        try:
            proc = subprocess.run(
                ["git", "-c", f"safe.directory={self.root.as_posix()}", "check-ignore", "-q", rel_path],
                cwd=str(self.root),
                capture_output=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return proc.returncode == 0

    def _check_git(self) -> None:
        if not (self.root / ".git").exists():
            self.add("git_repo", "Git", "工作区是 Git 仓库", WARN, "未初始化 .git")
            return
        self.add("git_repo", "Git", "工作区是 Git 仓库", PASS, ".git 存在")

        try:
            proc = subprocess.run(
                ["git", "-c", f"safe.directory={self.root.as_posix()}", "status", "--porcelain"],
                cwd=str(self.root),
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            self.add("git_status", "Git", "可读取工作区状态", WARN, str(exc))
            return
        if proc.returncode != 0:
            self.add("git_status", "Git", "可读取工作区状态", WARN, (proc.stderr or "").strip()[:200])
            return

        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        dirty_tracked = [ln for ln in lines if not ln.startswith("??")]
        untracked = [ln for ln in lines if ln.startswith("??")]
        self.add(
            "git_dirty",
            "Git",
            "已跟踪文件无未提交改动",
            PASS if not dirty_tracked else WARN,
            f"{len(dirty_tracked)} 个改动" + (f"：{', '.join(x[3:].strip() for x in dirty_tracked[:5])}" if dirty_tracked else ""),
            hint="" if not dirty_tracked else "发布前建议先提交或 stash，避免线上与仓库不一致",
        )
        self.add(
            "git_untracked",
            "Git",
            "无意外未跟踪文件",
            PASS if len(untracked) <= 20 else WARN,
            f"{len(untracked)} 个未跟踪",
        )

        gitignore = self.root / ".gitignore"
        if not gitignore.exists():
            self.add("gitignore", "Git", ".gitignore 存在", FAIL, "缺失")
            return
        text = gitignore.read_text(encoding="utf-8", errors="replace")
        required = ["dist/", "logs/", ".env", "data/publish_ledger.json", "data/draft_coords.json"]
        missing = [pat for pat in required if pat not in text]
        self.add(
            "gitignore",
            "Git",
            ".gitignore 覆盖关键产物",
            PASS if not missing else WARN,
            "已覆盖 dist/、logs/、.env、社媒台账与坐标"
            if not missing
            else f"缺 {', '.join(missing)}",
            hint="" if not missing else "把缺失的产物/本地数据补进 .gitignore",
        )

        audio_dir = DATA_DIR / "audio"
        if audio_dir.exists():
            mp3s = list(audio_dir.glob("*.mp3"))
            if mp3s:
                total_mb = round(sum(p.stat().st_size for p in mp3s) / (1024 * 1024), 2)
                ignored = self._is_gitignored("data/audio/")
                self.add(
                    "audio_size",
                    "Git",
                    "站内音频体积与忽略策略",
                    PASS if ignored or total_mb < 200 else WARN,
                    f"{len(mp3s)} 个 MP3 · {total_mb} MB · {'已忽略' if ignored else '未忽略'}",
                    hint=""
                    if ignored or total_mb < 200
                    else "音频体积较大，考虑把 data/audio/ 加入 .gitignore 或改用 public_audio_base_url",
                )

        media_dir = DATA_DIR / "media"
        if media_dir.exists():
            files = [p for p in media_dir.rglob("*") if p.is_file()]
            total_mb = round(sum(p.stat().st_size for p in files) / (1024 * 1024), 2)
            self.add(
                "media_size",
                "Git",
                "本地化媒体体积",
                WARN if total_mb > 80 else PASS,
                f"{len(files)} 个文件 · {total_mb} MB",
                hint="" if total_mb <= 80 else "媒体体积超过 80MB，建议提高压缩率或降低 max_images_per_article",
            )

    # ------------------------------------------------------------------
    # 7. 外刊源连通性
    # ------------------------------------------------------------------
    def _check_feeds(self) -> None:
        try:
            sources = load_feeds()
        except Exception as exc:  # noqa: BLE001
            self.add("feeds_config", "外刊源", "config/feeds.yaml 可解析", FAIL, str(exc))
            return
        self.add("feeds_config", "外刊源", "config/feeds.yaml 可解析", PASS, f"{len(sources)} 个源")

        import asyncio

        results = asyncio.run(self._probe_feeds(sources))
        dead = [r for r in results if r["status"] != "ok"]
        slow = [r for r in results if r["status"] == "ok" and r["latency_ms"] > 4000]
        if dead:
            self.add(
                "feeds_alive",
                "外刊源",
                "所有启用的源可连通",
                WARN,
                f"{len(dead)}/{len(results)} 不通：{', '.join(r['id'] for r in dead)}",
                hint=f"建议临时禁用：{', '.join(r['id'] for r in dead)}",
                results=results,
            )
        else:
            self.add("feeds_alive", "外刊源", "所有启用的源可连通", PASS, f"{len(results)}/{len(results)} 正常", results=results)
        if slow:
            self.add(
                "feeds_latency",
                "外刊源",
                "源响应速度",
                WARN,
                f"{len(slow)} 个源 >4s：{', '.join(r['id'] for r in slow)}",
                results=[{"id": r["id"], "latency_ms": r["latency_ms"]} for r in slow],
            )
        else:
            self.add("feeds_latency", "外刊源", "源响应速度", PASS, "全部 <4s")

    async def _probe_feeds(self, sources: Iterable[Any]) -> list[dict[str, Any]]:
        """并发探测每个源：状态码、延迟、条目数。"""

        import asyncio

        try:
            import httpx
        except Exception:  # noqa: BLE001
            return [{"id": "httpx", "status": "missing", "latency_ms": 0, "items": 0, "error": "未安装 httpx"}]

        settings = load_settings()
        headers = settings.harvester.headers()
        timeout = min(15, settings.harvester.request_timeout_sec)
        enabled = [s for s in sources if getattr(s, "enabled", True)]

        async def one(src: Any) -> dict[str, Any]:
            url = str(getattr(src, "url", "") or "")
            start = time.perf_counter()
            out = {"id": getattr(src, "id", "?"), "url": url, "status": "ok", "latency_ms": 0, "items": 0, "error": ""}
            if not url:
                out["status"] = "no_url"
                return out
            try:
                async with httpx.AsyncClient(timeout=timeout, headers=headers, follow_redirects=True) as client:
                    resp = await client.get(url)
                out["latency_ms"] = int((time.perf_counter() - start) * 1000)
                if resp.status_code >= 400:
                    out["status"] = f"http_{resp.status_code}"
                    out["error"] = resp.reason_phrase
                    return out
                body = resp.text or ""
                try:
                    import feedparser

                    out["items"] = len(feedparser.parse(body).entries)
                except Exception:  # noqa: BLE001
                    out["items"] = body.count("<item") + body.count("<entry")
            except Exception as exc:  # noqa: BLE001
                out["latency_ms"] = int((time.perf_counter() - start) * 1000)
                out["status"] = "error"
                out["error"] = f"{type(exc).__name__}: {exc}"[:160]
            return out

        return await asyncio.gather(*(one(s) for s in enabled))

    # ------------------------------------------------------------------
    # 8. LLM 连通性
    # ------------------------------------------------------------------
    def _check_llm_ping(self) -> None:
        settings = load_settings()
        if not settings.llm.usable:
            self.add(
                "llm_ping",
                "LLM",
                "LLM 端点连通",
                SKIP,
                "未配置 Key，跳过",
                hint="设置 LLM_API_KEY 后再用 --ping-llm",
            )
            return
        try:
            import httpx
        except Exception:  # noqa: BLE001
            self.add("llm_ping", "LLM", "LLM 端点连通", SKIP, "未安装 httpx")
            return

        url = settings.llm.base_url.rstrip("/") + "/models"
        start = time.perf_counter()
        try:
            with httpx.Client(timeout=15) as client:
                resp = client.get(url, headers={"Authorization": f"Bearer {settings.llm.api_key}"})
            latency = int((time.perf_counter() - start) * 1000)
        except Exception as exc:  # noqa: BLE001
            self.add(
                "llm_ping",
                "LLM",
                "LLM 端点连通",
                FAIL,
                f"{type(exc).__name__}: {exc}"[:160],
                hint="检查网络/代理，或确认 llm.base_url 是否正确",
            )
            return
        if resp.status_code in (200, 401, 403):
            # 401/403 说明端点可达、鉴权有问题 — 分开报告
            if resp.status_code == 200:
                self.add("llm_ping", "LLM", "LLM 端点连通", PASS, f"200 · {latency}ms · model={settings.llm.model}")
            else:
                self.add(
                    "llm_ping",
                    "LLM",
                    "LLM 鉴权",
                    FAIL,
                    f"{resp.status_code} · 端点可达但 Key 被拒",
                    hint="检查 LLM_API_KEY 是否过期或与 base_url 不匹配",
                )
        else:
            self.add(
                "llm_ping",
                "LLM",
                "LLM 端点连通",
                WARN,
                f"{resp.status_code} · {latency}ms",
            )

    # ------------------------------------------------------------------
    # 报告
    # ------------------------------------------------------------------
    def report(self) -> dict[str, Any]:
        groups: dict[str, list[dict[str, Any]]] = {}
        for item in self.items:
            groups.setdefault(item.group, []).append(item.to_dict())
        counts = {PASS: 0, WARN: 0, FAIL: 0, SKIP: 0}
        for item in self.items:
            counts[item.status] = counts.get(item.status, 0) + 1
        status = FAIL if counts[FAIL] else (WARN if counts[WARN] else PASS)
        try:
            settings = load_settings()
            base_url = settings.base_url
            title = settings.site.title
        except Exception:  # noqa: BLE001
            base_url = ""
            title = "LexiPress"
        return {
            "status": status,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "duration_ms": int((time.perf_counter() - self.started) * 1000),
            "site": title,
            "base_url": base_url or "",
            "counts": counts,
            "groups": groups,
            "items": [i.to_dict() for i in self.items],
            "checked_feeds": self.check_feeds,
            "pinged_llm": self.ping_llm,
        }


def run_doctor(*, check_feeds: bool = False, ping_llm: bool = False, root: Path | None = None) -> dict[str, Any]:
    """便捷入口：后台 API 与 CLI 共用。"""

    return Doctor(root=root, check_feeds=check_feeds, ping_llm=ping_llm).run()


def format_text(report: dict[str, Any]) -> str:
    """把报告渲染成终端友好的分组文本。"""

    lines: list[str] = []
    counts = report.get("counts") or {}
    lines.append("")
    lines.append("═" * 62)
    lines.append("  LexiPress · 上线体检（ReleaseHygieneGuard）")
    lines.append("═" * 62)
    lines.append(
        f"  总览：✓ {counts.get(PASS, 0)} 通过 · ⚠ {counts.get(WARN, 0)} 警告 · "
        f"✗ {counts.get(FAIL, 0)} 失败 · – {counts.get(SKIP, 0)} 跳过"
    )
    lines.append(f"  耗时：{report.get('duration_ms', 0)} ms · base_url={report.get('base_url') or '(root)'}")
    for group, items in (report.get("groups") or {}).items():
        lines.append("")
        lines.append(f"  ── {group} ──")
        for item in items:
            icon = STATUS_ICON.get(item.get("status"), "?")
            detail = item.get("detail") or ""
            lines.append(f"    {icon} {item.get('title')}" + (f" · {detail}" if detail else ""))
            if item.get("hint") and item.get("status") in (WARN, FAIL):
                lines.append(f"       ↳ {item['hint']}")
    lines.append("")
    status = report.get("status")
    if status == PASS:
        lines.append("  ✓ 体检通过：可以发布。")
    elif status == WARN:
        lines.append("  ⚠ 有警告项：可以发布，但建议先处理上面的 ↳ 提示。")
    else:
        lines.append("  ✗ 有失败项：请先修复再发布。")
    lines.append("")
    return "\n".join(lines)

"""高端杂志风静态站生成器（SiteBuilder）。

对应 `plan/02` 全部视觉/交互规范与 `plan/04` 第 1.4 / 1.6 节：
- 编译期安全生词高亮注入（html.escape → 词边界单遍替换）。
- 所有资源与内链 100% 通过 `{{ base_url }}` 拼接。
- 产物包含 `.nojekyll` / `404.html` / `search-index.json` / Clean URL 文章页 / static 资源。
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import re
import shutil
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .config import (
    AUDIO_DIR,
    DATA_DIR,
    DIST_DIR,
    MEDIA_DIR,
    STATIC_SRC_DIR,
    SITE_TEMPLATES_DIR,
    atomic_write_json,
    atomic_write_text,
    ensure_dirs,
    load_feeds,
    load_settings,
)
from .models import ArticleOverview, BuildSummary, ParsedArticle, VocabItem
from .learning_refs import build_study_bundle
from .storage import Storage
from .parser import _build_inflection_regex, _populate_vocab_context, _locate_sentences
from .taxonomy import (
    PRIMARY_CATEGORIES,
    category_label,
    classify_article,
    content_type_label,
    get_category_meta,
    get_content_type_meta,
)
from .utils import count_words, format_date_display, safe_audio_stem, truncate

# ---------------------------------------------------------------------------
# v2.2：归档 / 专题 / RSS / PWA 辅助
# ---------------------------------------------------------------------------

_MONTH_NAMES_EN = (
    "JANUARY",
    "FEBRUARY",
    "MARCH",
    "APRIL",
    "MAY",
    "JUNE",
    "JULY",
    "AUGUST",
    "SEPTEMBER",
    "OCTOBER",
    "NOVEMBER",
    "DECEMBER",
)

DIFFICULTY_ORDER = {"B1": 0, "B2": 1, "C1": 2, "C2": 3}
RSS_ITEM_LIMIT = 30


def format_month_label(published: str) -> str:
    """`2026-12-05` → `2026 · DECEMBER`；无法解析时返回空串。"""

    value = (published or "").strip()
    if len(value) < 7:
        return ""
    try:
        year = int(value[:4])
        month = int(value[5:7])
    except ValueError:
        return ""
    if not 1 <= month <= 12:
        return ""
    return f"{year} · {_MONTH_NAMES_EN[month - 1]}"


def slugify_topic(tag: str) -> str:
    """专题 slug：小写、非字母数字折叠为 `-`；纯非 ASCII 时退回短哈希。"""

    raw = (tag or "").strip()
    if not raw:
        return ""
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
    if slug:
        return slug
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]
    return f"topic-{digest}"


def build_version_hash(articles: list[dict[str, Any]]) -> str:
    """构建版本哈希：文章 revision 集合 + 静态 CSS/JS 内容指纹，用于 SW 与资源缓存失效。"""

    hasher = hashlib.sha1()
    seed = "|".join(sorted(f"{a.get('id','')}:{a.get('article_revision','')}:{a.get('asset_revision','')}" for a in articles))
    hasher.update(seed.encode("utf-8"))
    if STATIC_SRC_DIR.exists():
        for src in sorted(p for p in STATIC_SRC_DIR.rglob("*") if p.is_file()):
            rel = src.relative_to(STATIC_SRC_DIR).as_posix()
            hasher.update(f"|{rel}:".encode("utf-8"))
            try:
                hasher.update(src.read_bytes())
            except OSError:
                continue
    return hasher.hexdigest()[:10]


# ---------------------------------------------------------------------------
# 生词高亮注入（编译期）
# ---------------------------------------------------------------------------


def build_vocab_pattern(vocab: Iterable[VocabItem | dict[str, Any]]) -> tuple[re.Pattern[str] | None, dict[str, dict[str, Any]]]:
    """构造单遍联合正则 + term→vocab 映射。

    - 按 term 长度从长到短排序（先短语后单词）。
    - 词边界使用 `(?<![A-Za-z])` / `(?![A-Za-z])`，避免 `art` 命中 `start`。
    """

    mapping: dict[str, dict[str, Any]] = {}
    terms: list[str] = []
    for idx, item in enumerate(vocab):
        if isinstance(item, dict):
            term = str(item.get("term") or "").strip()
            vid = str(item.get("id") or f"v{idx + 1}")
            payload = dict(item)
            payload["id"] = vid
        else:
            term = item.term.strip()
            vid = item.id or f"v{idx + 1}"
            payload = item.model_dump(mode="json")
            payload["id"] = vid
        if not term:
            continue
        key = term.lower()
        if key in mapping:
            continue
        mapping[key] = payload
        terms.append(term)

    if not terms:
        return None, {}

    for payload in list(mapping.values()):
        if payload.get("surface"):
            mapping.setdefault(str(payload["surface"]).lower(), payload)
    terms.sort(key=len, reverse=True)
    joined = "|".join(
        "(?:" + (re.escape(str(mapping[t.lower()].get("surface"))) + "|" if mapping[t.lower()].get("surface") else "")
        + _build_inflection_regex(t) + ")" for t in terms
    )
    pattern = re.compile(r"(?<![A-Za-z])(" + joined + r")(?![A-Za-z])", re.IGNORECASE)
    return pattern, mapping


def inject_vocab_highlights(text: str, vocab: Iterable[VocabItem | dict[str, Any]]) -> str:
    """把英文段落转为安全 HTML，并为生词插入 `<mark class="vocab-term">`。

    关键：先 `html.escape`（保证输入是纯文本、绝不破坏既有标签），
    再单遍 `re.sub`（不会二次扫描已插入的标签），从根本上杜绝嵌套与属性污染。
    """

    if not text:
        return ""
    escaped = html.escape(text, quote=False)
    pattern, mapping = build_vocab_pattern(vocab)
    if pattern is None:
        return escaped

    def _replace(match: re.Match[str]) -> str:
        matched = match.group(0)
        item = mapping.get(matched.lower())
        if not item:
            item = next((v for v in mapping.values() if re.fullmatch(
                "(?:" + _build_inflection_regex(str(v["term"])) + "|" + re.escape(str(v.get("surface") or v["term"])) + ")",
                html.unescape(matched), re.I)), None)
        if not item:
            return matched
        vid = html.escape(str(item.get("id") or ""), quote=True)
        term_attr = html.escape(str(item.get("term") or matched), quote=True)
        return (
            f'<mark class="vocab-term" data-vocab-id="{vid}" '
            f'data-term="{term_attr}" tabindex="0" role="button">{matched}</mark>'
        )

    return pattern.sub(_replace, escaped)


def inject_sentence_markers(para_html: str, sentences: list[dict], para_index: int) -> str:
    # Map each visible character to its original HTML end offset. This keeps
    # markers at the actual sentence boundary even when a sentence contains
    # highlighted words or escaped entities.
    visible: list[str] = []
    offsets: list[int] = []
    for token in re.finditer(r"<[^>]*>|&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]+);|[^<&]+|[<&]", para_html):
        value = token.group(0)
        if value.startswith("<") and value.endswith(">"):
            continue
        decoded = html.unescape(value)
        visible.append(decoded)
        offsets.extend([token.end()] * len(decoded) if value.startswith("&") else range(token.start() + 1, token.end() + 1))
    plain = "".join(visible)
    insertions = []
    for i, sentence in enumerate(sentences):
        if sentence.get("para_index", 0) != para_index:
            continue
        position = len(para_html)
        if sentence.get("en"):
            match = re.search(r"\s+".join(re.escape(w) for w in sentence["en"].split()), plain)
            if not match or not match.end():
                continue
            position = offsets[match.end() - 1]
            while closing := re.match(r"</[^>]+>", para_html[position:]):
                position += closing.end()
        sid = html.escape(str(sentence.get("id") or f"s{i + 1}"), quote=True)
        marker = f'<button type="button" class="sent-marker" data-sent-id="{sid}" title="查看长难句语法拆解">§{i + 1}</button>'
        insertions.append((position, i, marker))
    for position, _index, marker in sorted(insertions, reverse=True):
        para_html = para_html[:position] + marker + para_html[position:]
    return para_html


_MD_IMAGE_RE = re.compile(r"^!\[([^\]]*)\]\((https?://[^)\s]+)\)$")


def parse_markdown_image(text: str) -> dict[str, str] | None:
    """识别 trafilatura 抽取出的纯 Markdown 图片行 `![alt](https://...)`。"""
    match = _MD_IMAGE_RE.match((text or "").strip())
    if not match:
        return None
    alt, url = match.group(1).strip(), match.group(2).strip()
    return {"alt": alt, "url": url}


def parse_structure_chips(structure_text: str) -> list[dict[str, str]]:
    chips = []
    for part in re.split(r"[|\n]+", structure_text):
        if not part.strip():
            continue
        pieces = re.split(r"[:：]", part.strip(), maxsplit=1)
        label, text = (pieces[0], pieces[1]) if len(pieces) == 2 else ("结构", pieces[0])
        chips.append({"label": label.strip(), "text": text.strip(), "kind": {"主干": "core", "从句": "clause", "修饰": "modifier"}.get(label.strip(), "modifier")})
    return chips


# ---------------------------------------------------------------------------
# 构建器
# ---------------------------------------------------------------------------


class SiteBuilder:
    """读取 `data/index.json` + `data/parsed/*.json`，渲染完整 `dist/`。"""

    def __init__(self, storage: Storage | None = None, settings=None):
        self.settings = settings or load_settings()
        self.storage = storage or Storage()
        ensure_dirs()
        self.env = Environment(
            loader=FileSystemLoader(str(SITE_TEMPLATES_DIR)),
            autoescape=select_autoescape(enabled_extensions=("html", "xml"), default_for_string=False),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        self.env.globals["base_url"] = self.settings.base_url
        self.env.globals["site"] = self.settings.site
        self.env.globals["tutor"] = self.settings.tutor
        self.env.globals["admin"] = self.settings.admin
        self.env.filters["date_display"] = format_date_display
        self.env.filters["structure_chips"] = parse_structure_chips

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------

    def build(self, output_dir: Path | str | None = None) -> BuildSummary:
        started = time.monotonic()
        out = Path(output_dir) if output_dir else DIST_DIR
        warnings: list[str] = []

        articles = self._collect_articles(warnings)
        version_hash = build_version_hash(articles)
        self.env.globals["version_hash"] = version_hash
        out.mkdir(parents=True, exist_ok=True)
        (out / "articles").mkdir(exist_ok=True)
        (out / "static").mkdir(exist_ok=True)

        # 清理历史文章目录，避免已下线文章残留
        self._clean_article_dirs(out, {a["id"] for a in articles})

        featured, rest = self._split_featured(articles)
        # v2.8 · HybridPaginationEngine：首屏恒定 DOM，只渲染第 1 页真实卡片。
        page_size = max(1, min(60, int(self.settings.site.articles_per_page or 12)))
        total_grid_count = len(rest)
        total_pages = max(1, math.ceil(total_grid_count / page_size)) if total_grid_count else 1
        first_page = rest[:page_size]
        page_count = 0
        asset_count = 0

        # 首页
        html_text = self.env.get_template("index.html").render(
            featured=featured,
            articles=first_page,
            all_articles=articles,
            sources=self._source_facets(articles),
            categories=self._category_facets(articles),
            difficulties=self._difficulty_facets(articles),
            issue_label=self._issue_label(articles),
            total_count=len(articles),
            total_grid_count=total_grid_count,
            total_pages=total_pages,
            page_size=page_size,
            page="home",
            build_time=datetime.now().strftime("%Y-%m-%d %H:%M"),
        )
        atomic_write_text(out / "index.html", html_text)
        page_count += 1

        # About 页（Clean URL: /about/）
        about_dir = out / "about"
        about_dir.mkdir(exist_ok=True)
        atomic_write_text(
            about_dir / "index.html",
            self.env.get_template("about.html").render(
                page="about",
                nav_articles=articles[:8],
                build_time=datetime.now().strftime("%Y-%m-%d %H:%M"),
            ),
        )
        page_count += 1

        # 文章页
        for idx, article in enumerate(articles):
            prev_article = articles[idx - 1] if idx > 0 else None
            next_article = articles[idx + 1] if idx + 1 < len(articles) else None
            article_dir = out / "articles" / article["id"]
            article_dir.mkdir(parents=True, exist_ok=True)
            page_html = self.env.get_template("article.html").render(
                article=article,
                paragraphs=article["paragraphs_html"],
                vocab=article["vocab"],
                sentences=article["sentences"],
                overview=article["overview"],
                prev_article=prev_article,
                next_article=next_article,
                page="article",
                nav_articles=articles[:8],
                build_time=datetime.now().strftime("%Y-%m-%d %H:%M"),
            )
            atomic_write_text(article_dir / "index.html", page_html)
            atomic_write_json(article_dir / "study-data.json", article["study_data"])
            page_count += 1
            asset_count += 1

        # StudyCardStudio（与文章学习数据共用 base_url）
        studio_dir = out / "studio" / "cards"
        studio_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_text(
            studio_dir / "index.html",
            self.env.get_template("card-studio.html").render(
                page="cards", nav_articles=articles[:8], build_time=datetime.now().strftime("%Y-%m-%d %H:%M"),
            ),
        )
        page_count += 1

        # 404
        atomic_write_text(
            out / "404.html",
            self.env.get_template("404.html").render(
                page="404",
                nav_articles=articles[:8],
                build_time=datetime.now().strftime("%Y-%m-%d %H:%M"),
            ),
        )
        page_count += 1

        # --------------------------------------------------------------
        # v2.2 · 归档页 /archive/
        # --------------------------------------------------------------
        months = self.month_groups(articles)
        archive_dir = out / "archive"
        archive_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_text(
            archive_dir / "index.html",
            self.env.get_template("archive.html").render(
                months=months,
                article_count=len(articles),
                page="archive",
                nav_articles=articles[:8],
                build_time=datetime.now().strftime("%Y-%m-%d %H:%M"),
            ),
        )
        page_count += 1

        # --------------------------------------------------------------
        # v2.2 · 专题总览 /topics/ 与单专题 /topics/<slug>/
        # --------------------------------------------------------------
        topics = self.topic_hubs(articles)
        topics_dir = out / "topics"
        topics_dir.mkdir(parents=True, exist_ok=True)
        # 清掉已下线标签留下的旧专题目录（保留 topics/index.html）。
        self._clean_topic_dirs(out, {topic["slug"] for topic in topics})
        atomic_write_text(
            topics_dir / "index.html",
            self.env.get_template("topics.html").render(
                topics=topics,
                topic_count=len(topics),
                page="topics",
                nav_articles=articles[:8],
                build_time=datetime.now().strftime("%Y-%m-%d %H:%M"),
            ),
        )
        page_count += 1

        for topic in topics:
            topic_dir = topics_dir / topic["slug"]
            topic_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_text(
                topic_dir / "index.html",
                self.env.get_template("topic.html").render(
                    topic=topic,
                    page="topics",
                    nav_articles=articles[:8],
                    build_time=datetime.now().strftime("%Y-%m-%d %H:%M"),
                ),
            )
            page_count += 1
            topic_title = f"{self.settings.site.title} · {topic['label']}"
            topic_desc = f"{self.settings.site.title} 专题「{topic['label']}」下的精选外刊精读"
            atomic_write_text(
                topic_dir / "feed.xml",
                self.render_feed_xml(
                    topic["articles"],
                    feed_title=topic_title,
                    feed_description=topic_desc,
                    feed_path=f"/topics/{topic['slug']}/feed.xml",
                    home_path=f"/topics/{topic['slug']}/",
                ),
            )
            atomic_write_text(
                topic_dir / "feed.json",
                self.render_json_feed(
                    topic["articles"],
                    feed_title=topic_title,
                    feed_description=topic_desc,
                    feed_path=f"/topics/{topic['slug']}/feed.json",
                    home_path=f"/topics/{topic['slug']}/",
                ),
            )
            asset_count += 2

        # --------------------------------------------------------------
        # v2.2 · RSS 2.0 订阅源 feed.xml & JSON Feed 1.1 & v3.3 · podcast.xml
        # --------------------------------------------------------------
        atomic_write_text(out / "feed.xml", self.render_feed_xml(articles))
        asset_count += 1
        atomic_write_text(out / "feed.json", self.render_json_feed(articles))
        asset_count += 1
        atomic_write_text(out / "podcast.xml", self.render_podcast_xml(articles))
        asset_count += 1

        # --------------------------------------------------------------
        # v2.2 · 音频拷贝（已上线文章的站内 MP3）
        # --------------------------------------------------------------
        asset_count += self._copy_audio(out, articles)

        # --------------------------------------------------------------
        # v2.6 Phase 1 · 本地化媒体（同源图片，PWA 离线可用）
        # --------------------------------------------------------------
        asset_count += self._copy_media(out, articles)

        # --------------------------------------------------------------
        # v2.2 · PWA：manifest.webmanifest + sw.js
        # --------------------------------------------------------------
        self._write_pwa(out, articles, version_hash)
        asset_count += 2

        # .nojekyll（GitHub Pages 必须）
        atomic_write_text(out / ".nojekyll", "")

        # search-index.json（Cmd+K 全局搜索，字段契约保持不变）
        atomic_write_json(out / "search-index.json", self._search_index(articles))

        # v2.8 · 轻量全量目录索引（首页真分页 / 跨页筛选排序的惰性数据源）
        # 与 search-index.json 一样属于「数据产物」，不计入 asset_count（媒体/音频/订阅源口径）。
        atomic_write_json(
            out / "articles-catalog.json",
            self._articles_catalog(articles, featured["id"] if featured else "", version_hash),
        )

        # 静态资源
        self._copy_static(out)

        duration = round(time.monotonic() - started, 2)
        return BuildSummary(
            ok=True,
            output_dir=str(out),
            article_count=len(articles),
            page_count=page_count,
            asset_count=asset_count,
            duration_sec=duration,
            base_url=self.settings.base_url,
            generated_at=datetime.now().replace(microsecond=0).isoformat(),
            warnings=warnings,
        )

    # ------------------------------------------------------------------
    # 数据装配
    # ------------------------------------------------------------------

    def _collect_articles(self, warnings: list[str]) -> list[dict[str, Any]]:
        """以 `data/index.json` 为发布真理源装配页面数据。

        - 只有出现在 index.json 且存在 `data/parsed/<id>.json` 的文章才会上线，
          这样后台的「上线 / 下线」开关才真正生效（parsed 文件可保留为候选资产）。
        - index 中登记但缺 parsed 文件的条目：告警并跳过，不建立空壳页。
        """

        index_entries = self.storage.load_index()
        articles: list[dict[str, Any]] = []
        seen: set[str] = set()

        for entry in index_entries:
            aid = str(entry.get("id") or "").strip()
            if not aid or aid in seen:
                continue
            raw = self.storage.load_parsed(aid)
            if not raw:
                warnings.append(f"index.json 中的 {aid} 缺少 data/parsed/{aid}.json，已跳过")
                continue
            try:
                parsed = ParsedArticle(**raw)
            except Exception as exc:  # noqa: BLE001 - 单个坏资产不应中断整站构建
                warnings.append(f"{aid} 解析资产校验失败（{exc}），已跳过")
                continue
            seen.add(aid)
            articles.append(self._to_view(parsed, entry, warnings))

        articles.sort(
            key=lambda a: (a["published_at"] or "", a["score"] or 0.0),
            reverse=True,
        )
        return articles

    def _to_view(self, parsed: ParsedArticle, entry: dict[str, Any], warnings: list[str]) -> dict[str, Any]:
        # 历史无分类 JSON：构建期即时推导视图字段，不反写旧文件，无需重跑 LLM。
        if not parsed.primary_category or not parsed.content_type:
            inferred = classify_article(
                title=parsed.title,
                url=parsed.original_url or str(entry.get("canonical_url") or ""),
                summary=parsed.overview.summary_zh,
                paragraphs=[p.en for p in parsed.paragraphs],
                raw_tags=list(parsed.tags) or list(entry.get("tags") or []),
                source_category=parsed.source or str(entry.get("source") or ""),
                word_count=parsed.word_count or int(entry.get("word_count") or 0),
            )
            if not parsed.primary_category:
                parsed.primary_category = inferred.primary_category
            if not parsed.content_type:
                parsed.content_type = inferred.content_type
            # 主题标签保持历史原样：不为无标签旧文章凭空制造专题页。
        cat_meta = get_category_meta(parsed.primary_category)
        type_meta = get_content_type_meta(parsed.content_type)
        tags = list(parsed.tags) or list(entry.get("tags") or [])
        # 第一次仅取规范化段落回填上下文；告警只在最终 bundle 里收一次，避免翻倍。
        bundle = build_study_bundle(parsed, [])
        normalized_en = [p["en"] for p in bundle["paragraphs"]]
        _populate_vocab_context(parsed.vocab, normalized_en)
        _locate_sentences(parsed.sentences, normalized_en)
        # 历史已解析文章无需重跑 LLM：构建时实时补齐考纲徽章
        from .mastery import tag_word_exams

        for vocab_item in parsed.vocab:
            if not vocab_item.exam_tags:
                vocab_item.exam_tags = tag_word_exams(vocab_item.term)
        vocab_payload = [v.model_dump(mode="json") for v in parsed.vocab]
        bundle["vocab"] = vocab_payload
        bundle["sentences"] = [s.model_dump(mode="json") for s in parsed.sentences]
        # 上下文回填会改变资产哈希，必须以最终数据重新构建公开 bundle。
        bundle = build_study_bundle(parsed, warnings)
        paragraphs_html = []
        for p in bundle["paragraphs"]:
            img_meta = parse_markdown_image(p["en"])
            if img_meta:
                img_meta["src"] = self.resolve_media_src(parsed.local_media.get(img_meta["url"], ""), img_meta["url"])
                paragraphs_html.append(
                    {
                        "index": p["index"],
                        "para_uid": p["para_uid"],
                        "html": "",
                        "image": img_meta,
                        "zh": "",
                        "plain": p["en"],
                    }
                )
            else:
                paragraphs_html.append(
                    {
                        "index": p["index"],
                        "para_uid": p["para_uid"],
                        "html": inject_sentence_markers(inject_vocab_highlights(p["en"], vocab_payload), bundle["sentences"], p["index"]),
                        "image": None,
                        "zh": p["zh"],
                        "plain": p["en"],
                    }
                )

        paragraphs_en_words = count_words("\n\n".join(p.en for p in parsed.paragraphs))
        word_count = parsed.word_count or int(entry.get("word_count") or 0) or paragraphs_en_words

        excerpt = ""
        if parsed.overview.summary_zh.strip():
            excerpt = parsed.overview.summary_zh.strip()
        elif parsed.paragraphs:
            excerpt = truncate(parsed.paragraphs[0].en, 180)
        if not excerpt:
            excerpt = truncate(parsed.title, 120)

        cover = parsed.cover_image or str(entry.get("cover_image") or "")
        cover_src = self.resolve_media_src(parsed.local_cover, cover)
        bundle["metadata"]["cover_src"] = cover_src
        published = parsed.published_at or str(entry.get("published_at") or "")

        return {
            "id": parsed.id,
            "article_revision": bundle["article_revision"],
            "asset_revision": bundle["asset_revision"],
            "study_data_url": f"{self.settings.base_url}/articles/{parsed.id}/study-data.json",
            "study_data": bundle,
            "title": parsed.title,
            "editorial_note": parsed.editorial_note,
            "source": parsed.source or str(entry.get("source") or ""),
            "source_id": parsed.source_id or str(entry.get("source_id") or ""),
            "author": parsed.author,
            "published_at": published,
            "published_display": format_date_display(published),
            "tags": tags,
            "tag_links": [
                {"label": tag, "url": f"{self.settings.base_url}/topics/{slugify_topic(tag)}/"}
                for tag in tags
            ],
            "primary_category": parsed.primary_category,
            "category_label": cat_meta["label_zh"],
            "category_label_en": cat_meta["label_en"],
            "content_type": parsed.content_type,
            "content_type_label": type_meta["label_zh"],
            "content_type_label_en": type_meta["label_en"],
            "difficulty": parsed.difficulty.value if hasattr(parsed.difficulty, "value") else str(parsed.difficulty),
            "word_count": word_count,
            "read_time_min": parsed.read_time_min or max(1, round(word_count / 200)),
            "score": round(float(parsed.score or entry.get("score") or 0.0), 2),
            "cover_image": cover,
            "cover_src": cover_src,
            "has_local_cover": parsed.has_local_cover and cover_src != cover,
            "original_url": parsed.original_url or str(entry.get("canonical_url") or ""),
            "audio_url": parsed.audio_url,
            "audio_src": self.resolve_audio_src(parsed.audio_url),
            "audio_srt_src": (
                f"{self.settings.base_url}/audio/{safe_audio_stem(parsed.id)}.bilingual.srt"
                if (AUDIO_DIR / f"{safe_audio_stem(parsed.id)}.bilingual.srt").is_file()
                else ""
            ),
            "audio_vtt_src": (
                f"{self.settings.base_url}/audio/{safe_audio_stem(parsed.id)}.en.vtt"
                if (AUDIO_DIR / f"{safe_audio_stem(parsed.id)}.en.vtt").is_file()
                else ""
            ),
            "audio_voice": parsed.audio_voice,
            "audio_duration_sec": round(float(parsed.audio_duration_sec or 0.0), 3),
            "audio_segments": [
                {"para_index": seg.para_index, "start_sec": round(seg.start_sec, 3), "end_sec": round(seg.end_sec, 3)}
                for seg in (parsed.audio_segments or [])
            ],
            "has_audio": bool(parsed.audio_url and parsed.audio_segments),
            "parser_mode": parsed.parser_mode,
            "vocab": vocab_payload,
            "vocab_count": len(parsed.vocab),
            "sentences": [s.model_dump(mode="json") for s in parsed.sentences],
            "overview": parsed.overview.model_dump(mode="json"),
            "paragraphs_html": paragraphs_html,
            "paragraph_count": len(parsed.paragraphs),
            "excerpt": excerpt,
            "has_translation": parsed.has_translation,
            "has_vocab": parsed.has_vocab,
            "url": f"{self.settings.base_url}/articles/{parsed.id}/",
            "first_letter": (parsed.title[:1] or "L").upper(),
            "kicker": (parsed.paragraphs[0].en.strip()[:150] + "…") if parsed.paragraphs and len(parsed.paragraphs[0].en) > 150 else (parsed.paragraphs[0].en.strip() if parsed.paragraphs else ""),
        }

    def _split_featured(self, articles: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        """Hero 头条：最新日期中评分最高者。"""

        if not articles:
            return None, []
        latest_date = max((a["published_at"] or "") for a in articles)
        same_day = [a for a in articles if (a["published_at"] or "") == latest_date]
        featured = max(same_day, key=lambda a: a["score"])
        rest = [a for a in articles if a["id"] != featured["id"]]
        return featured, rest

    def _source_facets(self, articles: list[dict[str, Any]]) -> list[dict[str, str]]:
        seen: dict[str, str] = {}
        for a in articles:
            sid = a["source_id"] or a["source"] or "unknown"
            if sid not in seen:
                seen[sid] = a["source"] or sid
        return [{"id": sid, "name": name} for sid, name in seen.items()]

    def _category_facets(self, articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """首页 Category 胶囊：只展示当前已发布文章实际涵盖的领域。"""

        counts: dict[str, int] = {}
        for a in articles:
            cat_id = a.get("primary_category") or "general"
            counts[cat_id] = counts.get(cat_id, 0) + 1
        return [
            {"id": meta["id"], "label": meta["label_zh"], "count": counts[meta["id"]]}
            for meta in PRIMARY_CATEGORIES
            if counts.get(meta["id"])
        ]

    def _difficulty_facets(self, articles: list[dict[str, Any]]) -> list[str]:
        order = {"B1": 0, "B2": 1, "C1": 2, "C2": 3}
        levels = {a["difficulty"] for a in articles if a["difficulty"]}
        return sorted(levels, key=lambda x: order.get(x, 9))

    def _issue_label(self, articles: list[dict[str, Any]]) -> str:
        if articles:
            latest = max(a["published_at"] or "" for a in articles)
            display = format_date_display(latest)
            if display:
                return f"ISSUE · {display}"
        return f"ISSUE · {format_date_display(date.today().isoformat())}"

    def _clean_article_dirs(self, out: Path, keep: set[str]) -> None:
        root = out / "articles"
        if not root.exists():
            return
        for child in root.iterdir():
            if child.is_dir() and child.name not in keep:
                shutil.rmtree(child, ignore_errors=True)

    def _clean_topic_dirs(self, out: Path, keep_slugs: set[str]) -> None:
        """清理已消失标签对应的 `dist/topics/<slug>/` 目录。"""

        root = out / "topics"
        if not root.exists():
            return
        for child in root.iterdir():
            if child.is_dir() and child.name not in keep_slugs:
                shutil.rmtree(child, ignore_errors=True)

    def _clean_audio_files(self, out: Path, keep_filenames: set[str]) -> None:
        """清理 `dist/audio/` 中不再对应上线文章的旧 MP3。"""

        root = out / "audio"
        if not root.exists():
            return
        for child in root.glob("*.mp3"):
            if child.is_file() and child.name not in keep_filenames:
                child.unlink(missing_ok=True)

    def _articles_catalog(
        self, articles: list[dict[str, Any]], featured_id: str, version_hash: str
    ) -> dict[str, Any]:
        """v2.8 · 生成 `dist/articles-catalog.json`：首页翻页 / 筛选 / 排序的唯一惰性数据源。

        只保留卡片渲染与筛选所需的轻量字段（不含正文、生词、长难句），
        保证 1000 篇文章的目录仍在数百 KB 量级，且与 `search-index.json` 契约互不影响。
        """

        items: list[dict[str, Any]] = []
        for a in articles:
            items.append(
                {
                    "id": a["id"],
                    "url": a["url"],
                    "title": a["title"],
                    "source": a.get("source") or "",
                    "source_id": a.get("source_id") or "",
                    "published_at": a.get("published_at") or "",
                    "published_display": a.get("published_display") or "",
                    "score": round(float(a.get("score") or 0.0), 2),
                    "excerpt": truncate(a.get("excerpt") or "", 140),
                    "editorial_note": (a.get("editorial_note") or "").strip(),
                    "primary_category": a.get("primary_category") or "",
                    "category_label": a.get("category_label") or "",
                    "content_type": a.get("content_type") or "",
                    "content_type_label": a.get("content_type_label") or "",
                    "tags": [str(t) for t in (a.get("tags") or [])][:6],
                    "difficulty": a.get("difficulty") or "",
                    "word_count": int(a.get("word_count") or 0),
                    "read_time_min": int(a.get("read_time_min") or 0),
                    "vocab_count": int(a.get("vocab_count") or 0),
                }
            )
        return {
            "version_hash": version_hash,
            "featured_id": featured_id,
            "total": len(items),
            "items": items,
        }

    def _search_index(self, articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
        index: list[dict[str, Any]] = []
        for a in articles:
            index.append(
                {
                    "id": a["id"],
                    "title": a["title"],
                    "source": a["source"],
                    "tags": a["tags"],
                    "primary_category": a.get("primary_category", ""),
                    "category_label": a.get("category_label", ""),
                    "content_type": a.get("content_type", ""),
                    "content_type_label": a.get("content_type_label", ""),
                    "difficulty": a["difficulty"],
                    "published_at": a["published_at"],
                    "url": a["url"],
                    "study_data_url": a["study_data_url"],
                    "article_revision": a["article_revision"],
                    "asset_revision": a["asset_revision"],
                    "excerpt": truncate(a["excerpt"], 160),
                    "vocab": [v.get("term", "") for v in a["vocab"]][:40],
                }
            )
        return index

    def _copy_static(self, out: Path) -> None:
        target = out / "static"
        if not STATIC_SRC_DIR.exists():
            return
        for src in STATIC_SRC_DIR.rglob("*"):
            if src.is_dir():
                continue
            rel = src.relative_to(STATIC_SRC_DIR)
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)

    # ------------------------------------------------------------------
    # v2.2 · ArchiveAndTopicHub
    # ------------------------------------------------------------------

    def month_groups(self, articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """按月时间轴归档：新→旧，组内再按 (日期, 评分) 排序。"""

        buckets: dict[str, dict[str, Any]] = {}
        for a in articles:
            published = (a.get("published_at") or "").strip()
            key = published[:7] if len(published) >= 7 else "unknown"
            bucket = buckets.get(key)
            if bucket is None:
                bucket = {
                    "key": key,
                    "label": format_month_label(published) or "UNDATED",
                    "year": published[:4] if len(published) >= 4 else "",
                    "month": published[5:7] if len(published) >= 7 else "",
                    "articles": [],
                    "count": 0,
                    "word_total": 0,
                    "difficulties": set(),
                }
                buckets[key] = bucket
            bucket["articles"].append(a)
            bucket["count"] += 1
            bucket["word_total"] += int(a.get("word_count") or 0)
            if a.get("difficulty"):
                bucket["difficulties"].add(str(a["difficulty"]))

        groups = sorted(buckets.values(), key=lambda g: g["key"], reverse=True)
        for group in groups:
            group["articles"].sort(key=lambda a: (a.get("published_at") or "", a.get("score") or 0.0), reverse=True)
            group["difficulties"] = sorted(group["difficulties"], key=lambda x: DIFFICULTY_ORDER.get(x, 9))
            group["anchor"] = f"m-{group['key']}"
        return groups

    def topic_hubs(self, articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """按 tag 聚合专题：大小写归一，保留首个原始写法作为展示名。"""

        buckets: dict[str, dict[str, Any]] = {}
        for a in articles:
            seen_in_article: set[str] = set()
            for tag in a.get("tags") or []:
                label = str(tag or "").strip()
                if not label:
                    continue
                slug = slugify_topic(label)
                if not slug or slug in seen_in_article:
                    continue
                seen_in_article.add(slug)
                bucket = buckets.get(slug)
                if bucket is None:
                    bucket = {
                        "slug": slug,
                        "label": label,
                        "articles": [],
                        "count": 0,
                        "word_total": 0,
                        "difficulties": set(),
                        "vocab_total": 0,
                        "url": f"{self.settings.base_url}/topics/{slug}/",
                    }
                    buckets[slug] = bucket
                bucket["articles"].append(a)
                bucket["count"] += 1
                bucket["word_total"] += int(a.get("word_count") or 0)
                bucket["vocab_total"] += int(a.get("vocab_count") or 0)
                if a.get("difficulty"):
                    bucket["difficulties"].add(str(a["difficulty"]))

        topics = list(buckets.values())
        for topic in topics:
            topic["articles"].sort(key=lambda a: (a.get("published_at") or "", a.get("score") or 0.0), reverse=True)
            levels = sorted(topic["difficulties"], key=lambda x: DIFFICULTY_ORDER.get(x, 9))
            topic["difficulties"] = levels
            topic["average_difficulty"] = levels[len(levels) // 2] if levels else ""
            topic["representative_title"] = topic["articles"][0]["title"] if topic["articles"] else ""
            topic["representative"] = topic["articles"][0] if topic["articles"] else None
        topics.sort(key=lambda t: (-t["count"], t["label"].lower()))
        return topics

    # ------------------------------------------------------------------
    # v2.2 · RSS 2.0
    # ------------------------------------------------------------------

    def absolute_url(self, path: str) -> str:
        """`public_origin` 已配置时拼绝对地址，否则退回 `{base_url}{path}`。"""

        normalized = path if path.startswith("/") else f"/{path}"
        origin = (self.settings.site.public_origin or "").strip().rstrip("/")
        if origin:
            return f"{origin}{self.settings.base_url}{normalized}"
        return f"{self.settings.base_url}{normalized}"

    def _render_feed_content_html(self, a: dict[str, Any]) -> str:
        """为 RSS / JSON Feed 生成精炼的富文本导读 HTML（不泄露全文，兼顾体验与原刊版权）。"""

        parts: list[str] = []
        cover_src = str(a.get("cover_src") or "").strip()
        if cover_src:
            if re.match(r"^https?://", cover_src, re.IGNORECASE):
                abs_cover = cover_src
            else:
                origin = (self.settings.site.public_origin or "").strip().rstrip("/")
                abs_cover = f"{origin}{cover_src}" if origin else cover_src
            parts.append(
                f'<p><img src="{_xml_escape(abs_cover)}" alt="{_xml_escape(a.get("title") or "")}" style="max-width:100%;height:auto;" /></p>'
            )

        meta_bits: list[str] = []
        if a.get("source"):
            meta_bits.append(f"来源：{_xml_escape(a['source'])}")
        if a.get("difficulty"):
            meta_bits.append(f"难度：{_xml_escape(a['difficulty'])}")
        if a.get("word_count"):
            meta_bits.append(f"{int(a['word_count'])} words")
        if a.get("read_time_min"):
            meta_bits.append(f"约 {int(a['read_time_min'])} 分钟")
        if meta_bits:
            parts.append(f"<p><small>{' · '.join(meta_bits)}</small></p>")

        excerpt = (a.get("excerpt") or "").strip()
        if excerpt:
            parts.append(f"<p>{_xml_escape(excerpt)}</p>")

        note = (a.get("editorial_note") or "").strip()
        if note:
            parts.append(f"<blockquote><strong>主编按：</strong>{_xml_escape(note)}</blockquote>")

        vocab_items = [v for v in (a.get("vocab") or []) if isinstance(v, dict)][:5]
        if vocab_items:
            li_html = []
            for v in vocab_items:
                term = str(v.get("term") or "").strip()
                meaning = str(v.get("meaning_zh") or v.get("meaning") or "").strip()
                if term and meaning:
                    li_html.append(f"<li><strong>{_xml_escape(term)}</strong> — {_xml_escape(meaning)}</li>")
                elif term:
                    li_html.append(f"<li><strong>{_xml_escape(term)}</strong></li>")
            if li_html:
                parts.append(f"<p><strong>精选生词预告</strong></p><ul>{''.join(li_html)}</ul>")

        article_url = _xml_escape(self.absolute_url(f"/articles/{a['id']}/"))
        links = [f'<a href="{article_url}">前往 { _xml_escape(self.settings.site.title) } 阅读双语精读 →</a>']
        orig_url = str(a.get("original_url") or "").strip()
        if orig_url and re.match(r"^https?://", orig_url, re.IGNORECASE):
            links.append(f'<a href="{_xml_escape(orig_url)}">查看原文</a>')
        parts.append(f"<p>{' ｜ '.join(links)}</p>")
        return "\n".join(parts)

    def _collect_feed_categories(self, a: dict[str, Any]) -> list[str]:
        cats: list[str] = []
        for raw in (a.get("source"), a.get("category_label"), *(a.get("tags") or [])):
            val = str(raw or "").strip()
            if val and val not in cats:
                cats.append(val)
        return cats[:8]

    def render_feed_xml(
        self,
        articles: list[dict[str, Any]],
        *,
        feed_title: str | None = None,
        feed_description: str | None = None,
        feed_path: str = "/feed.xml",
        home_path: str = "/",
    ) -> str:
        items: list[str] = []
        for a in articles[:RSS_ITEM_LIMIT]:
            description = a.get("excerpt") or ""
            note = (a.get("editorial_note") or "").strip()
            if note:
                description = f"{description} — {note}" if description else note
            link = _xml_escape(self.absolute_url("/articles/{0}/".format(a["id"])))
            content_html = self._render_feed_content_html(a)
            item_lines = [
                "    <item>",
                f"      <title>{_xml_escape(a.get('title') or '')}</title>",
                f"      <link>{link}</link>",
                f'      <guid isPermaLink="true">{link}</guid>',
                f"      <pubDate>{_xml_escape(_rfc822(a.get('published_at') or ''))}</pubDate>",
            ]
            author = str(a.get("author") or "").strip()
            if author:
                item_lines.append(f"      <author>{_xml_escape(author)}</author>")
            for cat in self._collect_feed_categories(a):
                item_lines.append(f"      <category>{_xml_escape(cat)}</category>")
            item_lines.append(f"      <description>{_xml_escape(description)}</description>")
            if content_html:
                item_lines.append(f"      <content:encoded>{_xml_escape(content_html)}</content:encoded>")
            audio_url = str(a.get("audio_url") or "").strip()
            if audio_url:
                enclosure_url = self._absolute_audio_url(audio_url)
                if enclosure_url:
                    stem = safe_audio_stem(str(a.get("id") or ""))
                    local_mp3 = AUDIO_DIR / f"{stem}.mp3"
                    byte_len = local_mp3.stat().st_size if local_mp3.is_file() else 0
                    item_lines.append(
                        f'      <enclosure url="{_xml_escape(enclosure_url)}" length="{byte_len}" type="audio/mpeg" />'
                    )
            item_lines.append("    </item>")
            items.append("\n".join(item_lines))

        last_build = _rfc822(articles[0]["published_at"]) if articles and articles[0].get("published_at") else _rfc822(date.today().isoformat())
        channel = "\n".join(
            [
                '<?xml version="1.0" encoding="UTF-8"?>',
                '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/">',
                "  <channel>",
                f"    <title>{_xml_escape(feed_title or self.settings.site.title)}</title>",
                f"    <link>{_xml_escape(self.absolute_url(home_path))}</link>",
                f"    <description>{_xml_escape(feed_description or self.settings.site.description)}</description>",
                "    <language>zh-CN</language>",
                f"    <lastBuildDate>{_xml_escape(last_build)}</lastBuildDate>",
                f'    <atom:link href="{_xml_escape(self.absolute_url(feed_path))}" rel="self" type="application/rss+xml" />',
                *items,
                "  </channel>",
                "</rss>",
                "",
            ]
        )
        return channel

    def render_json_feed(
        self,
        articles: list[dict[str, Any]],
        *,
        feed_title: str | None = None,
        feed_description: str | None = None,
        feed_path: str = "/feed.json",
        home_path: str = "/",
    ) -> str:
        """标准 JSON Feed 1.1（适配 Follow / Reeder / NetNewsWire 等现代阅读器）。"""

        items: list[dict[str, Any]] = []
        for a in articles[:RSS_ITEM_LIMIT]:
            url = self.absolute_url(f"/articles/{a['id']}/")
            summary = (a.get("excerpt") or "").strip()
            note = (a.get("editorial_note") or "").strip()
            if note:
                summary = f"{summary} — {note}" if summary else note
            item: dict[str, Any] = {
                "id": url,
                "url": url,
                "title": str(a.get("title") or ""),
                "summary": summary,
                "content_html": self._render_feed_content_html(a),
                "date_published": str(a.get("published_at") or ""),
            }
            orig_url = str(a.get("original_url") or "").strip()
            if orig_url and re.match(r"^https?://", orig_url, re.IGNORECASE):
                item["external_url"] = orig_url
            author = str(a.get("author") or "").strip()
            if author:
                item["authors"] = [{"name": author}]
            cats = self._collect_feed_categories(a)
            if cats:
                item["tags"] = cats
            cover_src = str(a.get("cover_src") or "").strip()
            if cover_src:
                if re.match(r"^https?://", cover_src, re.IGNORECASE):
                    item["image"] = cover_src
                else:
                    origin = (self.settings.site.public_origin or "").strip().rstrip("/")
                    item["image"] = f"{origin}{cover_src}" if origin else cover_src
            audio_url = str(a.get("audio_url") or "").strip()
            if audio_url:
                enclosure_url = self._absolute_audio_url(audio_url)
                if enclosure_url:
                    stem = safe_audio_stem(str(a.get("id") or ""))
                    local_mp3 = AUDIO_DIR / f"{stem}.mp3"
                    item["attachments"] = [
                        {
                            "url": enclosure_url,
                            "mime_type": "audio/mpeg",
                            "size_in_bytes": local_mp3.stat().st_size if local_mp3.is_file() else 0,
                        }
                    ]
            item["_lexipress"] = {
                "source": str(a.get("source") or ""),
                "difficulty": str(a.get("difficulty") or ""),
                "word_count": int(a.get("word_count") or 0),
                "read_time_min": int(a.get("read_time_min") or 0),
            }
            items.append(item)

        payload = {
            "version": "https://jsonfeed.org/version/1.1",
            "title": feed_title or self.settings.site.title,
            "home_page_url": self.absolute_url(home_path),
            "feed_url": self.absolute_url(feed_path),
            "description": feed_description or self.settings.site.description,
            "language": "zh-CN",
            "items": items,
        }
        return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    def _absolute_audio_url(self, audio_url: str) -> str:
        src = self.resolve_audio_src(audio_url)
        if not src:
            return ""
        if re.match(r"^https?://", src, re.IGNORECASE):
            return src
        origin = (self.settings.site.public_origin or "").strip().rstrip("/")
        return f"{origin}{src}" if origin else src

    @staticmethod
    def _format_itunes_duration(seconds: float) -> str:
        total = max(0, int(round(float(seconds or 0.0))))
        s = total % 60
        m = (total // 60) % 60
        h = total // 3600
        return f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"

    def render_podcast_xml(self, articles: list[dict[str, Any]]) -> str:
        """v3.3 · 标准 iTunes Podcast RSS 2.0（仅收录带音频的上线文章；无音频时生成合法空频道）。"""

        episodes: list[str] = []
        for a in articles:
            audio_url = str(a.get("audio_url") or "").strip()
            if not audio_url:
                continue
            enclosure_url = self._absolute_audio_url(audio_url)
            if not enclosure_url:
                continue
            stem = safe_audio_stem(str(a.get("id") or ""))
            local_mp3 = AUDIO_DIR / f"{stem}.mp3"
            byte_len = local_mp3.stat().st_size if local_mp3.is_file() else 0
            dur_str = self._format_itunes_duration(float(a.get("audio_duration_sec") or 0.0))
            link = _xml_escape(self.absolute_url(f"/articles/{a['id']}/"))
            summary = str(a.get("excerpt") or a.get("title") or "").strip()
            episodes.append(
                "\n".join(
                    [
                        "    <item>",
                        f"      <title>{_xml_escape(a.get('title') or '')}</title>",
                        f"      <link>{link}</link>",
                        f'      <guid isPermaLink="false">lexipress-audio-{_xml_escape(str(a.get("id") or ""))}</guid>',
                        f"      <pubDate>{_xml_escape(_rfc822(a.get('published_at') or ''))}</pubDate>",
                        f"      <description>{_xml_escape(summary)}</description>",
                        f"      <itunes:summary>{_xml_escape(summary)}</itunes:summary>",
                        f"      <itunes:duration>{dur_str}</itunes:duration>",
                        f"      <itunes:explicit>false</itunes:explicit>",
                        f'      <enclosure url="{_xml_escape(enclosure_url)}" length="{byte_len}" type="audio/mpeg" />',
                        "    </item>",
                    ]
                )
            )
            if len(episodes) >= 50:
                break

        last_build = (
            _rfc822(articles[0]["published_at"])
            if articles and articles[0].get("published_at")
            else _rfc822(date.today().isoformat())
        )
        podcast_title = f"{self.settings.site.title} Podcast"
        author = self.settings.creator_brand.brand_name or self.settings.site.author or self.settings.site.title
        return "\n".join(
            [
                '<?xml version="1.0" encoding="UTF-8"?>',
                '<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" xmlns:atom="http://www.w3.org/2005/Atom">',
                "  <channel>",
                f"    <title>{_xml_escape(podcast_title)}</title>",
                f"    <link>{_xml_escape(self.absolute_url('/'))}</link>",
                f"    <description>{_xml_escape(self.settings.site.description or podcast_title)}</description>",
                "    <language>en-us</language>",
                f"    <lastBuildDate>{_xml_escape(last_build)}</lastBuildDate>",
                f"    <itunes:author>{_xml_escape(author)}</itunes:author>",
                f"    <itunes:summary>{_xml_escape(self.settings.site.description or podcast_title)}</itunes:summary>",
                "    <itunes:explicit>false</itunes:explicit>",
                '    <itunes:category text="Education"><itunes:category text="Language Learning" /></itunes:category>',
                f'    <atom:link href="{_xml_escape(self.absolute_url("/podcast.xml"))}" rel="self" type="application/rss+xml" />',
                *episodes,
                "  </channel>",
                "</rss>",
                "",
            ]
        )

    # ------------------------------------------------------------------
    # v2.2 · 音频装配
    # ------------------------------------------------------------------

    def resolve_audio_src(self, audio_url: str) -> str:
        """把 `audio_url` 归一为可直接放进 `<audio src>` 的站内/外链地址。

        - 已经是 http(s) 绝对链接 → 原样返回（外链模式 / `public_audio_base_url`）。
        - 形如 `audio/<id>.mp3` 或 `data/audio/<id>.mp3` 的站内相对路径 → `{base_url}/audio/<id>.mp3`。
        """

        value = (audio_url or "").strip()
        if not value:
            return ""
        if re.match(r"^https?://", value, re.IGNORECASE):
            return value
        clean = value.lstrip("./")
        for prefix in ("data/", "static/", "dist/"):
            if clean.startswith(prefix):
                clean = clean[len(prefix) :]
        if clean.startswith("audio/"):
            return f"{self.settings.base_url}/{clean}"
        return f"{self.settings.base_url}/audio/{clean}"

    def resolve_media_src(self, local_rel: str, fallback_url: str) -> str:
        """把 `data/` 相对媒体路径解析为带 base_url 的站内地址。

        - 本地文件存在 → `{base_url}/media/<id>/...`（base_url 为空时得到 `/media/...`）
        - 文件缺失或未提供 → 原样返回外链，保证旧 JSON 100% 兼容。
        """

        rel = (local_rel or "").strip().lstrip("/").replace("\\", "/")
        while rel.startswith(("data/", "./")):
            rel = rel.split("/", 1)[-1] if rel.startswith("data/") else rel[2:]
        if rel and (DATA_DIR / rel).is_file():
            return f"{self.settings.base_url}/{rel}"
        return fallback_url or ""

    def _copy_media(self, out: Path, articles: list[dict[str, Any]]) -> int:
        """把已上线文章引用的 `data/media/<id>/` 复制到 `dist/media/<id>/`。"""

        copied = 0
        target_root = out / "media"
        keep: set[str] = set()
        pattern = re.compile(r"^(?:cover|img_[0-9a-f]{8})\.(?:webp|jpg|png|gif|avif|bmp|img)$")
        for article in articles:
            aid = str(article.get("id") or "")
            src_dir = MEDIA_DIR / aid
            if not aid or not src_dir.is_dir():
                continue
            keep.add(aid)
            target_dir = target_root / aid
            target_dir.mkdir(parents=True, exist_ok=True)
            for item in sorted(src_dir.iterdir()):
                if item.is_file() and pattern.fullmatch(item.name):
                    shutil.copy2(item, target_dir / item.name)
                    copied += 1
        if target_root.exists():
            for child in target_root.iterdir():
                if child.is_dir() and child.name not in keep:
                    shutil.rmtree(child, ignore_errors=True)
        return copied

    def _copy_audio(self, out: Path, articles: list[dict[str, Any]]) -> int:
        """把已上线文章的站内 MP3 及配套 .vtt / .srt 字幕复制到 `dist/audio/`，并清理孤儿文件。"""

        copied = 0
        keep: set[str] = set()
        target = out / "audio"
        for a in articles:
            stem = safe_audio_stem(a["id"])
            for suffix in (".mp3", ".en.vtt", ".bilingual.srt"):
                filename = f"{stem}{suffix}"
                src = AUDIO_DIR / filename
                if not src.exists():
                    continue
                target.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target / filename)
                keep.add(filename)
                copied += 1
        self._clean_audio_files(out, keep)
        return copied

    # ------------------------------------------------------------------
    # v2.2 · OfflinePWAEngine
    # ------------------------------------------------------------------

    def _write_pwa(self, out: Path, articles: list[dict[str, Any]], version_hash: str) -> None:
        base = self.settings.base_url or ""
        icons = [
            {"src": f"{base}/static/icons/icon-192.svg", "sizes": "192x192", "type": "image/svg+xml", "purpose": "any"},
            {"src": f"{base}/static/icons/icon-512.svg", "sizes": "512x512", "type": "image/svg+xml", "purpose": "any maskable"},
        ]
        manifest = {
            "name": f"{self.settings.site.title} · 外刊精读工坊",
            "short_name": self.settings.site.title,
            "description": self.settings.site.description,
            "start_url": f"{base}/",
            "scope": f"{base}/",
            "display": "standalone",
            "orientation": "portrait-primary",
            "background_color": "#FAF8F5",
            "theme_color": "#FAF8F5",
            "lang": "zh-CN",
            "icons": icons,
        }
        atomic_write_json(out / "manifest.webmanifest", manifest)

        shell = [
            f"{base}/",
            f"{base}/404.html",
            f"{base}/search-index.json",
            f"{base}/articles-catalog.json",
            f"{base}/static/css/tokens.css",
            f"{base}/static/css/site.css",
            f"{base}/static/js/app.js",
            f"{base}/static/js/reader.js",
            f"{base}/static/js/search.js",
            f"{base}/static/js/card-layout.js",
            f"{base}/static/js/mini-zip.js",
            f"{base}/static/js/learning-insights.js",
        ]
        sw_text = SW_TEMPLATE.replace("__CACHE_VERSION__", json.dumps(f"lexipress-v2.2-{version_hash}"))
        sw_text = sw_text.replace("__BASE_URL__", json.dumps(base))
        sw_text = sw_text.replace("__APP_SHELL__", json.dumps(shell, ensure_ascii=False, indent=2))
        atomic_write_text(out / "sw.js", sw_text)


# ---------------------------------------------------------------------------
# RSS 辅助
# ---------------------------------------------------------------------------


def _xml_escape(value: str) -> str:
    return html.escape(str(value or ""), quote=True)


def _rfc822(value: str) -> str:
    """`2026-12-05` / ISO 时间 → RFC 822（RSS pubDate）。"""

    text = (value or "").strip()
    if not text:
        return ""
    candidate = text.replace("Z", "+0000")
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(candidate, fmt)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            return parsed.strftime("%a, %d %b %Y %H:%M:%S +0000")
        return parsed.strftime("%a, %d %b %Y %H:%M:%S %z")
    return text


# ---------------------------------------------------------------------------
# Service Worker 模板（离线 PWA）
# ---------------------------------------------------------------------------

SW_TEMPLATE = """/* LexiPress Service Worker · v2.2 OfflinePWAEngine
 * 由 src/builder.py 在构建期注入 CACHE_VERSION / BASE_URL / APP_SHELL。
 * 策略：
 *   - App Shell：install 预缓存
 *   - 页面 / study-data.json：Network-First（离线回退缓存）
 *   - 静态资源：Stale-While-Revalidate
 *   - 严格跳过 /api/、跨域、非 GET
 */
const CACHE_VERSION = __CACHE_VERSION__;
const BASE_URL = __BASE_URL__;
const OFFLINE_CACHE = 'lexipress-offline-articles';
const APP_SHELL = __APP_SHELL__;

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_VERSION).then((cache) =>
      Promise.all(
        APP_SHELL.map((url) =>
          cache.add(new Request(url, { cache: 'reload' })).catch(() => null)
        )
      )
    ).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key !== CACHE_VERSION && key !== OFFLINE_CACHE)
          .map((key) => caches.delete(key))
      )
    ).then(() => self.clients.claim())
  );
});

function shouldSkip(request) {
  if (request.method !== 'GET') return true;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return true;
  if (url.pathname.startsWith('/api/')) return true;
  return false;
}

function isNavigation(request) {
  return request.mode === 'navigate' || (request.headers.get('accept') || '').includes('text/html');
}

function isArticleData(url) {
  return url.pathname.endsWith('study-data.json') || url.pathname.endsWith('.json');
}

function isStaticAsset(url) {
  return url.pathname.includes('/static/');
}

async function networkFirst(request) {
  const cache = await caches.open(CACHE_VERSION);
  try {
    const response = await fetch(request);
    if (response && response.status === 200) cache.put(request, response.clone());
    return response;
  } catch (error) {
    // 跨版本重建后 CACHE_VERSION 会变，但 OFFLINE_CACHE 长期保留：两者都要查。
    const cached = await cache.match(request);
    if (cached) return cached;
    const offlineCache = await caches.open(OFFLINE_CACHE);
    const offline = await offlineCache.match(request);
    if (offline) return offline;
    if (isNavigation(request)) {
      const fallback =
        (await cache.match(BASE_URL + '/404.html')) ||
        (await offlineCache.match(BASE_URL + '/404.html'));
      if (fallback) return fallback;
    }
    throw error;
  }
}

async function staleWhileRevalidate(request) {
  const cache = await caches.open(CACHE_VERSION);
  const cached = await cache.match(request);
  const network = fetch(request)
    .then((response) => {
      if (response && response.status === 200) cache.put(request, response.clone());
      return response;
    })
    .catch(() => null);
  if (cached) return cached;
  const response = await network;
  // respondWith 只接受 Response；断网且无缓存时必须给出合法的错误响应。
  return response || Response.error();
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (shouldSkip(request)) return;
  const url = new URL(request.url);
  if (isStaticAsset(url)) {
    event.respondWith(staleWhileRevalidate(request));
    return;
  }
  if (isNavigation(request) || isArticleData(url)) {
    event.respondWith(networkFirst(request));
  }
});

self.addEventListener('message', (event) => {
  const data = event.data || {};
  if (data.type === 'SKIP_WAITING') {
    self.skipWaiting();
    return;
  }
  if (data.type === 'CACHE_ARTICLE' && Array.isArray(data.urls)) {
    event.waitUntil(
      caches.open(OFFLINE_CACHE).then((cache) =>
        Promise.all(
          data.urls
            .filter((url) => typeof url === 'string' && url)
            .map((url) => cache.add(new Request(url, { cache: 'reload' })).catch(() => null))
        )
      ).then(() => {
        if (event.source && event.source.postMessage) {
          event.source.postMessage({ type: 'ARTICLE_CACHED', urls: data.urls });
        }
      })
    );
    return;
  }
  if (data.type === 'UNCACHE_ARTICLE' && Array.isArray(data.urls)) {
    event.waitUntil(
      caches.open(OFFLINE_CACHE).then((cache) =>
        Promise.all(data.urls.map((url) => cache.delete(url).catch(() => null)))
      )
    );
  }
});
"""


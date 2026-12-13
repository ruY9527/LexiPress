"""HTML/CSS 多风格杂志级运营卡片引擎（src/creator_slides.py）单元测试。"""

from __future__ import annotations

from src.creator_slides import (
    CREATOR_THEMES,
    DEFAULT_CREATOR_THEME,
    build_article_pdf_data,
    build_editorial_deck,
    concise_meaning_zh,
    highlight_term_html,
    normalize_pos,
    render_article_pdf_html,
    render_editorial_deck_html,
    select_high_value_vocab,
)


def _sample_study_data() -> dict:
    return {
        "article_id": "2026-12-11-quanta-ai-math",
        "metadata": {
            "title": "The AI Avalanche Continues to Sweep Over Math",
            "source": "Quanta Magazine",
            "published_at": "2026-12-11",
            "difficulty": "C1",
            "word_count": 1620,
            "category_label": "AI 与前沿科技",
            "content_type_label": "深度长文",
            "cover_src": "/LexiPress/media/2026-12-11-quanta/cover.webp",
        },
        "overview": {
            "summary_zh": "人工智能推理模型正在以前所未有的速度攻克悬而未决的数学难题，改写数学研究范式。",
            "takeaways": [
                "Anthropic 与 OpenAI 接连在代码库中低调公布新证明。",
                "高维反例与自动化形式验证正成为数学家的新工具。",
            ],
        },
        "vocab": [
            {"term": "mathematics", "pos": "noun", "phonetic": "/ˌmæθˈmætɪks/", "meaning_zh": "用于研究数字、形状、结构、变化以及这些概念之间的关系...", "context_en": "In the vast world of mathematics, anything can happen."},
            {"term": "wp-content", "pos": "noun", "phonetic": "", "meaning_zh": "wp内容", "context_en": "https://example.org/wp-content/a.webp"},
            {"term": "avalanche", "pos": "noun", "phonetic": "/ˈævəlɑːntʃ/", "meaning_zh": "雪崩；大量涌现的事物", "context_en": "The AI avalanche continues to sweep over modern research."},
            {"term": "counterexample", "pos": "noun", "phonetic": "/ˈkaʊntərɪɡˌzɑːmpəl/", "meaning_zh": "反例；推翻一般猜想的实例", "context_en": "Researchers discovered a clean counterexample to the conjecture."},
            {"term": "tumultuous", "pos": "adjective", "phonetic": "/tjuːˈmʌltʃuəs/", "meaning_zh": "动荡的；剧烈变化的", "context_en": "December has reflected this tumultuous state of affairs."},
            {"term": "repositories", "pos": "noun", "phonetic": "/rɪˈpɒzɪtəriz/", "meaning_zh": "代码仓库；知识库", "context_en": "Labs quietly update online code repositories without fanfare."},
        ],
        "sentences": [
            {
                "en": "The pace of AI-generated discovery is so rapid that major labs release significant breakthroughs without fanfare.",
                "structure": "主从/结果状语从句 · so ... that ...",
                "zh": "人工智能产生发现的速度如此之快，以至于各大实验室甚至不再大张旗鼓地发布重大突破。",
            }
        ],
        "paragraphs": [
            {"index": 0, "en": "![](https://example.org/hero.webp)", "zh": ""},
            {"index": 1, "en": "In the vast world of mathematics, it now feels as if anything could happen at any moment.", "zh": "在广阔的数学世界里，现在感觉好像任何事情都可能随时发生。"},
            {"index": 2, "en": "Instead of making formal announcements, both OpenAI and Anthropic quietly update online code repositories.", "zh": "OpenAI 和 Anthropic 都没有大张旗鼓发布公告，而是悄悄更新在线代码仓库。"},
        ],
    }


def test_concise_meaning_and_pos_normalization():
    assert normalize_pos("adjective") == "adj."
    assert normalize_pos("noun") == "n."
    short = concise_meaning_zh("用于研究数字、形状、结构、变化以及这些概念之间的关系...", max_chars=14)
    assert len(short) <= 14
    assert not short.startswith("用于")


def test_select_high_value_vocab_filters_urls_and_deprioritizes_basic_words():
    picked = select_high_value_vocab(_sample_study_data()["vocab"], limit=4)
    terms = [x["term"] for x in picked]
    assert "wp-content" not in terms
    # 进阶词应排在高考/四级基础词 mathematics 之前
    assert "avalanche" in terms
    assert "counterexample" in terms
    assert "tumultuous" in terms


def test_highlight_term_html_escapes_and_marks_once():
    out = highlight_term_html("A <script> counterexample proves it.", "counterexample")
    assert "&lt;script&gt;" in out
    assert "<mark>counterexample</mark>" in out


def test_build_editorial_deck_is_one_theme_per_slide_and_clean():
    deck = build_editorial_deck(
        _sample_study_data(),
        cover_title_zh="AI 雪崩正席卷数学界",
        max_cards=8,
        fulltext=True,
    )
    kinds = [s["kind"] for s in deck["slides"]]
    # 严格顺序：封面 → 完整文章 → 单词总结 → 速测尾页
    assert kinds[0] == "cover"
    assert kinds[1] == "excerpt"
    assert kinds[-2] == "vocab"
    assert kinds[-1] == "selfcheck"
    assert deck["slides"][0]["title_zh"] == "AI 雪崩正席卷数学界"
    assert deck["slides"][0]["lead_zh"] != deck["slides"][0]["title_zh"]


def test_render_editorial_deck_html_supports_all_four_themes():
    deck = build_editorial_deck(_sample_study_data(), cover_title_zh="AI 雪崩正席卷数学界")
    assert DEFAULT_CREATOR_THEME == "apple-minimal"
    for theme in CREATOR_THEMES:
        html_out = render_editorial_deck_html(deck, ratio="xhs", theme=theme)
        assert f'class="theme--{theme}"' in html_out
        assert "https://example.org/hero.webp" not in html_out
        assert "wp-content" not in html_out
        assert "遮住右边测一测" in html_out


def test_build_and_render_article_pdf_html():
    pdf_data = build_article_pdf_data(
        _sample_study_data(),
        cover_title_zh="AI 雪崩正席卷数学界",
    )
    assert len(pdf_data["paragraphs"]) == 2
    assert pdf_data["paragraphs"][0]["para_num"] == 1
    assert pdf_data["paragraphs"][1]["para_num"] == 2
    assert any(v["term"] == "avalanche" for v in pdf_data["vocab"])
    assert len(pdf_data["sentences"]) == 1

    html_bi = render_article_pdf_html(pdf_data, bilingual=True)
    assert "AI 雪崩正席卷数学界" in html_bi
    assert "全文逐段中英双语精读" in html_bi
    assert "在广阔的数学世界里" in html_bi
    assert "avalanche" in html_bi
    assert "https://example.org/hero.webp" not in html_bi
    assert "wp-content" not in html_bi

    html_en = render_article_pdf_html(pdf_data, bilingual=False)
    assert "ENGLISH READING EDITION" in html_en
    assert "In the vast world of mathematics" in html_en
    assert "Key Vocabulary Self-Check" in html_en
    assert "avalanche" in html_en
    # 纯英文版不得出现中文译文与中文标题
    assert "在广阔的数学世界里" not in html_en
    assert "AI 雪崩正席卷数学界" not in html_en
    assert "雪崩；大量涌现的事物" not in html_en
    assert "https://example.org/hero.webp" not in html_en
    assert "wp-content" not in html_en

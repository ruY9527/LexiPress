"""LexiPress v3.2 · 规范 6.1 九类核心场景回归测试。

覆盖：术语表纠错 / 图注过滤 / POS 消歧与短语抽取 / 超 18 图拆篇 /
品牌落款与 notes PDF / 设置与密钥安全 / 备份与防 zip-slip 恢复 /
公众号富文本 / 剪藏一条龙。全部离线、零 Key、零 Chromium。
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import types
import zipfile
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.admin import routes_api as api  # noqa: E402
from src.admin.app import create_app  # noqa: E402
from src.admin.tasks import TaskManager  # noqa: E402
from src.backup import (  # noqa: E402
    BACKUP_ALLOWLIST,
    create_backup_zip,
    restore_backup_zip,
)
from src.creator_pack import generate_creator_copywriting  # noqa: E402
from src.creator_slides import (  # noqa: E402
    build_article_pdf_data,
    build_editorial_deck,
    part_title_candidates,
    render_article_pdf_html,
    render_editorial_deck_html,
    split_overflow_cards,
)
from src.dict_enricher import DictEnricher, infer_context_pos  # noqa: E402
from src.glossary import apply_zh_glossary, extract_phrases, load_glossary  # noqa: E402
from src.models import Difficulty, ParsedArticle  # noqa: E402
from src.social_bridge import build_wechat_rich_html  # noqa: E402
from src.storage import Storage  # noqa: E402
from src.utils import is_image_or_noise_paragraph  # noqa: E402


# ---------------------------------------------------------------------------
# 1 · 术语表纠错（语境感知）
# ---------------------------------------------------------------------------
def test_glossary_context_aware_fixes():
    table = load_glossary()
    assert apply_zh_glossary("广达杂志报道了特伦斯·陶。", glossary=table) == "Quanta Magazine报道了陶哲轩。"

    # 只有英文原文命中 Anthropic 时才修正，避免误伤普通 human-generated
    corrected = apply_zh_glossary("这是一篇人类生成的文章。", "An Anthropic model wrote it.", table)
    assert "Anthropic 生成的文章" in corrected
    untouched = apply_zh_glossary("这是一篇人类生成的文章。", "human-generated content", table)
    assert "人类生成的文章" in untouched


# ---------------------------------------------------------------------------
# 2 · 图注 / 署名噪音过滤
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "5W Infographics for Quanta Magazine",
        "Photo by John Doe",
        "Illustration: Jane Roe",
        "Credit: Getty Images",
        "Courtesy of the author",
    ],
)
def test_short_caption_noise_is_filtered(text):
    assert is_image_or_noise_paragraph(text) is True


def test_normal_prose_is_not_filtered():
    prose = "Researchers published a careful proof that settles a long-standing conjecture in mathematics."
    assert is_image_or_noise_paragraph(prose) is False


# ---------------------------------------------------------------------------
# 3 · POS 词性消歧 + 短语抽取
# ---------------------------------------------------------------------------
def test_context_pos_prefers_adjective_for_significant_results():
    assert infer_context_pos("significant", "significant results") == "adjective"


def test_fetch_definition_honors_preferred_pos(monkeypatch, tmp_path):
    import src.dict_enricher as de

    payload = [
        {
            "phonetic": "/ˈsɪɡnɪfɪkənt/",
            "meanings": [
                {"partOfSpeech": "noun", "definitions": [{"definition": "a token or sign"}]},
                {"partOfSpeech": "adjective", "definitions": [{"definition": "sufficiently great"}]},
            ],
        }
    ]

    class FakeResponse:
        status_code = 200

        def json(self):
            return payload

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            return FakeResponse()

    fake_httpx = types.SimpleNamespace(Timeout=lambda *a, **k: None, AsyncClient=FakeClient)
    monkeypatch.setattr(de, "_get_httpx", lambda: fake_httpx)
    enricher = DictEnricher(cache_path=tmp_path / "dict_cache.json")
    result = asyncio.run(enricher._fetch_definition("significant", preferred_pos="adjective"))
    assert result["pos"] == "adjective"
    assert "sufficiently great" in result["meaning_en"]
    assert "token" not in result["meaning_en"]


def test_phrase_extraction_from_article_body():
    body = [
        "The team announced the result without ceremony.",
        "Two follow-up papers appeared in quick succession.",
    ]
    picked = extract_phrases(body, limit=3)
    phrases = {item["phrase"] for item in picked}
    assert "without ceremony" in phrases
    assert "in quick succession" in phrases
    assert len(picked) <= 3
    assert all(item["meaning_zh"] for item in picked)


# ---------------------------------------------------------------------------
# 4 · 超 18 图自动拆上 / 下篇
# ---------------------------------------------------------------------------
def _png(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 24)
    return path


def test_overflow_auto_splits_22_cards_into_two_parts(tmp_path):
    src_dir = tmp_path / "src_cards"
    files = [_png(src_dir / f"{i:02d}_card.png") for i in range(1, 23)]
    cards_dir = tmp_path / "cards"
    card_result = {"card_files": [str(p) for p in files]}

    parts = split_overflow_cards(
        card_result,
        cards_dir,
        overflow_mode="auto",
        deck={"cover_title_zh": "外刊精读AI 数学突破"},
    )

    assert len(parts) == 2
    assert card_result["overflow_split"] is True
    for idx, part in enumerate(parts, start=1):
        assert part["part"] == idx
        assert part["card_count"] <= 18
        assert (cards_dir / f"part{idx}" / "01_cover.png").is_file()
        assert Path(part["zip_path"]).is_file()
        assert all(Path(path).is_file() for path in part["files"])
    assert "上篇" in " ".join(parts[0]["title_candidates"])
    assert "下篇" in " ".join(parts[1]["title_candidates"])
    assert all(len(title) <= 20 for title in part_title_candidates("外刊精读AI 数学突破", 1))

    # 文案里含上/下篇标题与素材 ZIP
    article = ParsedArticle(
        id="2026-12-13-split-demo",
        title="AI math",
        source="Quanta Magazine",
        difficulty=Difficulty.B2,
        paragraphs=[{"index": 0, "en": "A careful proof settles an old conjecture.", "zh": "一项严谨证明解决了旧猜想。"}],
    )
    copy = generate_creator_copywriting(article, card_parts=parts)
    assert "连载拆篇标题" in copy["xiaohongshu_md"]
    assert "上篇" in copy["xiaohongshu_md"]
    assert "下篇" in copy["xiaohongshu_md"]


def test_overflow_compact_mode_does_not_split(tmp_path):
    files = [_png(tmp_path / "src" / f"{i:02d}.png") for i in range(1, 23)]
    card_result = {"card_files": [str(p) for p in files]}
    parts = split_overflow_cards(card_result, tmp_path / "cards", overflow_mode="compact")
    assert parts == []
    assert card_result["card_parts"] == []


# ---------------------------------------------------------------------------
# 5 · 自定义品牌落款 + notes 分栏 PDF
# ---------------------------------------------------------------------------
def _study_data() -> dict:
    return {
        "article_id": "2026-12-13-brand-demo",
        "metadata": {
            "title": "A Quiet Revolution in Mathematics",
            "source": "Quanta Magazine",
            "published_at": "2026-12-13",
            "difficulty": "C1",
            "word_count": 800,
        },
        "overview": {"summary_zh": "数学研究正在被新的证明工具改写。", "takeaways": ["自动化验证逐渐普及。"]},
        "vocab": [
            {
                "term": "counterexample",
                "pos": "noun",
                "phonetic": "/ˈkaʊntərɪɡzɑːmpəl/",
                "meaning_zh": "反例",
                "context_en": "They found a clean counterexample.",
            }
        ],
        "sentences": [],
        "paragraphs": [
            {
                "index": 0,
                "en": "They found a clean counterexample to the conjecture last year.",
                "zh": "他们去年找到了该猜想的一个简洁反例。",
            }
        ],
    }


def test_brand_footer_and_notes_pdf_render():
    brand = {
        "brand_name": "TestPress 精读社",
        "brand_subtitle": "每日外刊精读 · 测试版",
        "footer_note": "仅供测试交流",
    }
    deck = build_editorial_deck(_study_data(), cover_title_zh="数学革命", max_cards=4, brand=brand)
    deck_html = render_editorial_deck_html(deck, brand=brand)
    assert "TestPress 精读社" in deck_html
    assert "仅供测试交流" in deck_html

    pdf_data = build_article_pdf_data(_study_data(), cover_title_zh="数学革命", brand=brand)
    notes_html = render_article_pdf_html(pdf_data, variant="notes", brand=brand)
    assert "notes-grid" in notes_html
    assert "notes-lines" in notes_html
    assert "TestPress 精读社" in notes_html


# ---------------------------------------------------------------------------
# 6 · 系统设置与密钥安全
# ---------------------------------------------------------------------------
def test_settings_api_masks_key_and_persists(monkeypatch, tmp_path):
    import src.config as config

    settings_file = tmp_path / "settings.yaml"
    settings_file.write_text(yaml.safe_dump({"site": {"title": "Old Title"}}), encoding="utf-8")
    monkeypatch.setattr(config, "SETTINGS_FILE", settings_file)

    env_file = tmp_path / ".env"
    env_file.write_text("LLM_API_KEY=sk-super-secret-1234\n", encoding="utf-8")
    monkeypatch.setattr(api, "ENV_FILE", env_file)
    monkeypatch.setenv("LLM_API_KEY", "sk-super-secret-1234")

    with TestClient(create_app()) as client:
        response = client.get("/api/settings")
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["llm_api_key_set"] is True
        assert "***" in data["llm_api_key_masked"]
        assert "sk-super-secret-1234" not in response.text
        assert "sk-super-secret-1234" not in json.dumps(data, ensure_ascii=False)

        saved = client.put(
            "/api/settings",
            json={"sections": {"site": {"title": "New Title"}, "creator_brand": {"brand_name": "Brand X"}}},
        )
        assert saved.status_code == 200
        assert "sk-super-secret-1234" not in saved.text

    persisted = yaml.safe_load(settings_file.read_text(encoding="utf-8"))
    assert persisted["site"]["title"] == "New Title"
    assert persisted["creator_brand"]["brand_name"] == "Brand X"


def test_settings_api_rejects_unknown_section(monkeypatch, tmp_path):
    import src.config as config

    settings_file = tmp_path / "settings.yaml"
    settings_file.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(config, "SETTINGS_FILE", settings_file)
    with TestClient(create_app()) as client:
        res = client.put("/api/settings", json={"sections": {"not_allowed": {"x": 1}}})
        assert res.status_code == 422


# ---------------------------------------------------------------------------
# 7 · 整库备份与防 zip-slip 恢复
# ---------------------------------------------------------------------------
@pytest.fixture()
def backup_root(tmp_path, monkeypatch):
    import src.backup as backup

    user_root = tmp_path / "user_data"
    (user_root / "data").mkdir(parents=True)
    (user_root / "config").mkdir()
    db = user_root / "data" / "lexipress.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE demo (value TEXT)")
    conn.execute("INSERT INTO demo VALUES ('hello')")
    conn.commit()
    conn.close()
    (user_root / "data" / "index.json").write_text('{"articles": []}', encoding="utf-8")
    (user_root / "config" / "settings.yaml").write_text("site:\n  title: Demo\n", encoding="utf-8")
    (user_root / ".env").write_text("LLM_API_KEY=sk-must-not-be-backed-up\n", encoding="utf-8")
    backups = user_root / "data" / "backups"
    backups.mkdir()
    monkeypatch.setattr(backup, "USER_DATA_ROOT", user_root)
    monkeypatch.setattr(backup, "BACKUP_ROOT", backups)
    return user_root, backups


def test_backup_excludes_env_and_restores_with_snapshot(backup_root, tmp_path):
    user_root, backups = backup_root
    dest = backups / "backup_test.zip"
    created = create_backup_zip(dest)
    assert created["file_count"] > 0
    with zipfile.ZipFile(dest) as zf:
        names = zf.namelist()
        assert "backup_meta.json" in names
        assert "data/lexipress.db" in names
        assert ".env" not in names
        assert not any(name.startswith("dist/") or name.startswith("logs/") for name in names)

    # 合法恢复：写入 glossary.json，并先生成 pre_restore 快照
    (user_root / "data" / "glossary.json").write_text('{"version": 1}', encoding="utf-8")
    valid_zip = tmp_path / "valid.zip"
    with zipfile.ZipFile(valid_zip, "w") as zf:
        zf.writestr("data/glossary.json", '{"version": 2, "post_zh_fixes": {}}')
        zf.writestr("backup_meta.json", json.dumps({"version": 1}))
    result = restore_backup_zip(valid_zip)
    assert json.loads((user_root / "data" / "glossary.json").read_text(encoding="utf-8"))["version"] == 2
    assert Path(result["pre_restore_path"]).name.startswith("pre_restore_")
    assert Path(result["pre_restore_path"]).is_file()


def test_restore_rejects_zip_slip(backup_root, tmp_path):
    user_root, _ = backup_root
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("../evil.txt", "should never be written")
    with pytest.raises(ValueError, match="越界|非法"):
        restore_backup_zip(evil)
    assert not (user_root.parent / "evil.txt").exists()


def test_backup_allowlist_never_accepts_env():
    assert ".env" not in BACKUP_ALLOWLIST
    from src.backup import is_allowed_member

    assert is_allowed_member("data/lexipress.db") is True
    assert is_allowed_member("../evil.txt") is False
    assert is_allowed_member("data/../../evil.txt") is False


# ---------------------------------------------------------------------------
# 8 · 公众号富文本 HTML
# ---------------------------------------------------------------------------
def test_wechat_rich_html_is_inline_only_and_has_both_pdfs(tmp_path):
    pack_dir = tmp_path / "pack"
    copy_dir = pack_dir / "copywriting"
    copy_dir.mkdir(parents=True)
    (copy_dir / "article_bilingual.md").write_text(
        "\n".join(
            [
                "# 数学革命正在发生",
                "> 英文原题：A Quiet Revolution in Mathematics",
                "## 核心导读",
                "自动化验证改变了数学证明的生产方式。",
                "## 正文",
                "**¶1** A careful proof settles an old conjecture.",
                "一项严谨证明解决了长期悬而未决的猜想。",
                "## 核心词汇",
                "- counterexample · 反例",
            ]
        ),
        encoding="utf-8",
    )
    manifest = {
        "title": "A Quiet Revolution in Mathematics",
        "source": "Quanta Magazine",
        "difficulty": "C1",
        "word_count": 800,
        "pdf": {
            "bilingual_pdf": "/pdf/demo_bilingual.pdf",
            "en_only_pdf": "/pdf/demo_en_only.pdf",
            "notes_pdf": "/pdf/demo_notes.pdf",
        },
        "copywriting": {"article_bilingual": str(copy_dir / "article_bilingual.md")},
    }
    html = build_wechat_rich_html(manifest, pack_dir)
    assert "<script" not in html.lower()
    assert "<style" not in html.lower()
    assert "style=" in html
    assert "自动化验证改变了数学证明的生产方式" in html
    assert "A careful proof settles an old conjecture." in html
    assert "counterexample" in html
    assert "双语精读 PDF" in html
    assert "纯英文盲读 PDF" in html
    assert "获取本文双语精读资料" in html


# ---------------------------------------------------------------------------
# 9 · 剪藏一条龙 API
# ---------------------------------------------------------------------------
@pytest.fixture()
def clip_client(tmp_path, monkeypatch):
    import src.creator_pack as creator_pack
    import src.parser as parser_module

    store = Storage(
        db_path=tmp_path / "db.sqlite",
        index_path=tmp_path / "index.json",
        parsed_dir=tmp_path / "parsed",
    )
    monkeypatch.setattr(api, "get_storage", lambda: store)
    monkeypatch.setattr(api, "TASKS", TaskManager())

    calls: list[str] = []

    class FakeParseService:
        def __init__(self, *args, **kwargs):
            pass

        async def parse_by_id(self, article_id, **kwargs):
            calls.append("parse")
            return {"ok": True, "article_id": article_id}

    async def fake_pack(**kwargs):
        calls.append("creator_pack")
        return {"pack_name": "demo-pack"}

    monkeypatch.setattr(parser_module, "ParseService", FakeParseService)
    monkeypatch.setattr(creator_pack, "run_creator_pack", fake_pack)
    with TestClient(create_app()) as client:
        yield client, calls


def test_clip_one_stop_validates_flags_and_queues(clip_client):
    client, calls = clip_client
    base = {
        "url": "https://example.org/v32-clip",
        "title": "One-stop clipping",
        "text": (
            "This paragraph contains enough original English words to pass the clipper threshold. "
            "A second sentence keeps the extraction stable for the close-reading pipeline."
        ),
    }

    # 字符串 true 必须被拒绝（不能当作布尔值）
    bad = client.post("/api/articles/clip", json={**base, "auto_parse": "true"})
    assert bad.status_code == 422
    assert client.post("/api/articles/clip", json={**base, "card_template": "not-a-theme"}).status_code == 422
    assert client.post("/api/articles/clip", json={**base, "audio_mode": "fast"}).status_code == 422

    ok = client.post(
        "/api/articles/clip",
        json={
            **base,
            "auto_parse": False,
            "auto_creator_pack": True,
            "card_template": "apple-minimal",
            "audio_mode": "none",
        },
    )
    assert ok.status_code == 200
    data = ok.json()["data"]
    assert data["creator_url"] == "/creator"
    assert data["auto_result"]["stage"] == "creator_pack"
    assert calls == ["parse", "creator_pack"]

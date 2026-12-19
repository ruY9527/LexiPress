"""v3.5.0 离线单元测试套组：模块物理拆分、LLM 分模型/按日汇总、免 Key 增量回补、有声短视频增强。"""

from __future__ import annotations

import ast
import json
from datetime import date
from pathlib import Path

from src import __version__
from src.backfill import backfill_parsed_articles
from src.creator_copywriting import build_clean_zh_overview, generate_creator_copywriting
from src.creator_pack import (
    build_clean_zh_overview as cp_build_clean_zh_overview,
    generate_creator_copywriting as cp_generate_creator_copywriting,
)
from src.models import ArticleOverview, Difficulty, ParagraphPair, ParsedArticle
from src.social_bridge import build_wechat_rich_html as sb_build_wechat_rich_html
from src.social_wechat import build_wechat_rich_html
from src.storage import Storage
from src.video_composer import (
    CLIP_MAX_SECONDS,
    CLIP_MAX_SLIDES,
    build_ffmpeg_command,
    compose_pack_video,
)


def test_v35_version_and_spec_syntax() -> None:
    assert __version__ == "3.5.0"
    spec_path = Path("packaging/windows/lexipress.spec")
    source = spec_path.read_text(encoding="utf-8")
    ast.parse(source)
    assert "src.backfill" in source
    assert "src.social_wechat" in source
    assert "src.creator_copywriting" in source


def test_physical_module_split_exports_same_functions(tmp_path: Path) -> None:
    # 验证 social_bridge 与 creator_pack 真正委托给领域模块（同一函数对象）
    assert sb_build_wechat_rich_html is build_wechat_rich_html
    assert cp_generate_creator_copywriting is generate_creator_copywriting
    assert cp_build_clean_zh_overview is build_clean_zh_overview

    # 离线验证拆出后的 build_wechat_rich_html 功能正常且纯内联
    pack_dir = tmp_path / "pack_demo"
    (pack_dir / "copywriting").mkdir(parents=True)
    (pack_dir / "copywriting" / "article_bilingual.md").write_text(
        "# 测试标题\n\n## 核心导读\n\n这是一段导读。\n\n## 正文双语对照\n\n**¶01** Hello world.\n\n你好世界。\n",
        encoding="utf-8",
    )
    html_out = build_wechat_rich_html({"title": "Hello", "source": "Quanta"}, pack_dir)
    assert "<script" not in html_out.lower()
    assert "<style" not in html_out.lower()
    assert "你好世界。" in html_out

    # 离线验证拆出后的 generate_creator_copywriting 输出 4 套文案
    article = ParsedArticle(
        id="demo-v35",
        original_url="https://example.com/demo",
        title="How AI Helps Math",
        source="Quanta Magazine",
        published_at="2026-12-19",
        difficulty=Difficulty.B2,
        word_count=120,
        overview=ArticleOverview(
            summary_zh="本文讨论人工智能如何辅助数学研究，并拆解核心表达与关键论证过程。",
            takeaways=["AI 可以加速猜想验证。", "人类直觉依然不可或缺。"],
        ),
        paragraphs=[
            ParagraphPair(index=0, en="AI is changing how mathematicians explore new conjectures.", zh="AI 正在改变数学家探索新猜想的方式。"),
        ],
    )
    out = generate_creator_copywriting(article, title_zh="AI如何改写数学研究")
    assert out["xhs_payload"]["title"]
    assert len(out["xhs_payload"]["title"]) <= 20
    assert "AI如何改写数学研究" in out["article_bilingual_md"]


def test_llm_usage_summary_by_model_and_daily(tmp_path: Path) -> None:
    storage = Storage(db_path=tmp_path / "test.db", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")
    storage.init_db()
    storage.record_llm_usage(
        task_type="translate",
        article_id="a1",
        model="gpt-4o-mini",
        prompt_tokens=1000,
        completion_tokens=500,
        latency_ms=400,
        ok=True,
    )
    storage.record_llm_usage(
        task_type="parse",
        article_id="a1",
        model="gpt-4o",
        prompt_tokens=2000,
        completion_tokens=800,
        latency_ms=1200,
        ok=True,
    )
    storage.record_llm_usage(
        task_type="parse",
        article_id="a2",
        model="gpt-4o",
        prompt_tokens=500,
        completion_tokens=0,
        latency_ms=800,
        ok=False,
        error_message="timeout",
    )

    summary = storage.get_llm_usage_summary(days=30)
    assert "by_model" in summary
    assert set(summary["by_model"].keys()) == {"gpt-4o-mini", "gpt-4o"}
    assert summary["by_model"]["gpt-4o-mini"]["calls"] == 1
    assert summary["by_model"]["gpt-4o"]["calls"] == 2
    assert summary["by_model"]["gpt-4o"]["failures"] == 1
    assert summary["by_model"]["gpt-4o"]["avg_latency_ms"] == 1000
    assert summary["daily"]
    assert summary["daily"][-1]["date"] == date.today().isoformat()
    assert summary["daily"][-1]["calls"] == 3


def test_backfill_parsed_articles_dry_run_and_idempotent(tmp_path: Path) -> None:
    parsed_dir = tmp_path / "parsed"
    parsed_dir.mkdir(parents=True)
    article_file = parsed_dir / "demo.json"
    article_file.write_text(
        json.dumps(
            {
                "id": "demo",
                "title": "Demo",
                "overview": {"summary_zh": "广达杂志发表了一篇新文章。"},
                "paragraphs": [
                    {
                        "index": 0,
                        "en": "They moved in quick succession without ceremony to solve the problem.",
                        "zh": "特伦斯·陶迅速出手解决了这个问题。",
                    }
                ],
                "vocab": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # dry_run 不落盘
    dry = backfill_parsed_articles(parsed_dir=parsed_dir, dry_run=True)
    assert dry["scanned"] == 1
    assert dry["updated_articles"] == 1
    assert dry["glossary_edits"] >= 2
    raw_after_dry = json.loads(article_file.read_text(encoding="utf-8"))
    assert "广达杂志" in raw_after_dry["overview"]["summary_zh"]

    # 正式回补写入术语修正 + 地道短语
    real = backfill_parsed_articles(parsed_dir=parsed_dir, dry_run=False)
    assert real["updated_articles"] == 1
    updated = json.loads(article_file.read_text(encoding="utf-8"))
    assert "Quanta Magazine" in updated["overview"]["summary_zh"]
    assert "陶哲轩" in updated["paragraphs"][0]["zh"]
    assert any(v.get("pos") == "phr." for v in updated["vocab"])

    # 二次执行幂等，术语改动为 0
    again = backfill_parsed_articles(parsed_dir=parsed_dir, dry_run=False)
    assert again["glossary_edits"] == 0


def test_video_composer_clip_mode_fade_and_progress(tmp_path: Path) -> None:
    concat_file = tmp_path / "slides.txt"
    audio_file = tmp_path / "audio.mp3"
    out_file = tmp_path / "out.mp4"
    concat_file.write_text("file 'a.png'\n", encoding="utf-8")
    audio_file.write_bytes(b"ID3")

    argv = build_ffmpeg_command(
        concat_file,
        audio_file,
        out_file,
        aspect="9x16",
        mode="clip",
        duration_sec=60.0,
        fade_transition=True,
        show_progress_bar=True,
        ffmpeg_bin="ffmpeg",
    )
    assert "-t" in argv
    t_idx = argv.index("-t")
    assert float(argv[t_idx + 1]) == CLIP_MAX_SECONDS
    vf = argv[argv.index("-vf") + 1]
    assert "drawbox=" in vf
    assert "fade=t=in" in vf
    assert "fade=t=out" in vf
    assert "-af" in argv

    # 端到端离线 compose_pack_video（注入假 ffmpeg + runner）
    root = tmp_path / "creator"
    pack = root / "2026-12-19_demo"
    (pack / "cards").mkdir(parents=True)
    (pack / "audio").mkdir(parents=True)
    for i in range(6):
        (pack / "cards" / f"{i:02d}_card.png").write_bytes(b"\x89PNG")
    (pack / "audio" / "track.mp3").write_bytes(b"ID3")
    (pack / "manifest.json").write_text(
        json.dumps({"audio": {"duration_sec": 90.0}}, ensure_ascii=False),
        encoding="utf-8",
    )
    fake_ffmpeg = tmp_path / "ffmpeg.exe"
    fake_ffmpeg.write_bytes(b"MZ")

    def fake_runner(cmd: list[str] | tuple[str, ...]) -> tuple[int, str, str]:
        if "-version" in cmd:
            return 0, "ffmpeg version 7.0-fake", ""
        Path(cmd[-1]).write_bytes(b"MP4DATA")
        return 0, "", ""

    res = compose_pack_video(
        pack,
        aspect="9x16",
        mode="clip",
        fade_transition=True,
        show_progress_bar=True,
        ffmpeg_path=str(fake_ffmpeg),
        output_root=root,
        runner=fake_runner,
    )
    assert res["ok"] is True
    assert res["mode"] == "clip"
    assert res["slides_count"] == CLIP_MAX_SLIDES
    assert res["duration_sec"] == CLIP_MAX_SECONDS
    assert res["rel_path"] == "video/clip_9x16.mp4"
    manifest = json.loads((pack / "manifest.json").read_text(encoding="utf-8"))
    assert "clip_9x16" in manifest["videos"]

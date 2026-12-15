"""NeuralPodcastTTS（v2.2 Track B · 播客级神经语音）。

设计要点（与 `plan/10` 第 3 模块一致）：

1. **惰性导入**：`edge_tts` 只在真正合成时才 import，因此
   `python main.py --build-only` 与 `requirements-build.txt` 完全不受影响。
2. **逐段合成**：按英文段落切分，逐段合成后用「每段独立 MP3 字节长度」
   反推时长（edge-tts 流式返回 mp3，实际码率稳定），累计出段落时间轴，
   供前台 `timeupdate` 驱动 `.is-speaking` 高亮。
3. **双模式输出**：`public_audio_base_url` 非空 → 外链 CDN；否则落
   `data/audio/<id>.mp3`，构建时由 builder 复制到 `dist/audio/`。
4. **绝不破坏存量资产**：合成失败时保留原有 `audio_url` / `audio_segments`，
   只把错误信息抛出给调用方（后台可见），不写半成品 JSON。
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .config import AUDIO_DIR, load_settings
from .models import AudioSegment, ParsedArticle, utc_now_iso
from .utils import safe_audio_stem

_MD_IMAGE_RE = re.compile(r"^!\[[^\]]*\]\([^)]+\)$")
DEFAULT_ZH_VOICE = "zh-CN-XiaoxiaoNeural"

# 每段独立 MP3 的默认码率估计（edge-tts 输出 audio-24khz-48kbitrate-mono-mp3）
DEFAULT_MP3_BITRATE_KBPS = 48.0

# 段落最短可播长度，避免空白段产生 0 字节片段
MIN_PARAGRAPH_CHARS = 2


class TTSError(RuntimeError):
    """神经语音合成失败（缺依赖、网络问题、空正文等）。"""


@dataclass
class SynthesisResult:
    """一次合成产出的落盘信息。"""

    article_id: str
    audio_url: str
    voice: str
    duration_sec: float
    segments: list[AudioSegment]
    local_path: Path | None = None
    from_public_base: bool = False
    bytes_total: int = 0
    srt_path: Path | None = None
    vtt_path: Path | None = None


def edge_tts_available() -> bool:
    """是否装了 `edge-tts`（惰性探测，import 失败即视为不可用）。"""

    try:
        import edge_tts  # noqa: F401
    except Exception:  # noqa: BLE001 - 缺包/环境异常统一视为不可用
        return False
    return True


def _mp3_seconds(num_bytes: int, bitrate_kbps: float = DEFAULT_MP3_BITRATE_KBPS) -> float:
    """按比特率把 MP3 字节数换算成秒数。"""

    if num_bytes <= 0 or bitrate_kbps <= 0:
        return 0.0
    return round(num_bytes * 8 / (bitrate_kbps * 1000), 3)


class PodcastTTSService:
    """把 `ParsedArticle` 的英文段落合成为带时间轴的播客 MP3。"""

    def __init__(self, settings=None, audio_dir: Path | None = None):
        self.settings = settings or load_settings()
        self.audio_dir = Path(audio_dir) if audio_dir else AUDIO_DIR

    # ------------------------------------------------------------------
    # 对外
    # ------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.settings.tts, "enabled", True))

    def capability(self) -> dict[str, Any]:
        """后台按钮的可用性探测结果。"""

        installed = edge_tts_available()
        return {
            "enabled": self.enabled,
            "installed": installed,
            "ready": bool(self.enabled and installed),
            "voice": self.settings.tts.voice,
            "voices": self.settings.tts.voice_options(),
            "public_audio_base_url": self.settings.tts.public_audio_base_url,
            "output_subdir": self.settings.tts.output_subdir,
            "message": ""
            if installed
            else "未安装 edge-tts，无法合成神经语音；前台会自动回退到浏览器 Web Speech 逐段伴读。",
        }

    def output_path(self, article_id: str) -> Path:
        """站内音频落盘路径 `data/audio/<safe-id>.mp3`。"""

        return self.audio_dir / f"{safe_audio_stem(article_id)}.mp3"

    def resolve_audio_url(self, article_id: str) -> str:
        """根据配置决定写入 `audio_url` 的值（外链或站内相对路径）。"""

        base = (self.settings.tts.public_audio_base_url or "").rstrip("/")
        stem = safe_audio_stem(article_id)
        rel = f"{self.settings.tts.output_subdir}/{stem}.mp3"
        if base:
            return f"{base}/{rel}"
        return f"data/{self.settings.tts.output_subdir}/{stem}.mp3"

    async def synthesize_article(
        self,
        article: ParsedArticle,
        *,
        voice: str = "",
        rate: str = "",
        write_back: bool = True,
    ) -> tuple[ParsedArticle, SynthesisResult]:
        """合成整篇文章，返回（更新后的文章, 结果摘要）。

        `write_back=True` 时会把音频字段写回 `article` 对象本身（调用方负责
        再原子落盘）；设为 False 便于测试与预览。
        """

        if not self.enabled:
            raise TTSError("神经语音功能在 config/settings.yaml 的 tts.enabled 已关闭")
        if not edge_tts_available():
            raise TTSError(
                "未安装 edge-tts。请执行 `pip install \"edge-tts>=6.1.12\"`（注意：不要装进 requirements-build.txt）。"
            )

        texts = self._paragraph_texts(article)
        if not texts:
            raise TTSError("该文章没有可朗读的英文段落")

        chosen_voice = (voice or self.settings.tts.voice).strip() or self.settings.tts.voice
        chosen_rate = (rate or self.settings.tts.rate).strip() or self.settings.tts.rate
        # 时间轴必须与写入 MP3 的字节流严格对齐。各段字节紧密拼接、不写静音帧，
        # 因此这里绝不叠加 paragraph_pause_sec 这类未落盘的虚拟停顿。

        chunks: list[tuple[int, bytes]] = []
        for para_index, text in texts:
            audio_bytes = await self._speak(text, chosen_voice, chosen_rate)
            if not audio_bytes:
                continue
            chunks.append((para_index, audio_bytes))

        if not chunks:
            raise TTSError("所有段落都合成失败，请检查网络或音色名称")

        self.audio_dir.mkdir(parents=True, exist_ok=True)
        target = self.output_path(article.id)
        tmp = target.with_suffix(".mp3.tmp")

        segments: list[AudioSegment] = []
        cursor = 0.0
        total_bytes = 0
        try:
            with tmp.open("wb") as fh:
                for para_index, audio_bytes in chunks:
                    fh.write(audio_bytes)
                    total_bytes += len(audio_bytes)
                    dur = _mp3_seconds(len(audio_bytes))
                    start = round(cursor, 3)
                    end = round(cursor + dur, 3)
                    segments.append(AudioSegment(para_index=para_index, start_sec=start, end_sec=end))
                    cursor = end  # 下一段紧接上一段 end，不产生未写入音频的空白
            tmp.replace(target)
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            raise TTSError(f"写入音频文件失败：{exc}") from exc

        duration = round(segments[-1].end_sec if segments else 0.0, 3)
        url = self.resolve_audio_url(article.id)

        if write_back:
            article.audio_url = url
            article.audio_voice = chosen_voice
            article.audio_duration_sec = duration
            article.audio_segments = segments
            setattr(article, "audio_generated_at", utc_now_iso())

        # v3.3：同步生成 .bilingual.srt 与 .en.vtt 字幕，供剪映短视频与阅读站字幕轨使用
        srt_file: Path | None = None
        vtt_file: Path | None = None
        if segments:
            prev_segments = article.audio_segments
            article.audio_segments = segments
            try:
                srt_text = build_srt_content(article, mode="bilingual")
                vtt_text = build_vtt_content(article, mode="en")
            finally:
                if not write_back:
                    article.audio_segments = prev_segments
            if srt_text:
                srt_file = target.with_suffix(".bilingual.srt")
                srt_file.write_text(srt_text, encoding="utf-8")
            if vtt_text:
                vtt_file = target.with_suffix(".en.vtt")
                vtt_file.write_text(vtt_text, encoding="utf-8")

        result = SynthesisResult(
            article_id=article.id,
            audio_url=url,
            voice=chosen_voice,
            duration_sec=duration,
            segments=segments,
            local_path=target,
            from_public_base=bool(self.settings.tts.public_audio_base_url),
            bytes_total=total_bytes,
            srt_path=srt_file,
            vtt_path=vtt_file,
        )

        return article, result

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    @staticmethod
    def _paragraph_texts(article: ParsedArticle) -> list[tuple[int, str]]:
        out: list[tuple[int, str]] = []
        for para in article.paragraphs:
            text = (para.en or "").strip()
            if len(text) < MIN_PARAGRAPH_CHARS or _MD_IMAGE_RE.fullmatch(text):
                continue
            out.append((int(para.index), text))
        return out

    async def synthesize_script_tracks(
        self,
        tracks: list[dict[str, Any]],
        target_mp3: Path,
        *,
        srt_path: Path | None = None,
        chapters_path: Path | None = None,
        default_rate: str = "",
    ) -> dict[str, Any]:
        """按多语种轨道列表合成完整播客 MP3，并同步产出时间轴 .srt 与章节 chapters.txt。

        每条 track 结构：
        ``{"text": str, "voice": str, "rate": str (可选), "chapter": str (可选), "subtitle": str (可选)}``
        """
        if not self.enabled:
            raise TTSError("神经语音功能在 config/settings.yaml 的 tts.enabled 已关闭")
        if not edge_tts_available():
            raise TTSError("未安装 edge-tts，无法合成播客语音")

        cleaned = [
            t for t in tracks
            if isinstance(t, dict) and len(str(t.get("text") or "").strip()) >= MIN_PARAGRAPH_CHARS
        ]
        if not cleaned:
            raise TTSError("没有可合成的语音文本轨道")

        rate_fallback = (default_rate or self.settings.tts.rate).strip() or "+0%"
        synthesized: list[tuple[dict[str, Any], bytes]] = []
        for track in cleaned:
            text = str(track["text"]).strip()
            voice = str(track.get("voice") or self.settings.tts.voice).strip()
            rate = str(track.get("rate") or rate_fallback).strip()
            audio_bytes = await self._speak(text, voice, rate)
            if audio_bytes:
                synthesized.append((track, audio_bytes))

        if not synthesized:
            raise TTSError("全部语音轨道合成失败，请检查网络或音色配置")

        target_mp3 = Path(target_mp3)
        target_mp3.parent.mkdir(parents=True, exist_ok=True)
        tmp = target_mp3.with_suffix(".mp3.tmp")

        srt_entries: list[str] = []
        chapters: list[str] = []
        cursor = 0.0
        total_bytes = 0
        try:
            with tmp.open("wb") as fh:
                for idx, (track, audio_bytes) in enumerate(synthesized, start=1):
                    fh.write(audio_bytes)
                    total_bytes += len(audio_bytes)
                    dur = _mp3_seconds(len(audio_bytes))
                    start = round(cursor, 3)
                    end = round(cursor + dur, 3)
                    cursor = end

                    chapter_title = str(track.get("chapter") or "").strip()
                    if chapter_title:
                        chapters.append(f"{format_chapter_timestamp(start)} {chapter_title}")

                    sub_text = str(track.get("subtitle") or track.get("text") or "").strip()
                    srt_entries.append(
                        f"{idx}\n{format_srt_timestamp(start)} --> {format_srt_timestamp(end)}\n{sub_text}\n"
                    )
            tmp.replace(target_mp3)
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            raise TTSError(f"写入播客音频失败：{exc}") from exc

        if srt_path is not None:
            Path(srt_path).parent.mkdir(parents=True, exist_ok=True)
            Path(srt_path).write_text("\n".join(srt_entries), encoding="utf-8")
        if chapters_path is not None:
            Path(chapters_path).parent.mkdir(parents=True, exist_ok=True)
            Path(chapters_path).write_text("\n".join(chapters) + ("\n" if chapters else ""), encoding="utf-8")

        return {
            "mp3_path": str(target_mp3),
            "srt_path": str(srt_path) if srt_path else "",
            "chapters_path": str(chapters_path) if chapters_path else "",
            "duration_sec": round(cursor, 3),
            "bytes_total": total_bytes,
            "track_count": len(synthesized),
            "chapters": chapters,
        }

    async def _speak(self, text: str, voice: str, rate: str) -> bytes:
        """单段合成，返回 MP3 字节；惰性导入 edge_tts。"""

        import edge_tts  # 惰性导入：构建纯净性红线

        communicate = edge_tts.Communicate(text, voice, rate=rate)
        buffer = bytearray()
        try:
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    buffer.extend(chunk["data"])
        except Exception as exc:  # noqa: BLE001 - 网络/服务异常统一转成 TTSError
            raise TTSError(f"edge-tts 合成失败：{exc}") from exc
        return bytes(buffer)

    def synthesize_sync(self, article: ParsedArticle, **kwargs: Any) -> tuple[ParsedArticle, SynthesisResult]:
        """同步包装，给脚本或后台线程用。"""

        return asyncio.run(self.synthesize_article(article, **kwargs))


def strip_audio_fields(article: ParsedArticle) -> ParsedArticle:
    """清空音频字段（用于回滚或重新合成前重置）。"""

    article.audio_url = ""
    article.audio_voice = ""
    article.audio_duration_sec = 0.0
    article.audio_segments = []
    return article


def plan_voice_options(settings=None) -> list[dict[str, str]]:
    """便捷取音色清单（后台模板用）。"""

    cfg = settings or load_settings()
    return cfg.tts.voice_options()


def format_srt_timestamp(seconds: float) -> str:
    """秒数 → SRT 时间戳 `HH:MM:SS,mmm`。"""
    total_ms = max(0, int(round(float(seconds) * 1000)))
    ms = total_ms % 1000
    total_s = total_ms // 1000
    s = total_s % 60
    m = (total_s // 60) % 60
    h = total_s // 3600
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def format_vtt_timestamp(seconds: float) -> str:
    """秒数 → WebVTT 时间戳 `HH:MM:SS.mmm`。"""
    total_ms = max(0, int(round(float(seconds) * 1000)))
    ms = total_ms % 1000
    total_s = total_ms // 1000
    s = total_s % 60
    m = (total_s // 60) % 60
    h = total_s // 3600
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def _subtitle_cues(article: ParsedArticle, mode: str = "bilingual") -> list[tuple[float, float, str]]:
    """按 `audio_segments` 提取合法字幕条（跳过图片与空段）。"""

    segments = list(getattr(article, "audio_segments", None) or [])
    if not segments:
        return []
    para_map = {int(p.index): p for p in (getattr(article, "paragraphs", None) or [])}
    cues: list[tuple[float, float, str]] = []
    use_mode = "en" if str(mode or "").strip().lower() == "en" else "bilingual"
    for seg in segments:
        para = para_map.get(int(seg.para_index))
        if para is None:
            continue
        en = re.sub(r"\s+", " ", str(para.en or "")).strip()
        if len(en) < MIN_PARAGRAPH_CHARS or _MD_IMAGE_RE.fullmatch(en):
            continue
        zh = re.sub(r"\s+", " ", str(para.zh or "")).strip()
        text = f"{en}\n{zh}" if (use_mode == "bilingual" and zh) else en
        start = float(seg.start_sec)
        end = max(start + 0.05, float(seg.end_sec))
        cues.append((start, end, text))
    return cues


def build_srt_content(article: ParsedArticle, *, mode: str = "bilingual") -> str:
    """根据文章段落与 `audio_segments` 生成标准 `.srt` 字幕文本。"""

    cues = _subtitle_cues(article, mode=mode)
    if not cues:
        return ""
    blocks: list[str] = []
    for idx, (start, end, text) in enumerate(cues, start=1):
        blocks.append(f"{idx}\n{format_srt_timestamp(start)} --> {format_srt_timestamp(end)}\n{text}\n")
    return "\n".join(blocks)


def build_vtt_content(article: ParsedArticle, *, mode: str = "en") -> str:
    """根据文章段落与 `audio_segments` 生成标准 WebVTT（`.vtt`）字幕文本。"""

    cues = _subtitle_cues(article, mode=mode)
    if not cues:
        return ""
    blocks: list[str] = ["WEBVTT", ""]
    for start, end, text in cues:
        blocks.append(f"{format_vtt_timestamp(start)} --> {format_vtt_timestamp(end)}\n{text}\n")
    return "\n".join(blocks)


def format_chapter_timestamp(seconds: float) -> str:
    """秒数 → 播客章节时间戳 `MM:SS`（超过 1 小时用 `HH:MM:SS`）。"""
    total_s = max(0, int(round(float(seconds))))
    s = total_s % 60
    m = (total_s // 60) % 60
    h = total_s // 3600
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def describe_segments(segments: Iterable[AudioSegment]) -> str:
    """把时间轴渲染成人类可读摘要，用于日志。"""

    items = list(segments)
    if not items:
        return "无段落时间轴"
    return " / ".join(f"P{s.para_index}@{s.start_sec:.2f}-{s.end_sec:.2f}s" for s in items)

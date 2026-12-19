"""v3.4.0 · 轻量有声跟读短视频合成器（基于本机 ffmpeg，零 Python 重依赖）。

安全与构建纯净性红线：
1. 顶层仅导入 Python 标准库与 `.config`（轻依赖），`requirements-build.txt` 保持 4 包。
2. 全部子进程均使用 `subprocess.run(argv, shell=False)`，严禁 `shell=True`。
3. 严禁引入 `moviepy` / `opencv-python` 等重依赖；本机未安装 `ffmpeg` 时给出清晰安装指引。
4. 支持 `runner` 依赖注入，单元测试可 100% 离线验证。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Literal, Sequence

from .config import OUTPUT_DIR, atomic_write_json, load_settings

AspectType = Literal["9x16", "16x9"]
VideoMode = Literal["full", "clip"]
ASPECT_SIZES: dict[str, tuple[int, int]] = {
    "9x16": (1080, 1920),
    "16x9": (1920, 1080),
}
MAX_VIDEO_SLIDES = 12
CLIP_MAX_SLIDES = 4
CLIP_MAX_SECONDS = 25.0

RunnerFn = Callable[[Sequence[str]], tuple[int, str, str]]


def _default_runner(argv: Sequence[str]) -> tuple[int, str, str]:
    completed = subprocess.run(
        list(argv),
        shell=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    return completed.returncode, completed.stdout or "", completed.stderr or ""


def probe_ffmpeg(
    custom_path: str = "",
    *,
    runner: RunnerFn | None = None,
) -> dict[str, Any]:
    """按环境变量 → 设置项 → PATH 探测本机 ffmpeg 可用性。"""

    candidates: list[str] = []
    env_bin = (os.getenv("LEXIPRESS_FFMPEG_PATH") or "").strip()
    if env_bin:
        candidates.append(env_bin)
    if (custom_path or "").strip():
        candidates.append(custom_path.strip())
    try:
        cfg_bin = (getattr(load_settings().creator_brand, "ffmpeg_path", "") or "").strip()
        if cfg_bin:
            candidates.append(cfg_bin)
    except Exception:  # noqa: BLE001
        pass
    found_path = shutil.which("ffmpeg")
    if found_path:
        candidates.append(found_path)

    resolved = ""
    for cand in candidates:
        p = Path(cand)
        if p.is_file():
            resolved = str(p)
            break

    if not resolved:
        return {
            "available": False,
            "path": "",
            "version": "",
            "hint": "未检测到本机 ffmpeg。Windows 可运行 `winget install Gyan.FFmpeg` 或在系统设置中填写 ffmpeg.exe 路径。",
        }

    run_fn = runner or _default_runner
    try:
        code, stdout, stderr = run_fn([resolved, "-version"])
        first_line = ((stdout or stderr).splitlines() or [""])[0].strip()
        if code == 0:
            return {
                "available": True,
                "path": resolved,
                "version": first_line[:120],
                "hint": "",
            }
        return {
            "available": False,
            "path": resolved,
            "version": first_line[:120],
            "hint": f"ffmpeg 执行失败（退出码 {code}）",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "available": False,
            "path": resolved,
            "version": "",
            "hint": f"探测 ffmpeg 异常：{exc}",
        }


def escape_ffmpeg_subtitle_path(path: Path | str) -> str:
    """将字幕路径安全转义为 ffmpeg `subtitles=` 滤镜参数（防滤镜注入）。"""

    raw = str(Path(path).resolve()).replace("\\", "/")
    if any(ch in raw for ch in (";", "\n", "\r", "'")):
        raise ValueError(f"字幕路径包含非法字符：{raw!r}")
    # Windows 盘符 `E:/...` 在 libass 滤镜中需要转义冒号 `E\:/...`
    return raw.replace(":", r"\:")


def _write_concat_file(slides: Sequence[Path], duration_per_slide: float, concat_path: Path) -> Path:
    concat_path.parent.mkdir(parents=True, exist_ok=True)
    dur = max(1.0, round(float(duration_per_slide), 2))
    lines: list[str] = []
    for slide in slides:
        norm = str(slide.resolve()).replace("\\", "/").replace("'", r"'\''")
        lines.append(f"file '{norm}'")
        lines.append(f"duration {dur}")
    if slides:
        last_norm = str(slides[-1].resolve()).replace("\\", "/").replace("'", r"'\''")
        lines.append(f"file '{last_norm}'")
    concat_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return concat_path


def build_ffmpeg_command(
    concat_file: Path,
    audio_path: Path,
    output_path: Path,
    *,
    aspect: AspectType = "9x16",
    mode: VideoMode = "full",
    duration_sec: float = 0.0,
    subtitle_path: Path | None = None,
    fade_transition: bool = False,
    show_progress_bar: bool = False,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    """构造纯 `list[str]` 形式的 ffmpeg 命令（严禁 shell=True）。"""

    if aspect not in ASPECT_SIZES:
        raise ValueError(f"不支持的视频比例 `{aspect}`，仅支持 9x16 / 16x9")
    if mode not in ("full", "clip"):
        raise ValueError(f"不支持的视频模式 `{mode}`，仅支持 full / clip")
    width, height = ASPECT_SIZES[aspect]

    effective_duration = float(duration_sec or 0.0)
    if mode == "clip":
        if effective_duration <= 0.0:
            effective_duration = CLIP_MAX_SECONDS
        else:
            effective_duration = min(effective_duration, CLIP_MAX_SECONDS)

    vf_parts = [
        f"scale={width}:{height}:force_original_aspect_ratio=decrease",
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=#141311",
    ]
    if show_progress_bar and effective_duration > 0.0:
        dur_str = f"{effective_duration:.2f}"
        vf_parts.append(
            f"drawbox=x=0:y=0:w='iw*min(1,t/{dur_str})':h=6:color=#c2410c@0.9:t=fill"
        )
    if subtitle_path is not None:
        esc_sub = escape_ffmpeg_subtitle_path(subtitle_path)
        margin_v = 140 if aspect == "9x16" else 48
        font_size = 18 if aspect == "9x16" else 22
        style = (
            f"FontSize={font_size},PrimaryColour=&H00FFFFFF,OutlineColour=&H00141311,"
            f"BackColour=&H80000000,BorderStyle=3,Outline=1,MarginV={margin_v}"
        )
        vf_parts.append(f"subtitles='{esc_sub}':force_style='{style}'")

    if fade_transition:
        vf_parts.append("fade=t=in:st=0:d=0.4")
        if effective_duration >= 2.0:
            out_start = max(0.5, round(effective_duration - 0.6, 2))
            vf_parts.append(f"fade=t=out:st={out_start}:d=0.6")

    vf_expr = ",".join(vf_parts)
    argv = [
        str(ffmpeg_bin),
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_file.resolve()),
        "-i",
        str(audio_path.resolve()),
        "-vf",
        vf_expr,
    ]
    if fade_transition and effective_duration >= 2.0:
        out_start = max(0.5, round(effective_duration - 0.6, 2))
        argv.extend(["-af", f"afade=t=out:st={out_start}:d=0.6"])
    if mode == "clip":
        argv.extend(["-t", f"{effective_duration:.2f}"])
    argv.extend([
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-r",
        "24",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-shortest",
        "-movflags",
        "+faststart",
        str(output_path.resolve()),
    ])
    return argv


def _pick_pack_assets(pack_dir: Path) -> tuple[list[Path], Path, Path | None, float]:
    """从素材包中定位卡片 PNG、音频 MP3 与可选双语 SRT 字幕。"""

    cards_dir = pack_dir / "cards"
    slides: list[Path] = []
    if cards_dir.is_dir():
        slides = sorted(cards_dir.glob("*.png"))
        if not slides:
            part1 = cards_dir / "part1"
            if part1.is_dir():
                slides = sorted(part1.glob("*.png"))
    slides = slides[:MAX_VIDEO_SLIDES]
    if not slides:
        raise ValueError("素材包内未找到可用于合成视频的卡片 PNG")

    audio_dir = pack_dir / "audio"
    mp3s = sorted(audio_dir.glob("*.mp3")) if audio_dir.is_dir() else []
    if not mp3s:
        raise ValueError("素材包内未找到音频 MP3，请先启用音频生成后再合成短视频")
    audio_path = mp3s[0]

    srts = sorted(audio_dir.glob("*.bilingual.srt")) if audio_dir.is_dir() else []
    if not srts and audio_dir.is_dir():
        srts = sorted(audio_dir.glob("*.srt"))
    subtitle_path = srts[0] if srts else None

    duration_sec = 0.0
    manifest_path = pack_dir / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            audio_meta = manifest.get("audio") or {}
            duration_sec = float(audio_meta.get("duration_sec") or 0.0)
        except Exception:  # noqa: BLE001
            duration_sec = 0.0
    if duration_sec <= 0.0:
        duration_sec = max(12.0, len(slides) * 4.5)
    return slides, audio_path, subtitle_path, duration_sec


def compose_pack_video(
    pack_dir: Path | str,
    *,
    aspect: AspectType = "9x16",
    mode: VideoMode = "full",
    burn_subtitles: bool = True,
    fade_transition: bool = True,
    show_progress_bar: bool = False,
    ffmpeg_path: str = "",
    output_root: Path | None = None,
    runner: RunnerFn | None = None,
) -> dict[str, Any]:
    """将素材包的卡片 + 双语音频 + 字幕合成为 MP4 短视频（full 全量 / clip 金句切片）并回写 manifest.json。"""

    if mode not in ("full", "clip"):
        raise ValueError(f"不支持的视频模式 `{mode}`，仅支持 full / clip")
    root = (Path(output_root) if output_root is not None else (OUTPUT_DIR / "creator")).resolve()
    target_dir = Path(pack_dir).resolve()
    if not target_dir.is_relative_to(root) or not target_dir.is_dir():
        raise ValueError(f"素材包目录越界或不存在：{pack_dir}")

    probe = probe_ffmpeg(ffmpeg_path, runner=runner)
    if not probe["available"]:
        raise RuntimeError(probe["hint"] or "本机未检测到可用 ffmpeg")

    slides, audio_path, subtitle_path, duration_sec = _pick_pack_assets(target_dir)
    if mode == "clip":
        slides = slides[:CLIP_MAX_SLIDES]
        effective_duration = min(duration_sec, CLIP_MAX_SECONDS)
        filename = f"clip_{aspect}.mp4"
        record_key = f"clip_{aspect}"
    else:
        effective_duration = duration_sec
        filename = f"reading_{aspect}.mp4"
        record_key = aspect

    video_dir = target_dir / "video"
    video_dir.mkdir(parents=True, exist_ok=True)
    concat_file = _write_concat_file(
        slides, effective_duration / len(slides), video_dir / f"_slides_{record_key}.txt"
    )
    output_path = video_dir / filename

    argv = build_ffmpeg_command(
        concat_file,
        audio_path,
        output_path,
        aspect=aspect,
        mode=mode,
        duration_sec=effective_duration,
        subtitle_path=(subtitle_path if burn_subtitles else None),
        fade_transition=fade_transition,
        show_progress_bar=show_progress_bar,
        ffmpeg_bin=probe["path"],
    )
    run_fn = runner or _default_runner
    code, stdout, stderr = run_fn(argv)
    if code != 0:
        tail = ((stderr or stdout).strip().splitlines() or [""])[-1]
        raise RuntimeError(f"ffmpeg 合成短视频失败（退出码 {code}）：{tail}")

    size_bytes = output_path.stat().st_size if output_path.is_file() else 0
    video_record = {
        "aspect": aspect,
        "mode": mode,
        "file": str(output_path),
        "rel_path": f"video/{filename}",
        "slides_count": len(slides),
        "duration_sec": round(effective_duration, 1),
        "subtitles_burned": bool(burn_subtitles and subtitle_path is not None),
        "fade_transition": bool(fade_transition),
        "show_progress_bar": bool(show_progress_bar),
        "size_bytes": size_bytes,
    }

    manifest_path = target_dir / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(manifest, dict):
                videos = manifest.get("videos")
                if not isinstance(videos, dict):
                    videos = {}
                videos[record_key] = video_record
                manifest["videos"] = videos
                if mode == "full":
                    manifest["video"] = video_record
                atomic_write_json(manifest_path, manifest)
        except Exception:  # noqa: BLE001
            pass

    return {
        "ok": True,
        "pack_name": target_dir.name,
        "command": argv,
        **video_record,
    }


__all__ = [
    "ASPECT_SIZES",
    "CLIP_MAX_SECONDS",
    "CLIP_MAX_SLIDES",
    "MAX_VIDEO_SLIDES",
    "build_ffmpeg_command",
    "compose_pack_video",
    "escape_ffmpeg_subtitle_path",
    "probe_ffmpeg",
]

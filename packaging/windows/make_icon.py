"""v3.1 · LexiPress Windows 图标生成器（Pillow 一次性脚本）。

用途：``assets/lexipress.ico`` 缺失时，由 ``build_windows.ps1`` 在打包前自动调用，
生成 256×256 起、含 16/24/32/48/64/128/256 多尺寸的品牌图标（红底印章 + LP 字标）。

设计红线：
1. 顶层只导入标准库；``PIL`` 在函数内惰性导入，未装 Pillow 时给出清晰提示而非崩溃。
2. 输出**幂等**：目标已存在且未加 ``--force`` 时直接跳过，不破坏设计师手工替换的图标。

用法：
    python packaging/windows/make_icon.py [--force] [--output assets/lexipress.ico]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

#: 品牌底色（与桌面窗口 / 托盘图标一致）
BRAND_BG = (155, 44, 44, 255)
BRAND_FG = (247, 245, 241, 255)

#: ICO 内嵌尺寸（Windows 资源管理器、任务栏、Alt+Tab 各取所需）
ICON_SIZES: tuple[int, ...] = (16, 24, 32, 48, 64, 128, 256)


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _load_font(size: int):
    """优先 Arial Bold，其次 DejaVu，最后退回 Pillow 内置位图字体。"""

    from PIL import ImageFont

    for name in ("arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf", "seguisb.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _draw_letterforms(draw, size: int) -> None:
    """无可用矢量字体时，用几何图形绘制 L + P（保证任何环境都能出图）。"""

    bar = int(size * 0.11)
    left = int(size * 0.26)
    top = int(size * 0.24)
    height = int(size * 0.52)

    # L：竖笔 + 底横
    draw.rectangle([(left, top), (left + bar, top + height)], fill=BRAND_FG)
    draw.rectangle([(left, top + height - bar), (left + int(size * 0.26), top + height)], fill=BRAND_FG)

    # P：竖笔 + 半环
    p_left = left + int(size * 0.31)
    draw.rectangle([(p_left, top), (p_left + bar, top + height)], fill=BRAND_FG)
    bowl_box = [
        (p_left, top),
        (p_left + int(size * 0.26), top + int(size * 0.30)),
    ]
    draw.ellipse(bowl_box, outline=BRAND_FG, width=bar)


def render_icon(size: int = 256):
    """生成单张 RGBA 品牌图（红底圆角 + LP 字标）。"""

    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        [(2, 2), (size - 3, size - 3)],
        radius=int(size * 0.22),
        fill=BRAND_BG,
    )

    text = "LP"
    font = _load_font(int(size * 0.46))
    try:
        box = draw.textbbox((0, 0), text, font=font)
        text_w = box[2] - box[0]
        text_h = box[3] - box[1]
        if text_w <= 0 or text_h <= 0:
            raise ValueError("empty text bbox")
        draw.text(
            ((size - text_w) / 2 - box[0], (size - text_h) / 2 - box[1]),
            text,
            font=font,
            fill=BRAND_FG,
        )
    except Exception:  # noqa: BLE001 - 字体不可用时退回几何字标
        _draw_letterforms(draw, size)
    return image


def write_ico(output: Path, *, force: bool = False) -> Path:
    """把多尺寸品牌图写入 ``.ico``；已存在且非 ``force`` 时跳过。"""

    target = Path(output)
    if target.exists() and not force:
        print(f"  ✓ 图标已存在，跳过生成：{target}")
        return target

    try:
        from PIL import Image  # noqa: F401  # 惰性探测依赖
    except Exception:  # noqa: BLE001
        raise RuntimeError(
            "未安装 Pillow，无法自动生成 assets/lexipress.ico；"
            "请先执行 `python -m pip install pillow` 或手工放入 256×256 的 .ico 文件"
        ) from None

    target.parent.mkdir(parents=True, exist_ok=True)
    base = render_icon(256)
    base.save(target, format="ICO", sizes=[(s, s) for s in ICON_SIZES])
    print(f"  ✓ 已生成 Windows 图标：{target}（{', '.join(str(s) for s in ICON_SIZES)} px）")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 LexiPress Windows 多尺寸图标")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的 .ico")
    parser.add_argument(
        "--output",
        default="",
        help="输出路径（默认 <repo>/assets/lexipress.ico）",
    )
    args = parser.parse_args(argv)

    output = Path(args.output) if args.output else _project_root() / "assets" / "lexipress.ico"
    try:
        write_ico(output, force=args.force)
    except RuntimeError as exc:
        print(f"  ✗ {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

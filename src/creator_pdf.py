"""v3.4.0 · 素材工厂 A4 PDF 导出领域模块（双语精读 / 纯英阅读 / 分栏笔记）。

对外统一暴露 PDF 渲染与导出入口，保持与 `src.creator_slides` 100% 兼容。
"""

from __future__ import annotations

from .creator_slides import (
    build_article_pdf_data,
    render_article_pdf,
    render_article_pdf_html,
    render_article_pdf_pair,
)

__all__ = [
    "build_article_pdf_data",
    "render_article_pdf",
    "render_article_pdf_html",
    "render_article_pdf_pair",
]

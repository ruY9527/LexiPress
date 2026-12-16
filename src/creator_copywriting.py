"""v3.4.0 · 素材工厂多平台文案领域模块（从 creator_pack 职责解耦）。

对外统一暴露文案生成相关入口，保持与 `src.creator_pack` 100% 兼容。
"""

from __future__ import annotations

from .creator_pack import generate_creator_copywriting
from .creator_slides import part_title_candidates

__all__ = [
    "generate_creator_copywriting",
    "part_title_candidates",
]

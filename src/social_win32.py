"""v3.4.0 · Win32 社媒草稿箱自动化执行与坐标配置领域模块（从 social_bridge 解耦）。"""

from __future__ import annotations

from .social_bridge import (
    BASE_COORDS,
    COORD_KEYS,
    CoordStore,
    DRAFT_PLATFORMS,
    DRAFT_STEPS,
    Win32DraftRunner,
    locate_draft_script,
    probe_environment,
    save_draft,
)

__all__ = [
    "BASE_COORDS",
    "COORD_KEYS",
    "CoordStore",
    "DRAFT_PLATFORMS",
    "DRAFT_STEPS",
    "Win32DraftRunner",
    "locate_draft_script",
    "probe_environment",
    "save_draft",
]

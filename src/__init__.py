"""LexiPress 包初始化。

``__version__`` 是全仓库版本号的**单一事实来源**：
- Windows 打包脚本（``packaging/windows/build_windows.ps1``）读取本值注入
  PyInstaller（``version_info.txt``）与 Inno Setup（``/DMyAppVersion=...``）；
- 桌面桥 ``get_runtime_info().app_version`` 与后台顶栏展示同一版本号。
"""

from __future__ import annotations

__all__ = ["__version__"]
__version__ = "3.3.0"

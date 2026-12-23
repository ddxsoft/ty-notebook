"""启动引导入口：只解析数据库运行模式，不导入 app.config。

app.config 的父包初始化会立即构造嵌入模型、分块器并探测 FFmpeg，
因此所有入口都必须先经过本模块完成无副作用的引导。
"""

from __future__ import annotations

from app.infrastructure.database.settings import (
    DatabaseSettings,
    DatabaseSettingsError,
    resolve_profile,
)

__all__ = ["DatabaseSettings", "DatabaseSettingsError", "resolve_profile"]

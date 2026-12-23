"""M1 隔离测试公共夹具；收集阶段不导入应用、不读取真实配置文件。"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.baseline_v050._isolation import BACKEND_ROOT, copy_entry_tree

_MIGRATION_DIRS = ("alembic", "alembic_sqlite")


@pytest.fixture
def sandbox(tmp_path: Path) -> Path:
    """复制运行所需源码到临时目录，不携带真实配置、数据或缓存。"""
    root = tmp_path / "sandbox"
    copy_entry_tree(root, include_alembic=True)
    for name in _MIGRATION_DIRS:
        if name == "alembic":
            continue
        source = BACKEND_ROOT / name
        if source.is_dir():
            shutil.copytree(
                source,
                root / name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
                dirs_exist_ok=True,
            )
    return root

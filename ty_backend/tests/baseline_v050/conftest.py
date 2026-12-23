"""baseline_v050 共用 fixture；收集阶段不导入 app 或读取真实配置。"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.baseline_v050._isolation import BACKEND_ROOT, REPO_ROOT


@pytest.fixture(scope="session")
def backend_root() -> Path:
    return BACKEND_ROOT


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture
def sandbox_root(tmp_path: Path) -> Path:
    root = tmp_path / "sandbox"
    root.mkdir(parents=True, exist_ok=True)
    return root

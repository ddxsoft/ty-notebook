"""T4.1 tests: desktop bundle builder version alignment, forbidden-package gate, relocatable Python, manifest & SHA256SUMS."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
BUILDER_PATH = REPO_ROOT / "desktop" / "scripts" / "build_desktop.py"


def _load_builder():
    if not BUILDER_PATH.is_file():
        raise ModuleNotFoundError(f"Missing builder script: {BUILDER_PATH}")
    spec = importlib.util.spec_from_file_location("build_desktop", BUILDER_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_verify_version_alignment_rejects_mismatched_cargo_or_package_version(
    tmp_path: Path,
) -> None:
    mod = _load_builder()

    (tmp_path / "ty_backend").mkdir(parents=True)
    (tmp_path / "ty_web").mkdir(parents=True)
    (tmp_path / "desktop" / "launcher").mkdir(parents=True)

    (tmp_path / "ty_backend" / "pyproject.toml").write_text(
        '[project]\nname = "ty-new-backend"\nversion = "0.8.0"\n', encoding="utf-8"
    )
    (tmp_path / "ty_web" / "package.json").write_text(
        json.dumps({"name": "ty_web", "version": "0.8.0"}), encoding="utf-8"
    )
    (tmp_path / "desktop" / "launcher" / "Cargo.toml").write_text(
        '[package]\nname = "taiyi-notebook-launcher"\nversion = "0.8.0"\n',
        encoding="utf-8",
    )

    assert mod.verify_version_alignment(tmp_path) == "0.8.0"

    (tmp_path / "desktop" / "launcher" / "Cargo.toml").write_text(
        '[package]\nname = "taiyi-notebook-launcher"\nversion = "0.7.0"\n',
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="版本不一致"):
        mod.verify_version_alignment(tmp_path)


def test_assert_no_forbidden_packages_catches_torch_redis_celery_in_site_packages(
    tmp_path: Path,
) -> None:
    mod = _load_builder()

    site_pkg = tmp_path / "site-packages"
    (site_pkg / "fastapi").mkdir(parents=True)
    (site_pkg / "uvicorn").mkdir(parents=True)
    mod.assert_no_forbidden_packages(site_pkg)

    for bad in ("torch", "redis", "celery", "docling", "kokoro"):
        bad_dir = site_pkg / bad
        bad_dir.mkdir(parents=True)
        with pytest.raises(RuntimeError, match=bad):
            mod.assert_no_forbidden_packages(site_pkg)
        bad_dir.rmdir()


def test_assert_relocatable_python_rejects_pyvenv_cfg_or_hardcoded_host_paths(
    tmp_path: Path,
) -> None:
    mod = _load_builder()

    py_root = tmp_path / "runtime" / "python"
    py_root.mkdir(parents=True)
    (py_root / "python.exe").write_bytes(b"py")
    mod.assert_relocatable_python(py_root)

    cfg = py_root / "pyvenv.cfg"
    cfg.write_text("home = C:\\Users\\builder\\Python312\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="pyvenv.cfg"):
        mod.assert_relocatable_python(py_root)
    cfg.unlink()


def test_write_bundle_manifest_and_sha256sums_produce_valid_outputs(
    tmp_path: Path,
) -> None:
    mod = _load_builder()

    stage = tmp_path / "stage"
    stage.mkdir()
    manifest_path = mod.write_bundle_manifest(stage, version="0.8.0", platform_name="windows")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert data["version"] == "0.8.0"
    assert data["python_rel"] == "runtime/python/python.exe"
    assert data["node_rel"] == "runtime/node/node.exe"
    assert data["web_server_rel"] == "runtime/web/server.js"

    artifact = tmp_path / "TaiyiNotebook-0.8.0-windows-x64-portable.zip"
    artifact.write_bytes(b"portable-zip-bytes")
    sums_path = mod.write_sha256sums(tmp_path, [artifact])
    text = sums_path.read_text(encoding="utf-8")
    assert artifact.name in text
    assert len(text.strip().split()[0]) == 64

"""Cross-platform desktop bundle builder for Taiyi Notebook.

Produces:
- stage/ (TaiyiNotebook executable, bundle-manifest.json, runtime/{python,backend,node,web})
- Portable ZIP (Windows, containing portable.flag)
- Optional platform installer (.exe via Inno Setup / .dmg via package_macos.sh / .tar.gz via package_linux.sh)
- SHA256SUMS.txt
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

FORBIDDEN_SITE_PACKAGES = {
    "torch",
    "torchvision",
    "torchaudio",
    "docling",
    "docling_core",
    "docling_parse",
    "kokoro",
    "misaki",
    "faster_whisper",
    "ctranslate2",
    "unstructured",
    "langchain_unstructured",
    "llama_cloud_services",
    "rerankers",
    "soundfile",
    "ffmpeg",
    "static_ffmpeg",
    "asyncpg",
    "pgvector",
    "psycopg",
    "psycopg_pool",
    "celery",
    "redis",
    "cv2",
    "scipy",
    "spacy",
    "transformers",
}


def verify_version_alignment(repo_root: Path = REPO_ROOT) -> str:
    py_ver = tomllib.loads(
        (repo_root / "ty_backend" / "pyproject.toml").read_text(encoding="utf-8")
    )["project"]["version"]
    web_ver = json.loads(
        (repo_root / "ty_web" / "package.json").read_text(encoding="utf-8")
    )["version"]
    cargo_ver = tomllib.loads(
        (repo_root / "desktop" / "launcher" / "Cargo.toml").read_text(encoding="utf-8")
    )["package"]["version"]

    versions = {
        "ty_backend/pyproject.toml": py_ver,
        "ty_web/package.json": web_ver,
        "desktop/launcher/Cargo.toml": cargo_ver,
    }
    unique = set(versions.values())
    if len(unique) != 1:
        raise RuntimeError(f"全仓版本不一致，请先对齐版本号：{versions}")
    return py_ver


def assert_no_forbidden_packages(site_packages: Path) -> None:
    if not site_packages.is_dir():
        raise RuntimeError(f"site-packages 目录不存在：{site_packages}")
    found: list[str] = []
    for entry in site_packages.iterdir():
        stem = entry.name.lower().split(".", 1)[0].split("-", 1)[0]
        if stem in FORBIDDEN_SITE_PACKAGES:
            found.append(entry.name)
    if found:
        raise RuntimeError(
            f"检测到禁止进入轻量桌面核心包的重型或 Server 依赖：{sorted(found)}"
        )


def assert_relocatable_python(python_root: Path) -> None:
    if not python_root.is_dir():
        raise RuntimeError(f"Python 运行时目录不存在：{python_root}")
    for cfg in python_root.rglob("pyvenv.cfg"):
        raise RuntimeError(
            f"检测到不可重定位的 pyvenv.cfg（{cfg}），桌面包必须直接安装到独立 Python 的 site-packages"
        )


def write_bundle_manifest(
    stage_dir: Path, *, version: str, platform_name: str
) -> Path:
    if platform_name == "windows":
        python_rel = "runtime/python/python.exe"
        node_rel = "runtime/node/node.exe"
    else:
        python_rel = "runtime/python/bin/python3"
        node_rel = "runtime/node/node"

    manifest = {
        "version": version,
        "python_rel": python_rel,
        "backend_rel": "runtime/backend",
        "node_rel": node_rel,
        "web_server_rel": "runtime/web/server.js",
    }
    manifest_path = stage_dir / "bundle-manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest_path


def write_sha256sums(output_dir: Path, artifacts: list[Path]) -> Path:
    lines: list[str] = []
    for path in artifacts:
        if not path.is_file():
            continue
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        lines.append(f"{h.hexdigest()}  {path.name}")
    sums_path = output_dir / "SHA256SUMS.txt"
    sums_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return sums_path


def _dir_size_mb(path: Path) -> float:
    if not path.exists():
        return 0.0
    if path.is_file():
        return path.stat().st_size / (1024 * 1024)
    total = 0
    for p in path.rglob("*"):
        if p.is_file() and not p.is_symlink():
            total += p.stat().st_size
    return total / (1024 * 1024)


def _run(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    print(f"[build_desktop] $ {' '.join(cmd)}")
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=env, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"命令执行失败（exit {proc.returncode}）：{' '.join(cmd)}")


def _find_base_python_home(platform_name: str) -> Path:
    override = os.getenv("TY_DESKTOP_PYTHON_HOME", "").strip()
    if override and Path(override).is_dir():
        return Path(override).resolve()
    # Ask uv or current interpreter for base_prefix
    if platform_name == "windows":
        candidates = [
            Path(sys.base_prefix),
            Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "Python" / "Python312",
        ]
        for c in candidates:
            if (c / "python.exe").is_file() and (c / "Lib").is_dir():
                return c.resolve()
    return Path(sys.base_prefix).resolve()


def _copy_tree_filtered(src: Path, dst: Path, *, ignore_names: set[str]) -> None:
    def _ignore(_dir: str, names: list[str]) -> set[str]:
        return {n for n in names if n in ignore_names or n.endswith(".pyc") or n.endswith(".pyo")}

    shutil.copytree(src, dst, ignore=_ignore, dirs_exist_ok=True)


def stage_python_runtime(
    repo_root: Path,
    stage_dir: Path,
    *,
    platform_name: str,
    offline: bool = False,
) -> Path:
    py_dst = stage_dir / "runtime" / "python"
    if py_dst.exists():
        shutil.rmtree(py_dst)
    py_dst.mkdir(parents=True, exist_ok=True)

    py_home = _find_base_python_home(platform_name)
    print(f"[build_desktop] Copying base Python from {py_home}")

    if platform_name == "windows":
        # Copy root binaries/DLLs and essential subdirs (skipping Doc/Tools/tcl/Scripts/site-packages)
        for item in py_home.iterdir():
            if item.is_file() and item.suffix.lower() in {".exe", ".dll", ".pyd", ".cat", ".txt"}:
                shutil.copy2(item, py_dst / item.name)
        for sub in ("DLLs",):
            if (py_home / sub).is_dir():
                _copy_tree_filtered(
                    py_home / sub,
                    py_dst / sub,
                    ignore_names={"__pycache__", "tcl86t.dll", "tk86t.dll", "_tkinter.pyd"},
                )
        # Copy stdlib Lib excluding site-packages, test, tkinter, idlelib, ensurepip, turtledemo
        lib_src = py_home / "Lib"
        lib_dst = py_dst / "Lib"
        lib_dst.mkdir(parents=True, exist_ok=True)
        skip_lib = {
            "site-packages",
            "test",
            "tests",
            "tkinter",
            "turtledemo",
            "idlelib",
            "ensurepip",
            "__pycache__",
            "lib2to3",
        }
        for item in lib_src.iterdir():
            if item.name in skip_lib:
                continue
            if item.is_dir():
                _copy_tree_filtered(item, lib_dst / item.name, ignore_names={"__pycache__", "test", "tests"})
            elif item.is_file() and not item.name.endswith((".pyc", ".pyo")):
                shutil.copy2(item, lib_dst / item.name)
        site_packages = lib_dst / "site-packages"
        site_packages.mkdir(parents=True, exist_ok=True)
        staged_python = py_dst / "python.exe"
    else:
        _copy_tree_filtered(
            py_home,
            py_dst,
            ignore_names={"__pycache__", "site-packages", "test", "tkinter", "idlelib", "ensurepip", "turtledemo"},
        )
        site_packages = py_dst / "lib" / "python3.12" / "site-packages"
        site_packages.mkdir(parents=True, exist_ok=True)
        staged_python = py_dst / "bin" / "python3"

    # Export locked core-only requirements via uv and install directly into relocatable site-packages
    with tempfile.TemporaryDirectory(prefix="ty-reqs-") as tmp:
        req_file = Path(tmp) / "core-requirements.txt"
        _run(
            [
                "uv",
                "export",
                "--directory",
                str(repo_root / "ty_backend"),
                "--frozen",
                "--no-dev",
                "--no-editable",
                "--no-hashes",
                "--no-emit-project",
                "-o",
                str(req_file),
            ]
        )
        install_cmd = [
            "uv",
            "pip",
            "install",
            "--python",
            str(staged_python),
            "--target",
            str(site_packages),
            "--no-deps",
            "-r",
            str(req_file),
        ]
        if offline:
            install_cmd.append("--offline")
        _run(install_cmd)

    # Strip caches and bundled tests inside site-packages to keep bundle lean
    for cache_dir in list(site_packages.rglob("__pycache__")):
        if cache_dir.is_dir():
            shutil.rmtree(cache_dir, ignore_errors=True)
    for pyc in list(site_packages.rglob("*.pyc")):
        pyc.unlink(missing_ok=True)

    assert_no_forbidden_packages(site_packages)
    assert_relocatable_python(py_dst)
    return py_dst


def stage_backend(repo_root: Path, stage_dir: Path) -> Path:
    src = repo_root / "ty_backend"
    dst = stage_dir / "runtime" / "backend"
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)

    _copy_tree_filtered(src / "app", dst / "app", ignore_names={"__pycache__"})
    _copy_tree_filtered(src / "alembic_sqlite", dst / "alembic_sqlite", ignore_names={"__pycache__"})
    (dst / "scripts").mkdir(parents=True, exist_ok=True)
    for name in ("__init__.py", "m5.py", "m5_transfer.py"):
        f = src / "scripts" / name
        if f.is_file():
            shutil.copy2(f, dst / "scripts" / name)
    shutil.copy2(src / "pyproject.toml", dst / "pyproject.toml")
    return dst


def stage_web_and_node(
    repo_root: Path,
    stage_dir: Path,
    *,
    platform_name: str,
    skip_web_build: bool = False,
) -> tuple[Path, Path]:
    web_src = repo_root / "ty_web"
    if not skip_web_build:
        env = os.environ.copy()
        env["TY_WEB_STANDALONE"] = "1"
        npm_bin = "npm.cmd" if platform_name == "windows" else "npm"
        _run([npm_bin, "run", "build"], cwd=web_src, env=env)

    standalone_dir = web_src / ".next" / "standalone"
    if not (standalone_dir / "server.js").is_file():
        raise RuntimeError(f"未找到 Next.js standalone 产物：{standalone_dir / 'server.js'}")

    # Verify zero Google Fonts URLs in built .next/static
    static_dir = web_src / ".next" / "static"
    for asset in static_dir.rglob("*.css"):
        content = asset.read_text(encoding="utf-8", errors="ignore")
        if "fonts.googleapis.com" in content or "fonts.gstatic.com" in content:
            raise RuntimeError(f"离线构建校验失败：{asset} 包含外网 Google Fonts 引用")

    web_dst = stage_dir / "runtime" / "web"
    if web_dst.exists():
        shutil.rmtree(web_dst)
    shutil.copytree(standalone_dir, web_dst, dirs_exist_ok=True)
    shutil.copytree(static_dir, web_dst / ".next" / "static", dirs_exist_ok=True)
    if (web_src / "public").is_dir():
        shutil.copytree(web_src / "public", web_dst / "public", dirs_exist_ok=True)

    node_bin_name = "node.exe" if platform_name == "windows" else "node"
    node_src = shutil.which(node_bin_name) or shutil.which("node")
    if not node_src:
        raise RuntimeError("未找到本机 Node.js 可执行文件，无法拷贝内嵌 Node 运行时。")
    node_dst = stage_dir / "runtime" / "node"
    node_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(node_src, node_dst / node_bin_name)
    return web_dst, node_dst


def stage_rust_launcher(
    repo_root: Path,
    stage_dir: Path,
    *,
    platform_name: str,
    skip_rust_build: bool = False,
) -> Path:
    launcher_dir = repo_root / "desktop" / "launcher"
    bin_name = "TaiyiNotebook.exe" if platform_name == "windows" else "TaiyiNotebook"
    release_bin = launcher_dir / "target" / "release" / bin_name
    if not skip_rust_build:
        _run(["cargo", "build", "--release", "--manifest-path", str(launcher_dir / "Cargo.toml")])
    if not release_bin.is_file():
        raise RuntimeError(f"未找到 Rust 启动器发布产物：{release_bin}")
    dst_name = "TaiyiNotebook.exe" if platform_name == "windows" else "taiyi-notebook"
    dst = stage_dir / dst_name
    shutil.copy2(release_bin, dst)
    return dst


def package_portable_zip(stage_dir: Path, zip_path: Path) -> Path:
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        # Include portable.flag at archive root
        zf.writestr("portable.flag", "portable=1\n")
        for file_path in sorted(stage_dir.rglob("*")):
            if file_path.is_file():
                rel = file_path.relative_to(stage_dir).as_posix()
                zf.write(file_path, arcname=rel)
    return zip_path


def build_installer_if_available(
    repo_root: Path,
    stage_dir: Path,
    output_dir: Path,
    *,
    version: str,
    platform_name: str,
) -> Path | None:
    if platform_name == "windows":
        iscc = shutil.which("iscc") or shutil.which("ISCC.exe")
        if not iscc:
            for candidate in (
                Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
                Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
                Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
            ):
                if candidate.is_file():
                    iscc = str(candidate)
                    break
        if not iscc:
            print("[build_desktop] WARN: Inno Setup (iscc) not found; skipping .exe installer.")
            return None
        iss_path = repo_root / "desktop" / "installer" / "windows" / "taiyi-notebook.iss"
        _run(
            [
                iscc,
                f"/DMyAppVersion={version}",
                f"/DMyStageDir={stage_dir.resolve()}",
                f"/DMyOutputDir={output_dir.resolve()}",
                str(iss_path),
            ]
        )
        setup_exe = output_dir / f"TaiyiNotebook-{version}-windows-x64-setup.exe"
        return setup_exe if setup_exe.is_file() else None

    if platform_name == "macos":
        script = repo_root / "desktop" / "scripts" / "package_macos.sh"
        _run(["bash", str(script), str(stage_dir), str(output_dir), version])
        dmg = output_dir / f"TaiyiNotebook-{version}-macos-{platform.machine()}.dmg"
        return dmg if dmg.is_file() else None

    if platform_name == "linux":
        script = repo_root / "desktop" / "scripts" / "package_linux.sh"
        _run(["bash", str(script), str(stage_dir), str(output_dir), version])
        tar = output_dir / f"TaiyiNotebook-{version}-linux-x64.tar.gz"
        return tar if tar.is_file() else None

    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Taiyi Notebook desktop bundle")
    parser.add_argument(
        "--platform",
        choices=("windows", "macos", "linux"),
        default="windows" if sys.platform == "win32" else ("macos" if sys.platform == "darwin" else "linux"),
    )
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "desktop" / "dist")
    parser.add_argument("--skip-installer", action="store_true")
    parser.add_argument("--skip-rust-build", action="store_true")
    parser.add_argument("--skip-web-build", action="store_true")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args(argv)

    version = verify_version_alignment(REPO_ROOT)
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    stage_dir = output_dir / "stage"
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    stage_rust_launcher(
        REPO_ROOT, stage_dir, platform_name=args.platform, skip_rust_build=args.skip_rust_build
    )
    stage_python_runtime(
        REPO_ROOT, stage_dir, platform_name=args.platform, offline=args.offline
    )
    stage_backend(REPO_ROOT, stage_dir)
    stage_web_and_node(
        REPO_ROOT, stage_dir, platform_name=args.platform, skip_web_build=args.skip_web_build
    )
    write_bundle_manifest(stage_dir, version=version, platform_name=args.platform)

    print("\n=== Uncompressed Stage Size Breakdown ===")
    for label, target in (
        ("Launcher", stage_dir / ("TaiyiNotebook.exe" if args.platform == "windows" else "taiyi-notebook")),
        ("Python + Core deps", stage_dir / "runtime" / "python"),
        ("Backend source", stage_dir / "runtime" / "backend"),
        ("Node runtime", stage_dir / "runtime" / "node"),
        ("Web standalone", stage_dir / "runtime" / "web"),
        ("TOTAL stage", stage_dir),
    ):
        print(f"  {label:20s}: {_dir_size_mb(target):7.2f} MB")

    artifacts: list[Path] = []
    if args.platform == "windows":
        portable_zip = output_dir / f"TaiyiNotebook-{version}-windows-x64-portable.zip"
        package_portable_zip(stage_dir, portable_zip)
        artifacts.append(portable_zip)
        print(f"  Portable ZIP        : {_dir_size_mb(portable_zip):7.2f} MB ({portable_zip.name})")

    if not args.skip_installer:
        inst = build_installer_if_available(
            REPO_ROOT, stage_dir, output_dir, version=version, platform_name=args.platform
        )
        if inst is not None:
            artifacts.append(inst)
            print(f"  Installer           : {_dir_size_mb(inst):7.2f} MB ({inst.name})")

    sums_path = write_sha256sums(output_dir, artifacts)
    print(f"  Checksums           : {sums_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""T3 一次性隔离 PG 作业启动器（在独立 pg-venv 中运行）。

只创建本次唯一目录内的 pgvector 实例、专用角色与数据库，完成后只停止并删除
本次创建的实例目录；不连接或清理任何外部数据库。
"""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from _isolation import BACKEND_ROOT, build_isolated_env
from pixeltable_pgserver import get_server


def _preinitialize_pgdata(pgdata: Path) -> None:
    """Run the bundled initdb ourselves before handing pgdata to pgserver.

    On Windows CI, pgserver's own initdb run intermittently fails with
    "could not create directory <pgdata>: File exists" because the library has
    already materialized the directory. Creating the cluster first makes
    pgserver take its ``PG_VERSION`` fast path and skip initdb entirely.
    """
    from pixeltable_pgserver.postgres_server import (
        POSTGRES_VERSIONS,
        TARGET_POSTGRES_VERSION,
    )

    bin_path = POSTGRES_VERSIONS[TARGET_POSTGRES_VERSION]
    pgdata.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            str(Path(bin_path) / "initdb"),
            "--auth=trust",
            "--auth-local=trust",
            "--encoding=utf8",
            "-U",
            "postgres",
            "-D",
            str(pgdata),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"pre-initdb failed ({result.returncode}): "
            f"{(result.stderr or result.stdout).strip()[-800:]}"
        )


def _psql(
    bin_path: Path,
    *,
    port: int,
    user: str,
    database: str,
    sql: str,
) -> str:
    psql = bin_path / ("psql.exe" if os.name == "nt" else "psql")
    env = {
        key: os.environ[key]
        for key in ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT")
        if key in os.environ
    }
    env["PATH"] = os.pathsep.join(
        [
            str(bin_path),
            str(Path(os.environ.get("SYSTEMROOT", "C:\\Windows")) / "System32"),
        ]
    )
    env["PGPASSWORD"] = ""
    command = [
        str(psql),
        "-X",
        "-v",
        "ON_ERROR_STOP=1",
        "-h",
        "127.0.0.1",
        "-p",
        str(port),
        "-U",
        user,
        "-d",
        database,
        "-At",
    ]
    statements = sql if isinstance(sql, list) else [sql]
    outputs: list[str] = []
    for statement in statements:
        result = subprocess.run(
            [*command, "-c", statement],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"psql failed ({result.returncode}) on database {database}: "
                f"{result.stderr.strip()[:500]}"
            )
        outputs.append(result.stdout.strip())
    return "\n".join(outputs)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend-python", required=True)
    parser.add_argument("--work-root", required=True)
    parser.add_argument("--result-copy")
    parser.add_argument(
        "--without-vector",
        action="store_true",
        help="跳过 CREATE EXTENSION vector，用于验证扩展缺失时的拒绝路径",
    )
    parser.add_argument("pytest_args", nargs=argparse.REMAINDER)
    opts = parser.parse_args()

    pytest_args = list(opts.pytest_args)
    if pytest_args and pytest_args[0] == "--":
        pytest_args = pytest_args[1:]
    if not pytest_args:
        pytest_args = ["tests/baseline_v050/test_postgres.py", "-q"]

    work_root = Path(opts.work_root).resolve()
    work_root.mkdir(parents=True, exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix="v050_pg_", dir=str(work_root))).resolve()
    assert workdir.parent == work_root and workdir.name.startswith("v050_pg_")
    pgdata = workdir / "pgdata"
    server = None
    exit_code = 1
    child_env: dict[str, str] | None = None
    try:
        _preinitialize_pgdata(pgdata)
        server = get_server(pgdata, cleanup_mode="delete")
        info = server.get_postmaster_info()
        port = int(info.port or 0)
        if not port:
            raise RuntimeError("embedded pgserver did not expose a port")
        bin_path = Path(server.bin_path)

        suffix = secrets.token_hex(4)
        role = f"v050_role_{suffix}"
        password = secrets.token_hex(12)
        databases = {
            "migration": f"v050_mig_{suffix}",
            "orm": f"v050_orm_{suffix}",
            "startup": f"v050_start_{suffix}",
        }
        instance_id = f"v050-instance-{secrets.token_hex(8)}"

        _psql(
            bin_path,
            port=port,
            user="postgres",
            database="postgres",
            sql=[
                f"CREATE ROLE {role} LOGIN PASSWORD '{password}'",
                f"CREATE DATABASE {databases['migration']} OWNER {role}",
                f"CREATE DATABASE {databases['orm']} OWNER {role}",
                f"CREATE DATABASE {databases['startup']} OWNER {role}",
            ],
        )
        for database in databases.values():
            _psql(
                bin_path,
                port=port,
                user="postgres",
                database=database,
                sql=[
                    *([] if opts.without_vector else ["CREATE EXTENSION vector"]),
                    f"ALTER DATABASE {database} SET v050.instance_id = '{instance_id}'",
                    f"ALTER DATABASE {database} SET v050.role_marker = '{role}'",
                ],
            )

        # Only the disposable role requires password authentication.
        hba = pgdata / "pg_hba.conf"
        hba.write_bytes(
            f"host all {role} 127.0.0.1/32 scram-sha-256\n".encode() + hba.read_bytes()
        )
        _psql(
            bin_path=bin_path,
            port=port,
            user="postgres",
            database="postgres",
            sql=["SELECT pg_reload_conf()"],
        )

        def url_for(database: str) -> str:
            return f"postgresql+asyncpg://{role}:{password}@127.0.0.1:{port}/{database}"

        envroot = workdir / "child_env"
        child_env = build_isolated_env(
            envroot,
            extra={
                "V050_TEST_PG_URL": url_for(databases["migration"]),
                "V050_TEST_PG_ORM_URL": url_for(databases["orm"]),
                "V050_TEST_PG_STARTUP_URL": url_for(databases["startup"]),
                "V050_TEST_PG_INSTANCE_ID": instance_id,
                "V050_TEST_PG_EXPECTED_ROLE": role,
                "V050_TEST_PG_EXPECTED_DATABASE": databases["migration"],
                "V050_TEST_PG_SERVER_VERSION": str(info.port),
                "V050_TEST_PG_HAS_VECTOR": ("0" if opts.without_vector else "1"),
                **(
                    {"M1_TEST_PROFILE": os.environ["M1_TEST_PROFILE"]}
                    if os.environ.get("M1_TEST_PROFILE")
                    else {}
                ),
                "PYTHONUTF8": "1",
                **(
                    {"V050_PG_RESULT_COPY": str(Path(opts.result_copy).resolve())}
                    if opts.result_copy
                    else {}
                ),
            },
        )
        command = [
            opts.backend_python,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            *pytest_args,
        ]
        print(
            "[pg_job] one-shot pgvector instance started "
            f"(role={role}, databases={len(databases)}); running isolated tests",
            flush=True,
        )
        child = subprocess.run(
            command,
            cwd=str(BACKEND_ROOT),
            env=child_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if child.stdout:
            print(child.stdout, end="", flush=True)
        if child.stderr:
            print(child.stderr, end="", file=sys.stderr, flush=True)
        exit_code = child.returncode
        return exit_code
    finally:
        try:
            if server is not None:
                server.cleanup()
        except Exception as exc:  # pragma: no cover - 清理诊断
            print(
                f"[pg_job] cleanup warning: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
        try:
            if workdir.exists():
                # 只删除本次 tempfile.mkdtemp 创建的目录。
                assert workdir.parent == work_root and workdir.name.startswith(
                    "v050_pg_"
                )
                shutil.rmtree(workdir, ignore_errors=True)
        except Exception as exc:  # pragma: no cover - 清理诊断
            print(
                f"[pg_job] workdir cleanup warning: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
        _ = child_env


if __name__ == "__main__":
    sys.exit(main())

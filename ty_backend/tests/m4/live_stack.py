"""Real Redis, API and Worker processes for M4 acceptance tests."""

from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing, contextmanager, suppress
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
import redis
from celery import Celery

from tests.m1.test_local import _env


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _wsl_redis_command() -> list[str] | None:
    # WSL is opt-in: the default path is a native binary or the local Docker image.
    if os.environ.get("M4_USE_WSL", "").strip().lower() not in {"1", "true", "yes"}:
        return None
    wsl = shutil.which("wsl.exe") or shutil.which("wsl")
    if not wsl:
        return None
    candidates = [
        os.environ.get("M4_WSL_DISTRO"),
        "Ubuntu-26.04",
        "Ubuntu",
        "Ubuntu-24.04",
    ]
    for distro in dict.fromkeys(item for item in candidates if item):
        try:
            probe = subprocess.run(
                [wsl, "-d", distro, "--", "redis-server", "--version"],
                capture_output=True,
                timeout=10,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            continue
        if probe.returncode == 0:
            return [wsl, "-d", distro, "--", "redis-server"]
    return None


_REDIS_FLAGS = [
    "--bind",
    "0.0.0.0",
    "--protected-mode",
    "no",
    "--save",
    "",
    "--appendonly",
    "no",
]


class _DockerRedis:
    """Popen-shaped handle for a detached Redis container on a host port."""

    pid = -1

    def __init__(self, docker: str, name: str) -> None:
        self._docker = docker
        self._name = name

    def poll(self) -> int | None:
        try:
            probe = subprocess.run(
                [
                    self._docker,
                    "inspect",
                    "-f",
                    "{{.State.Running}}",
                    self._name,
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except subprocess.SubprocessError:
            return 0
        return None if probe.stdout.strip() == "true" else 0

    def terminate(self) -> None:
        subprocess.run(
            [self._docker, "rm", "-f", self._name],
            capture_output=True,
            timeout=45,
            check=False,
        )

    kill = terminate

    def wait(self, timeout: float | None = None) -> int:
        self.terminate()
        return 0


def _start_redis(port: int, log_path: Path) -> subprocess.Popen | _DockerRedis:
    """Start a throwaway Redis, preferring a native binary, WSL, then Docker."""
    native = shutil.which("redis-server")
    if native:
        handle = log_path.open("wb")
        return subprocess.Popen(
            [native, "--port", str(port), *_REDIS_FLAGS],
            stdout=handle,
            stderr=subprocess.STDOUT,
        )
    wsl = _wsl_redis_command()
    if wsl:
        handle = log_path.open("wb")
        return subprocess.Popen(
            [*wsl, "--port", str(port), *_REDIS_FLAGS],
            stdout=handle,
            stderr=subprocess.STDOUT,
        )
    docker = shutil.which("docker")
    image = os.environ.get("M4_REDIS_IMAGE") or "redis:7"
    if docker and os.environ.get("M4_REDIS_DOCKER", "").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }:
        name = f"m4-redis-{port}"
        subprocess.run(
            [docker, "rm", "-f", name],
            capture_output=True,
            timeout=45,
            check=False,
        )
        started = subprocess.run(
            [
                docker,
                "run",
                "-d",
                "--rm",
                "--name",
                name,
                "-p",
                f"{port}:6379",
                image,
                "redis-server",
                *_REDIS_FLAGS,
            ],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        if started.returncode != 0:
            pytest.fail(
                "Docker Redis failed to start: "
                f"{(started.stderr or started.stdout).strip()[:500]}; "
                f"pre-pull the image with `docker pull {image}`"
            )
        log_path.write_text(
            f"docker container {name} ({image}) on port {port}\n",
            encoding="utf-8",
        )
        return _DockerRedis(docker, name)
    pytest.fail(
        "Real Redis is required for M4 worker tests; no redis-server, WSL Redis "
        "or local Docker image is available"
    )


def _wait_redis(port: int, process: subprocess.Popen, log_path: Path) -> None:
    client = redis.Redis(
        host="127.0.0.1",
        port=port,
        socket_connect_timeout=0.5,
        socket_timeout=0.5,
    )
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            pytest.fail(f"Redis exited early ({process.returncode}): {_tail(log_path)}")
        try:
            if client.ping():
                return
        except redis.RedisError:
            pass
        time.sleep(0.25)
    pytest.fail(f"Redis did not become reachable on port {port}: {_tail(log_path)}")


def _tail(path: Path, limit: int = 2500) -> str:
    if not path.is_file():
        return "<no log>"
    text = path.read_text(encoding="utf-8", errors="replace")
    return text[-limit:]


@contextmanager
def _broker_env(broker_url: str, result_backend: str | None = None):
    """Point Celery's env-derived config at one stack for the duration of a probe.

    ``app.bootstrap`` loads the repository ``.env`` into ``os.environ``; Celery's
    ``conf.broker_url`` prefers ``CELERY_BROKER_URL`` from the environment, so a
    probe app built with ``broker=`` still talks to the developer's Redis.
    """
    values = {"CELERY_BROKER_URL": broker_url}
    if result_backend is not None:
        values["CELERY_RESULT_BACKEND"] = result_backend
    saved = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, previous in saved.items():
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous


def _wait_worker(
    process: subprocess.Popen,
    broker_url: str,
    log_path: Path,
    *,
    timeout: float,
) -> None:
    probe_app = Celery("m4-worker-probe")
    started = time.monotonic()
    deadline = started + timeout
    last_error: BaseException | None = None
    last_replies: object = None
    with _broker_env(broker_url):
        while time.monotonic() < deadline:
            if process.poll() is not None:
                pytest.fail(
                    f"Celery worker exited early ({process.returncode}): "
                    f"{_tail(log_path)}"
                )
            try:
                replies = probe_app.control.ping(timeout=3.0)
                last_replies = replies
                if replies:
                    return
            except Exception as exc:
                last_error = exc
            time.sleep(1.0)
    pytest.fail(
        f"Celery worker did not answer ping within {time.monotonic() - started:.0f}s: "
        f"broker={broker_url} replies={last_replies!r} error={last_error!r} "
        f"{_tail(log_path)}"
    )


def _wait_http(process: subprocess.Popen, url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if process.poll() is not None:
            pytest.fail(f"API exited early ({process.returncode}): {_tail(log_path)}")
        try:
            response = httpx.get(url, timeout=0.8)
            if response.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    pytest.fail(f"API did not become ready at {url}: {_tail(log_path)}")


def _stop(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=12)
    except subprocess.TimeoutExpired:
        if sys.platform.startswith("win"):
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                check=False,
                timeout=15,
            )
        else:
            process.kill()
        process.wait(timeout=12)


def _worker_command(env: dict[str, str], target: dict[str, Any]) -> list[str]:
    profile = str(env.get("APP_PROFILE", "local"))
    args = [
        "-A",
        "app.celery_app",
        "worker",
        "--loglevel=INFO",
        "--queues",
        target["queue"],
        "--hostname",
        target["worker_node"],
        "--without-gossip",
        "--without-mingle",
        "--without-heartbeat",
    ]
    if sys.platform.startswith("win"):
        args.extend(["--pool=solo", "--concurrency=1"])
    if profile == "server" and sys.platform.startswith("win"):
        return [
            sys.executable,
            "-c",
            "import asyncio, sys\n"
            "asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())\n"
            "from celery.bin.celery import main\n"
            f"sys.argv = ['celery', *{args!r}]\n"
            "main()\n",
        ]
    return [sys.executable, "-m", "celery", *args]


def _spawn_worker(
    sandbox: Path,
    env: dict[str, str],
    target: dict[str, Any],
    log_path: Path,
    *,
    append: bool = False,
) -> tuple[subprocess.Popen, Any]:
    handle = log_path.open("ab" if append else "wb")
    process = subprocess.Popen(
        _worker_command(env, target),
        cwd=sandbox,
        env=env,
        stdout=handle,
        stderr=subprocess.STDOUT,
    )
    return process, handle


class _ProviderHandler(BaseHTTPRequestHandler):
    requests: list[dict[str, Any]] = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        self.requests.append({"path": self.path, "json": payload})
        if not self.path.endswith("/chat/completions"):
            self.send_response(404)
            self.end_headers()
            return
        body = json.dumps(
            {
                "id": "deterministic-completion",
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "实时译文",
                        },
                        "finish_reason": "stop",
                    }
                ],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format, *_args):
        return


class LiveStack:
    def __init__(self, **values: Any) -> None:
        self.__dict__.update(values)

    @property
    def api_pid(self) -> int:
        return int(self.api_process.pid)

    @property
    def worker_pid(self) -> int:
        return int(self.worker_process.pid)

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def submit_translation(self) -> httpx.Response:
        return httpx.post(
            f"{self.api_url}/api/v1/reader/items/{self.item_id}/translate-jobs",
            headers=self.headers(),
            json={"target_lang": "zh-CN", "style": "standard"},
            timeout=15,
        )

    def list_jobs(self) -> list[dict[str, Any]]:
        response = httpx.get(
            f"{self.api_url}/api/v1/reader/items/{self.item_id}/translate-jobs",
            headers=self.headers(),
            timeout=10,
        )
        assert response.status_code == 200, response.text
        return response.json()

    def wait_job(
        self, job_id: int, *, status: str = "completed", timeout: float = 45
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        latest: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            if self.worker_process.poll() is not None:
                pytest.fail(
                    f"Worker exited early ({self.worker_process.returncode}): "
                    f"{_tail(self.worker_log)}"
                )
            latest = next(
                (job for job in self.list_jobs() if job["id"] == job_id), None
            )
            if latest is not None and latest["status"] == status:
                return latest
            time.sleep(0.3)
        pytest.fail(
            f"Job {job_id} did not reach {status}: {latest}; "
            f"worker log {_tail(self.worker_log)}"
        )

    def _result_meta(self, task_id: str) -> dict[str, Any] | None:
        client = redis.Redis.from_url(self.result_backend, decode_responses=True)
        raw = client.get(f"celery-task-meta-{task_id}")
        if not raw:
            return None
        with suppress(TypeError, ValueError):
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        return None

    def task_state(self, task_id: str) -> str:
        meta = self._result_meta(task_id)
        return str(meta.get("status")) if meta else "PENDING"

    def task_result(self, task_id: str, *, timeout: float = 20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            meta = self._result_meta(task_id)
            if meta and meta.get("status") in {"SUCCESS", "FAILURE"}:
                payload = meta.get("result")
                if isinstance(payload, str):
                    with suppress(ValueError, TypeError):
                        payload = json.loads(base64.b64decode(payload))
                return payload
            time.sleep(0.2)
        pytest.fail(f"task {task_id} produced no terminal result")

    def translated_texts(self, job_id: int) -> list[str]:
        with closing(sqlite3.connect(self.db_path)) as connection:
            rows = connection.execute(
                "SELECT bt.translated_text FROM block_translations bt "
                "JOIN translation_jobs tj ON tj.reader_item_id = bt.reader_item_id "
                "WHERE tj.id = ?",
                (job_id,),
            ).fetchall()
        return [row[0] for row in rows]

    def insert_queued_job(self) -> int:
        now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")
        with closing(sqlite3.connect(self.db_path, timeout=10)) as connection:
            cursor = connection.execute(
                "INSERT INTO translation_jobs("
                "search_space_id, reader_item_id, target_lang, style, status, "
                "total_blocks, completed_blocks, skipped_blocks, failed_blocks, "
                "celery_task_id, created_at, updated_at"
                ") VALUES (?, ?, 'zh-CN', 'standard', 'queued', 1, 0, 0, 0, ?, ?, ?)",
                (
                    self.search_space_id,
                    self.item_id,
                    str(uuid4()),
                    now,
                    now,
                ),
            )
            connection.commit()
            assert cursor.lastrowid is not None
            return int(cursor.lastrowid)

    def job_row(self, job_id: int) -> dict[str, Any]:
        with closing(sqlite3.connect(self.db_path)) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT * FROM translation_jobs WHERE id = ?", (job_id,)
            ).fetchone()
        assert row is not None
        return dict(row)

    def translation_count(self) -> int:
        with closing(sqlite3.connect(self.db_path)) as connection:
            return int(
                connection.execute(
                    "SELECT count(*) FROM block_translations"
                ).fetchone()[0]
            )

    def send_raw(
        self,
        task_name: str,
        *,
        task_id: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        with _broker_env(self.broker_url, self.result_backend):
            Celery("m4-probe-send").send_task(
                task_name,
                args=(self.foreign_job_id,),
                task_id=task_id,
                queue=self.namespace["queue"],
                headers=headers or {},
            )


_SEED_SCRIPT = r"""
import json
import hashlib
import os
from app import db
from app.users import get_jwt_strategy

CONTENT = os.environ.get("M4_SEED_CONTENT", "Hello live worker")
TITLE = os.environ.get("M4_SEED_TITLE", "Live Worker Book")

async def seed_reader():
    async with db.async_session_maker() as session:
        user = db.User(
            email="owner@example.invalid",
            hashed_password="x",
            is_active=True,
            is_verified=True,
        )
        session.add(user)
        await session.flush()
        space = db.SearchSpace(name="M4 Live", user_id=user.id)
        session.add(space)
        await session.flush()
        session.add(db.SearchSpaceMembership(
            user_id=user.id, search_space_id=space.id, is_owner=True
        ))
        item = db.ReaderItem(
            search_space_id=space.id,
            source_type="upload",
            source_id="m4-live-reader",
            title=TITLE,
            kind="book",
            format="txt",
            source_lang="en",
            parse_status="ready",
            total_chapters=1,
            total_blocks=1,
        )
        session.add(item)
        await session.flush()
        chapter = db.ReaderChapter(
            reader_item_id=item.id,
            chapter_key="live-chapter",
            order_index=0,
            level=1,
            title="Chapter",
            locator={},
            block_count=1,
            char_count=len(CONTENT),
        )
        session.add(chapter)
        await session.flush()
        block = db.ReaderBlock(
            reader_item_id=item.id,
            chapter_id=chapter.id,
            order_index=0,
            block_type="paragraph",
            source_text=CONTENT,
            content_hash=hashlib.sha256(CONTENT.encode("utf-8")).hexdigest()[:16],
            locator={},
            translatable=True,
        )
        session.add(block)
        await session.flush()
        await session.commit()
        token = await get_jwt_strategy().write_token(user)
        print(json.dumps({
        "token": token,
        "item_id": int(item.id),
        "search_space_id": int(space.id),
        "chapter_id": int(chapter.id),
        "block_id": int(block.id),
    }))

asyncio.run(seed_reader())
"""


@contextmanager
def _live_stack(
    probe=None,
    sandbox: Path | None = None,
    tmp_path: Path | None = None,
    *,
    name: str = "live",
    env: dict[str, str] | None = None,
    identity: dict[str, Any] | None = None,
):
    if identity is None:
        if probe is None:
            raise ValueError("identity is required when no probe is supplied")
        identity = json.loads(probe(_SEED_SCRIPT).strip().splitlines()[-1])
    if env is None:
        env = _env(tmp_path)
        env.pop("EMBEDDING_MODEL", None)
        env.update(
            LONG_TERM_MEMORY_ENABLED="FALSE",
            ZENKB_ENABLED="FALSE",
            ZENKB_BASE_URL="http://127.0.0.1:1",
            ZENKB_API_TOKEN="synthetic",
            PYTHONUNBUFFERED="1",
        )
    else:
        env = dict(env)
    profile = str(env.get("APP_PROFILE", "local"))
    db_path = (
        Path(str(env["DATABASE_URL"]).removeprefix("sqlite+aiosqlite:///"))
        if profile == "local"
        else None
    )
    instance_id = None
    if db_path is not None:
        with closing(sqlite3.connect(db_path)) as connection:
            instance_id = connection.execute(
                "SELECT instance_id FROM local_instance"
            ).fetchone()[0]

    redis_port = free_port()
    fake_port = free_port()
    api_port = free_port()
    log_dir = tmp_path / f"{name}-logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    redis_log = log_dir / "redis.log"
    api_log = log_dir / "api.log"
    worker_log = log_dir / "worker.log"
    file_root = tmp_path / f"{name}-instance-data"
    file_root.mkdir()

    class ProviderHandler(_ProviderHandler):
        pass

    ProviderHandler.requests = []
    provider_server = ThreadingHTTPServer(("127.0.0.1", fake_port), ProviderHandler)
    provider_thread = threading.Thread(
        target=provider_server.serve_forever, daemon=True
    )
    provider_thread.start()

    broker_url = f"redis://127.0.0.1:{redis_port}/0"
    result_backend = f"redis://127.0.0.1:{redis_port}/1"
    env.update(
        TASK_FILE_ROOT=str(file_root),
        CELERY_BROKER_URL=broker_url,
        CELERY_RESULT_BACKEND=result_backend,
        CELERY_TASK_ALWAYS_EAGER="FALSE",
        WRITING_EXPORT_DIR=str(file_root / "exports"),
        TRANSLATION_PROVIDER="openai_compatible",
        TRANSLATION_ENABLED="TRUE",
        LLM_TRANSLATION_MODEL="deterministic-m4",
        TRANSLATION_BASE_URL=f"http://127.0.0.1:{fake_port}/v1",
        TRANSLATION_API_KEY="loopback-test-key",
        PYTHONUNBUFFERED="1",
    )
    if instance_id is not None:
        env["TASK_INSTANCE_ID"] = instance_id
    redis_process = None
    api_process = None
    worker_process = None
    log_handles = []
    redis_client = None
    try:
        redis_process = _start_redis(redis_port, redis_log)
        _wait_redis(redis_port, redis_process, redis_log)
        redis_client = redis.Redis(host="127.0.0.1", port=redis_port)

        # Resolve the namespace in a separate process with the exact child env.
        namespace_json = subprocess.run(
            [
                sys.executable,
                "-s",
                "-B",
                "-c",
                "import json; from app.bootstrap import bootstrap; "
                "from app.infrastructure.tasks.namespace import resolve_task_namespace; "
                "n=resolve_task_namespace(bootstrap()); "
                "print(json.dumps({'queue':n.queue,'worker_node':n.worker_node,"
                "'fingerprint':n.fingerprint,"
                "'beat_schedule_file':str(n.beat_schedule_file),"
                "'beat_lock_file':str(n.beat_lock_file)}))",
            ],
            cwd=sandbox,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=True,
        )
        target = json.loads(namespace_json.stdout.strip().splitlines()[-1])
        env["TASK_NAMESPACE_FINGERPRINT"] = target["fingerprint"]

        api_log_handle = api_log.open("wb")
        log_handles.append(api_log_handle)
        if profile == "local":
            # These broker isolation/outage tests use SQLite as a lightweight
            # database, but explicitly exercise the Celery adapter on both ends.
            api_command = [
                sys.executable,
                "-c",
                "import uvicorn\n"
                "from app.app import app\n"
                "from app.infrastructure.tasks.dispatcher import get_task_dispatcher\n"
                "from app.infrastructure.tasks.celery_dispatcher import CeleryTaskDispatcher\n"
                "app.dependency_overrides[get_task_dispatcher] = lambda: CeleryTaskDispatcher()\n"
                f"uvicorn.run(app, host='127.0.0.1', port={api_port}, log_level='warning')\n",
            ]
        elif sys.platform.startswith("win"):
            # psycopg's async pool needs a selector loop; Windows defaults to Proactor.
            api_command = [
                sys.executable,
                "-c",
                "import asyncio, sys\n"
                "asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())\n"
                "import uvicorn\n"
                f"uvicorn.run('app.app:app', host='127.0.0.1', port={api_port}, "
                "log_level='warning')\n",
            ]
        else:
            api_command = [
                sys.executable,
                "-m",
                "uvicorn",
                "app.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(api_port),
                "--log-level",
                "warning",
            ]
        api_process = subprocess.Popen(
            api_command,
            cwd=sandbox,
            env=env,
            stdout=api_log_handle,
            stderr=subprocess.STDOUT,
        )
        api_url = f"http://127.0.0.1:{api_port}"
        _wait_http(api_process, f"{api_url}/openapi.json", api_log)

        worker_process = None
        for attempt in range(2):
            worker_process, worker_log_handle = _spawn_worker(
                sandbox, env, target, worker_log, append=bool(attempt)
            )
            log_handles.append(worker_log_handle)
            try:
                _wait_worker(
                    worker_process,
                    broker_url,
                    worker_log,
                    timeout=180,
                )
                break
            except Exception:
                _stop(worker_process)
                if attempt:
                    raise

        beat_log = log_dir / "beat.log"
        beat_log_handle = beat_log.open("wb")
        log_handles.append(beat_log_handle)
        beat_process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "celery",
                "-A",
                "app.celery_app",
                "beat",
                "--loglevel=INFO",
            ],
            cwd=sandbox,
            env=env,
            stdout=beat_log_handle,
            stderr=subprocess.STDOUT,
        )
        beat_deadline = time.monotonic() + 30
        while time.monotonic() < beat_deadline:
            if beat_process.poll() is not None:
                break
            if Path(target["beat_schedule_file"]).exists():
                break
            time.sleep(0.25)
        if beat_process.poll() is not None:
            pytest.fail(
                f"Celery beat exited early ({beat_process.returncode}): "
                f"{_tail(beat_log)}"
            )

        stack = LiveStack(
            sandbox=sandbox,
            tmp_path=tmp_path,
            db_path=db_path,
            env=env,
            namespace=target,
            redis_process=redis_process,
            api_process=api_process,
            worker_process=worker_process,
            beat_process=beat_process,
            api_url=api_url,
            broker_url=broker_url,
            result_backend=result_backend,
            token=identity["token"],
            item_id=identity["item_id"],
            search_space_id=identity["search_space_id"],
            chapter_id=identity["chapter_id"],
            block_id=identity["block_id"],
            provider_requests=ProviderHandler.requests,
            redis_client=redis_client,
            api_log=api_log,
            worker_log=worker_log,
            beat_log=beat_log,
            redis_log=redis_log,
            foreign_job_id=None,
            web_url=None,
        )
        yield stack
    finally:
        _stop(beat_process)
        _stop(worker_process)
        _stop(api_process)
        if redis_client is not None:
            with suppress(redis.RedisError):
                redis_client.shutdown(nosave=True)
        _stop(redis_process)
        provider_server.shutdown()
        provider_server.server_close()
        provider_thread.join(timeout=5)
        for handle in log_handles:
            handle.close()


@pytest.fixture
def live_stack(probe, sandbox: Path, tmp_path: Path):
    with _live_stack(probe, sandbox, tmp_path) as stack:
        yield stack


# Public names for tests that start more than one instance in a single test.
start_stack = _live_stack


def restart_worker(stack) -> subprocess.Popen:
    """Bring a stopped instance worker back on its own queue and wait for it."""
    process, handle = _spawn_worker(
        stack.sandbox, stack.env, stack.namespace, stack.worker_log, append=True
    )
    try:
        _wait_worker(process, stack.broker_url, stack.worker_log, timeout=180)
    except Exception:
        _stop(process)
        handle.close()
        raise
    stack.worker_process = process
    stack.worker_log_handle = handle
    return process


_WEB_ROOT = Path(__file__).resolve().parents[3] / "ty_web"


@contextmanager
def start_web(
    stack,
    *,
    root: Path | None = None,
    name: str | None = None,
    port: int | None = None,
):
    """Serve the built Next.js app against one backend and yield its base URL."""
    node = shutil.which("node")
    if not node:
        pytest.fail("Node.js is required for the M4 Web entry test")
    next_bin = _WEB_ROOT / "node_modules" / "next" / "dist" / "bin" / "next"
    if not (_WEB_ROOT / ".next" / "BUILD_ID").is_file():
        pytest.fail("Build the Web app first: `npm run build` in ty_web")
    web_port = port or free_port()
    log = (root or stack.tmp_path) / f"{name or 'web'}-web.log"
    env = dict(os.environ)
    env.update(
        BACKEND_URL=stack.api_url,
        NEXT_TELEMETRY_DISABLED="1",
        NODE_ENV="production",
    )
    handle = log.open("wb")
    process = subprocess.Popen(
        [node, str(next_bin), "start", "-p", str(web_port)],
        cwd=_WEB_ROOT,
        env=env,
        stdout=handle,
        stderr=subprocess.STDOUT,
    )
    url = f"http://127.0.0.1:{web_port}"
    try:
        _wait_http(process, f"{url}/", log)
        stack.web_url = url
        stack.web_process = process
        yield url
    finally:
        _stop(process)
        handle.close()
        stack.web_url = None
        stack.web_process = None


def prepare_local_instance(
    sandbox: Path,
    root: Path,
    *,
    name: str,
    content: str = "Hello live worker",
    title: str | None = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Migrate and seed one isolated Local instance rooted at ``root``."""
    env = _env(root)
    env.pop("EMBEDDING_MODEL", None)
    env.update(
        SECRET_KEY=f"m4-{name}-secret",
        LONG_TERM_MEMORY_ENABLED="FALSE",
        ZENKB_ENABLED="FALSE",
        ZENKB_BASE_URL="http://127.0.0.1:1",
        ZENKB_API_TOKEN="synthetic",
        M4_SEED_CONTENT=content,
        M4_SEED_TITLE=title or f"M4 Live {name}",
        PYTHONUNBUFFERED="1",
    )
    migrated = subprocess.run(
        [
            sys.executable,
            "-s",
            "-B",
            "-m",
            "app.infrastructure.database.migrate",
            "init",
        ],
        cwd=sandbox,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    assert migrated.returncode == 0, (migrated.stdout + migrated.stderr)[-3000:]
    seeded = subprocess.run(
        [sys.executable, "-s", "-c", "import asyncio\n" + _SEED_SCRIPT],
        cwd=sandbox,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    assert seeded.returncode == 0, (seeded.stdout + seeded.stderr)[-3000:]
    identity = json.loads(seeded.stdout.strip().splitlines()[-1])
    identity["name"] = name
    return env, identity


@contextmanager
def postgres_container(tmp_path: Path, *, image: str | None = None):
    """Start a throwaway pgvector database and yield its asyncpg URL."""
    docker = shutil.which("docker")
    if not docker:
        pytest.fail("Docker is required for the isolated Server PostgreSQL")
    port = free_port()
    name = f"m4-pg-{port}"
    image = image or os.environ.get("M4_PG_IMAGE") or "pgvector/pgvector:pg16"
    subprocess.run(
        [docker, "rm", "-f", name], capture_output=True, check=False, timeout=60
    )
    started = subprocess.run(
        [
            docker,
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "-e",
            "POSTGRES_PASSWORD=m4pass",
            "-e",
            "POSTGRES_DB=taiyi",
            "-p",
            f"{port}:5432",
            image,
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if started.returncode != 0:
        pytest.fail(
            "Docker PostgreSQL failed to start: "
            f"{(started.stderr or started.stdout).strip()[:500]}; "
            f"pre-pull the image with `docker pull {image}`"
        )
    try:
        ready = False
        for _ in range(120):
            probe = subprocess.run(
                [
                    docker,
                    "exec",
                    name,
                    "psql",
                    "-U",
                    "postgres",
                    "-d",
                    "taiyi",
                    "-c",
                    "CREATE EXTENSION IF NOT EXISTS vector",
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if probe.returncode == 0:
                ready = True
                break
            time.sleep(1)
        if not ready:
            pytest.fail("PostgreSQL did not accept the vector extension in time")
        yield f"postgresql+asyncpg://postgres:m4pass@127.0.0.1:{port}/taiyi"
    finally:
        subprocess.run(
            [docker, "rm", "-f", name], capture_output=True, check=False, timeout=60
        )


def prepare_server_instance(
    sandbox: Path,
    root: Path,
    *,
    name: str,
    database_url: str,
    content: str = "Hello live worker",
    title: str | None = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Migrate and seed one isolated Server instance against PostgreSQL."""
    env = _env(root)
    env.pop("EMBEDDING_MODEL", None)
    env.update(
        APP_PROFILE="server",
        DATABASE_URL=database_url,
        SECRET_KEY=f"m4-{name}-secret",
        DEV_AUTO_USER="FALSE",
        LONG_TERM_MEMORY_ENABLED="FALSE",
        ZENKB_ENABLED="FALSE",
        ZENKB_BASE_URL="http://127.0.0.1:1",
        ZENKB_API_TOKEN="synthetic",
        OPENAI_EMBEDDING_DIMENSION="768",
        M4_SEED_CONTENT=content,
        M4_SEED_TITLE=title or f"M4 Live {name}",
        PYTHONUNBUFFERED="1",
    )
    migrated = subprocess.run(
        [
            sys.executable,
            "-s",
            "-B",
            "-m",
            "app.infrastructure.database.migrate",
            "init",
        ],
        cwd=sandbox,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
        check=False,
    )
    assert migrated.returncode == 0, (migrated.stdout + migrated.stderr)[-3000:]
    seeded = subprocess.run(
        [sys.executable, "-s", "-c", "import asyncio\n" + _SEED_SCRIPT],
        cwd=sandbox,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    assert seeded.returncode == 0, (seeded.stdout + seeded.stderr)[-3000:]
    identity = json.loads(seeded.stdout.strip().splitlines()[-1])
    identity["name"] = name
    return env, identity

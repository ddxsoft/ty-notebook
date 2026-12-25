"""Resolve and verify the Redis/Celery/file target of one application instance."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from app.bootstrap import BACKEND_ROOT, bootstrap, current_settings
from app.infrastructure.database.settings import PROFILE_LOCAL, DatabaseSettings

logger = logging.getLogger(__name__)

TASK_INSTANCE_ID_ENV = "TASK_INSTANCE_ID"
TASK_FILE_ROOT_ENV = "TASK_FILE_ROOT"
TASK_NAMESPACE_FINGERPRINT_ENV = "TASK_NAMESPACE_FINGERPRINT"
TASK_LEGACY_QUEUE_ENV = "TASK_LEGACY_QUEUE"

TASK_INSTANCE_HEADER = "x-taiyi-instance-id"
TASK_FINGERPRINT_HEADER = "x-taiyi-namespace-fingerprint"

_DEFAULT_BROKER = "redis://127.0.0.1:6379/0"
_DEFAULT_RESULT = "redis://127.0.0.1:6379/1"
_INSTANCE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class TaskNamespaceError(RuntimeError):
    """A process cannot prove it targets the same isolated instance."""


class TaskTargetMismatch(RuntimeError):  # noqa: N818 - public contract name
    """An inbound task message belongs to another instance or is unscoped."""


@dataclass(frozen=True)
class TaskNamespace:
    profile: str
    instance_id: str
    database_target: str
    file_root: Path
    broker_url: str = field(repr=False)
    result_backend: str = field(repr=False)
    queue: str
    worker_node: str
    beat_schedule_file: Path
    beat_lock_file: Path
    legacy_headers_allowed: bool = False
    legacy_queue: str | None = None
    fingerprint: str = field(init=False)

    def __post_init__(self) -> None:
        material = "\0".join(
            (
                self.profile,
                self.instance_id,
                self.database_target,
                self.file_root.as_posix(),
                self.broker_url,
                self.result_backend,
                self.queue,
                self.worker_node,
                self.beat_schedule_file.as_posix(),
                self.beat_lock_file.as_posix(),
                "1" if self.legacy_headers_allowed else "0",
                self.legacy_queue or "",
            )
        )
        digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]
        object.__setattr__(self, "fingerprint", digest)

    def describe(self) -> dict[str, str]:
        """Return only fields safe to write to logs or health responses."""
        return {
            "profile": self.profile,
            "fingerprint": self.fingerprint,
        }

    @property
    def consumed_queues(self) -> tuple[str, ...]:
        if self.legacy_queue and self.legacy_queue != self.queue:
            return (self.queue, self.legacy_queue)
        return (self.queue,)


def _required(value: str | None, name: str) -> str:
    if value is None:
        raise TaskNamespaceError(f"{name}: required for an explicit task namespace")
    cleaned = value.strip()
    if not cleaned:
        raise TaskNamespaceError(f"{name}: must not be blank")
    return cleaned


def _optional_url(env: os._Environ[str], name: str, default: str) -> str:
    if name not in env:
        return default
    value = _required(env.get(name), name)
    parsed = urlsplit(value)
    if parsed.scheme not in {"redis", "rediss"} or not parsed.hostname:
        raise TaskNamespaceError(f"{name}: a Redis URL is required")
    return value


def _file_root(values: os._Environ[str], settings: DatabaseSettings) -> Path:
    raw = values.get(TASK_FILE_ROOT_ENV)
    if raw is None:
        if settings.profile == PROFILE_LOCAL and settings.database_path is not None:
            return settings.database_path.parent.resolve()
        return BACKEND_ROOT.resolve()
    text = _required(raw, TASK_FILE_ROOT_ENV)
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = BACKEND_ROOT / path
    path = path.resolve()
    if not path.is_dir():
        raise TaskNamespaceError(f"{TASK_FILE_ROOT_ENV}: directory does not exist")
    return path


def _local_instance_id(settings: DatabaseSettings) -> str:
    database = settings.database_path
    if database is None or not database.is_file():
        raise TaskNamespaceError(
            "Local database is not initialized; run migrate init before resolving tasks"
        )
    try:
        with closing(
            sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
        ) as connection:
            row = connection.execute(
                "SELECT instance_id FROM local_instance LIMIT 1"
            ).fetchone()
    except sqlite3.Error:
        raise TaskNamespaceError(
            "Local database instance binding is unreadable"
        ) from None
    if row is None:
        raise TaskNamespaceError("Local database has no instance binding")
    try:
        return str(UUID(str(row[0])))
    except (ValueError, TypeError):
        raise TaskNamespaceError("Local database instance binding is invalid") from None


def resolve_task_namespace(
    settings: DatabaseSettings, *, env: os._Environ[str] | None = None
) -> TaskNamespace:
    """Derive this process's resources and reject incomplete explicit manifests."""
    values = os.environ if env is None else env
    explicit = TASK_INSTANCE_ID_ENV in values
    if explicit:
        instance_id = _required(values.get(TASK_INSTANCE_ID_ENV), TASK_INSTANCE_ID_ENV)
        _required(values.get(TASK_FILE_ROOT_ENV), TASK_FILE_ROOT_ENV)
        if not settings.is_local:
            for required_name in ("CELERY_BROKER_URL", "CELERY_RESULT_BACKEND"):
                _required(values.get(required_name), required_name)
    elif settings.profile == PROFILE_LOCAL:
        instance_id = _local_instance_id(settings)
    else:
        digest = hashlib.sha256(settings.target_id.encode("utf-8")).hexdigest()[:8]
        instance_id = f"server-legacy-{digest}"
    if not _INSTANCE_ID_PATTERN.fullmatch(instance_id):
        name = TASK_INSTANCE_ID_ENV if explicit else "task instance ID"
        raise TaskNamespaceError(f"{name}: unsupported characters")
    if settings.profile == PROFILE_LOCAL:
        bound = _local_instance_id(settings)
        if explicit and instance_id != bound:
            raise TaskNamespaceError(
                "TASK_INSTANCE_ID does not match local_instance binding"
            )
        instance_id = bound

    file_root = _file_root(values, settings)
    broker_url = _optional_url(values, "CELERY_BROKER_URL", _DEFAULT_BROKER)
    result_backend = _optional_url(values, "CELERY_RESULT_BACKEND", _DEFAULT_RESULT)
    queue = f"ty.{instance_id}"
    worker_node = f"ty.{instance_id}@%h"
    celery_dir = file_root / "celery"
    legacy_allowed = not explicit
    legacy_queue = None
    if not explicit and TASK_LEGACY_QUEUE_ENV in values:
        legacy_queue = _required(
            values.get(TASK_LEGACY_QUEUE_ENV), TASK_LEGACY_QUEUE_ENV
        )
    namespace = TaskNamespace(
        profile=settings.profile,
        instance_id=instance_id,
        database_target=settings.target_id,
        file_root=file_root,
        broker_url=broker_url,
        result_backend=result_backend,
        queue=queue,
        worker_node=worker_node,
        beat_schedule_file=celery_dir / f"beat.{instance_id}.schedule",
        beat_lock_file=celery_dir / f"beat.{instance_id}.lock",
        legacy_headers_allowed=legacy_allowed,
        legacy_queue=legacy_queue,
    )
    expected = values.get(TASK_NAMESPACE_FINGERPRINT_ENV)
    if expected is not None and not hmac.compare_digest(
        expected.strip(), namespace.fingerprint
    ):
        raise TaskNamespaceError(
            f"{TASK_NAMESPACE_FINGERPRINT_ENV}: fingerprint does not match target"
        )
    return namespace


def verify_task_target(settings: DatabaseSettings, namespace: TaskNamespace) -> None:
    """Prove a process's full manifest matches settings and environment."""
    if not isinstance(namespace, TaskNamespace):
        raise TaskNamespaceError("namespace must be a TaskNamespace")
    expected = resolve_task_namespace(settings)
    fields = (
        "profile",
        "instance_id",
        "database_target",
        "file_root",
        "broker_url",
        "result_backend",
        "queue",
        "worker_node",
        "beat_schedule_file",
        "beat_lock_file",
        "legacy_headers_allowed",
        "legacy_queue",
    )
    for name in fields:
        if getattr(namespace, name) != getattr(expected, name):
            raise TaskNamespaceError(f"task namespace mismatch: {name}")
    if namespace.fingerprint != expected.fingerprint:
        raise TaskNamespaceError("task namespace mismatch: fingerprint")


def configure_task_runtime(namespace: TaskNamespace, *, app=None) -> TaskNamespace:
    """Apply one verified namespace to Celery; Local is always single-concurrency."""
    if app is None:
        from app.celery_app import celery_app as app

    namespace.beat_schedule_file.parent.mkdir(parents=True, exist_ok=True)
    updates: dict[str, object] = {
        "broker_url": namespace.broker_url,
        "result_backend": namespace.result_backend,
        "task_default_queue": namespace.queue,
        "task_default_exchange": namespace.queue,
        "task_default_routing_key": namespace.queue,
        "beat_schedule_filename": str(namespace.beat_schedule_file),
    }
    if namespace.profile == PROFILE_LOCAL:
        updates["worker_concurrency"] = 1
        if sys.platform.startswith("win"):
            updates["worker_pool"] = "solo"
    # Celery's attribute access caches values returned by ``conf.update`` on
    # some already-read keys (notably broker_url); assign each key directly.
    for key, value in updates.items():
        setattr(app.conf, key, value)
    app.conf.task_routes = {"*": {"queue": namespace.queue}}
    return namespace


class BeatLock:
    def __init__(self, path: Path, handle) -> None:
        self.path = path
        self._handle = handle

    def release(self) -> None:
        handle = self._handle
        if handle is None:
            return
        self._handle = None
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            handle.close()


def acquire_beat_lock(namespace: TaskNamespace) -> BeatLock:
    """Acquire the per-instance OS lock so a second Beat exits before writing."""
    path = namespace.beat_lock_file
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")  # noqa: SIM115 - held for the process lifetime
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise TaskNamespaceError(
            "Beat lock is already held for this task instance"
        ) from None
    return BeatLock(path, handle)


_active_namespace: TaskNamespace | None = None


def set_active_task_namespace(namespace: TaskNamespace | None) -> None:
    global _active_namespace
    _active_namespace = namespace


def active_task_namespace() -> TaskNamespace | None:
    return _active_namespace


def runtime_task_namespace() -> TaskNamespace:
    if _active_namespace is not None:
        return _active_namespace
    settings = current_settings() or bootstrap()
    return resolve_task_namespace(settings)


def verify_task_message(request, namespace: TaskNamespace | None = None) -> None:
    """Reject missing headers in strict mode and every foreign execution target."""
    target = namespace or runtime_task_namespace()
    headers = getattr(request, "headers", None) or {}
    supplied = headers.get(TASK_INSTANCE_HEADER)
    if supplied is None:
        if target.legacy_headers_allowed:
            return
        raise TaskTargetMismatch("Task message is missing its instance header")
    if not hmac.compare_digest(str(supplied), target.instance_id):
        raise TaskTargetMismatch("Task message belongs to another instance")
    fingerprint = headers.get(TASK_FINGERPRINT_HEADER)
    if fingerprint is not None and not hmac.compare_digest(
        str(fingerprint), target.fingerprint
    ):
        raise TaskTargetMismatch("Task message namespace fingerprint differs")


def _manifest(namespace: TaskNamespace) -> dict[str, object]:
    return {
        "profile": namespace.profile,
        "instance_id": namespace.instance_id,
        "fingerprint": namespace.fingerprint,
        "queue": namespace.queue,
        "worker_node": namespace.worker_node,
        "beat_schedule_file": str(namespace.beat_schedule_file),
        "beat_lock_file": str(namespace.beat_lock_file),
        "consumed_queues": list(namespace.consumed_queues),
    }


def main(argv: list[str] | None = None) -> int:
    """Small launcher interface that never prints broker credentials."""
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(description="Verify or inspect this task instance")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--check", action="store_true", help="verify and print fingerprint"
    )
    group.add_argument(
        "--json", action="store_true", help="print safe launcher manifest"
    )
    group.add_argument(
        "--field",
        choices=(
            "instance-id",
            "fingerprint",
            "queue",
            "worker-node",
            "beat-file",
            "beat-lock",
        ),
    )
    args = parser.parse_args(argv)
    try:
        settings = current_settings() or bootstrap()
        namespace = resolve_task_namespace(settings)
        verify_task_target(settings, namespace)
    except Exception as exc:
        print(
            f"Task namespace verification failed ({type(exc).__name__})",
            file=sys.stderr,
        )
        return 2
    if args.json:
        print(json.dumps(_manifest(namespace), ensure_ascii=False))
    elif args.field == "instance-id":
        print(namespace.instance_id)
    elif args.field == "fingerprint" or args.check:
        print(namespace.fingerprint)
    elif args.field == "queue":
        print(namespace.queue)
    elif args.field == "worker-node":
        print(namespace.worker_node)
    elif args.field == "beat-file":
        print(namespace.beat_schedule_file)
    elif args.field == "beat-lock":
        print(namespace.beat_lock_file)
    return 0


__all__ = [
    "TASK_FINGERPRINT_HEADER",
    "TASK_INSTANCE_HEADER",
    "BeatLock",
    "TaskNamespace",
    "TaskNamespaceError",
    "TaskTargetMismatch",
    "acquire_beat_lock",
    "active_task_namespace",
    "configure_task_runtime",
    "resolve_task_namespace",
    "runtime_task_namespace",
    "set_active_task_namespace",
    "verify_task_message",
    "verify_task_target",
]


if __name__ == "__main__":
    raise SystemExit(main())

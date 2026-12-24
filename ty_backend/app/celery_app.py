"""Celery application configuration and setup."""

import logging
import os
import sys

from celery import Celery
from celery.app.task import Task as CeleryBaseTask
from celery.signals import beat_init, celeryd_init

from app.bootstrap import bootstrap, current_settings
from app.infrastructure.tasks.namespace import (
    TaskNamespace,
    TaskNamespaceError,
    acquire_beat_lock,
    configure_task_runtime,
    resolve_task_namespace,
    set_active_task_namespace,
    verify_task_message,
    verify_task_target,
)

# 引导必须先于任何应用模块导入：解析数据库目标并补齐选定环境文件的值。
bootstrap()
logger = logging.getLogger(__name__)

# Get Celery configuration from environment
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/1")

# Create Celery app
celery_app = Celery(
    "taiyi",
    broker=CELERY_BROKER_URL,
    backend=CELERY_RESULT_BACKEND,
    include=[
        "app.tasks.celery_tasks.document_tasks",
        "app.tasks.celery_tasks.podcast_tasks",
        "app.tasks.celery_tasks.blocknote_migration_tasks",
        "app.tasks.celery_tasks.document_reindex_tasks",
        "app.tasks.celery_tasks.reader_tasks",
        "app.tasks.celery_tasks.translation_tasks",
        "app.tasks.celery_tasks.writing_tasks",
    ],
)


class InstanceAwareTask(CeleryBaseTask):
    """Validate the instance header before any business handler can run."""

    def __call__(self, *args, **kwargs):
        verify_task_message(self.request)
        return super().__call__(*args, **kwargs)


celery_app.Task = InstanceAwareTask

# Celery configuration
celery_config = {
    # Task settings
    "task_serializer": "json",
    "accept_content": ["json"],
    "result_serializer": "json",
    "timezone": "UTC",
    "enable_utc": True,
    # Real broker/worker delivery is the production contract; tests opt into
    # an in-process dispatcher instead of flipping Celery into eager mode.
    "task_always_eager": False,
    # Task execution settings
    "task_track_started": True,
    "task_time_limit": 28800,  # 8 hour hard limit
    "task_soft_time_limit": 28200,  # 7 hours 50 minutes soft limit
    # Result backend settings
    "result_expires": 86400,  # Results expire after 24 hours
    "result_extended": True,
    # Worker settings
    "worker_prefetch_multiplier": 1,
    "worker_max_tasks_per_child": 1000,
    # Retry settings
    "task_acks_late": True,
    "task_reject_on_worker_lost": True,
    # Broker settings
    "broker_connection_retry_on_startup": True,
    # Beat scheduler settings
    "beat_max_loop_interval": 60,  # Check every minute
}

if sys.platform.startswith("win"):
    # Windows doesn't support the default prefork pool.
    celery_config.setdefault("worker_pool", "solo")
    celery_config.setdefault("worker_concurrency", 1)

celery_app.conf.update(celery_config)

celery_app.conf.beat_schedule = {}

_task_namespace: TaskNamespace | None = None
_beat_lock = None


def _configure_import_namespace() -> TaskNamespace | None:
    """Best-effort import-time configuration; startup signals verify it again."""
    settings = current_settings() or bootstrap()
    try:
        namespace = resolve_task_namespace(settings)
    except TaskNamespaceError as exc:
        logger.debug("Task namespace unavailable at import (%s)", type(exc).__name__)
        return None
    configure_task_runtime(namespace, app=celery_app)
    set_active_task_namespace(namespace)
    logger.info(
        "Task namespace imported profile=%s fingerprint=%s",
        namespace.profile,
        namespace.fingerprint,
    )
    return namespace


_task_namespace = _configure_import_namespace()


def _verify_database(**_kwargs) -> TaskNamespace:
    """Signal.send catches Exception, so a rejected startup must exit explicitly."""
    import asyncio

    global _task_namespace
    try:
        settings = current_settings() or bootstrap()
        if settings.is_local:
            from app.infrastructure.database.local import verify_local_startup_sync

            verify_local_startup_sync(settings)
        else:
            from app.infrastructure.database.postgres import check_server

            asyncio.run(check_server(settings))
        namespace = resolve_task_namespace(settings)
        verify_task_target(settings, namespace)
        configure_task_runtime(namespace, app=celery_app)
        set_active_task_namespace(namespace)
        _task_namespace = namespace
    except Exception as exc:
        print(
            f"Database/task namespace preflight failed ({type(exc).__name__}); "
            "run migrate check",
            file=sys.stderr,
        )
        raise SystemExit(2) from exc
    print(
        f"Task worker target profile={namespace.profile} "
        f"fingerprint={namespace.fingerprint}",
        file=sys.stderr,
    )
    return namespace


@celeryd_init.connect
def _verify_worker_database(**_kwargs) -> None:
    _verify_database(**_kwargs)


@beat_init.connect
def _verify_beat_database(**_kwargs) -> None:
    global _beat_lock
    namespace = _verify_database(**_kwargs)
    if _beat_lock is None:
        _beat_lock = acquire_beat_lock(namespace)

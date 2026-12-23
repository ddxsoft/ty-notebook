"""Celery application configuration and setup."""

import os
import sys

from celery import Celery
from celery.signals import beat_init, celeryd_init

from app.bootstrap import bootstrap, current_settings

# 引导必须先于任何应用模块导入：解析数据库目标并补齐选定环境文件的值。
bootstrap()

# Get Celery configuration from environment
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/0")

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

# Celery configuration
celery_config = {
    # Task settings
    "task_serializer": "json",
    "accept_content": ["json"],
    "result_serializer": "json",
    "timezone": "UTC",
    "enable_utc": True,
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


@beat_init.connect
@celeryd_init.connect
def _verify_database(**_kwargs) -> None:
    """Signal.send catches Exception, so a rejected startup must exit explicitly."""
    import asyncio
    try:
        settings = current_settings() or bootstrap()
        if settings.is_local:
            from app.infrastructure.database.local import verify_local_startup_sync
            verify_local_startup_sync(settings)
        else:
            from app.infrastructure.database.postgres import check_server
            asyncio.run(check_server(settings))
    except Exception as exc:
        print(f"Database preflight failed ({type(exc).__name__}); run migrate check", file=sys.stderr)
        raise SystemExit(2) from exc

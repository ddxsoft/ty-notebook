"""Instance-scoped podcast occupancy and task-ownership records in Redis."""

from __future__ import annotations

import json
from typing import Any

import redis

from app.infrastructure.tasks import namespace as task_namespace

PODCAST_ACTIVE_TTL_SECONDS = 1800
PODCAST_TASK_TTL_SECONDS = 86400

_RENEW_SCRIPT = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("expire", KEYS[1], ARGV[2])
end
return 0
"""

_RELEASE_SCRIPT = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
end
return 0
"""


def active_key(instance_id: str, space_id: int) -> str:
    return f"{instance_id}:podcast:active:{space_id}"


def podcast_task_owner_key(instance_id: str, task_id: str) -> str:
    return f"{instance_id}:podcast:task:{task_id}"


def _client(
    namespace: Any | None = None, *, client: redis.Redis | None = None
) -> redis.Redis:
    if client is not None:
        return client
    resolved = namespace or task_namespace.runtime_task_namespace()
    return redis.Redis.from_url(
        resolved.broker_url,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
    )


def get_active_podcast_task(
    instance_id: str,
    space_id: int,
    *,
    client: redis.Redis | None = None,
    namespace: Any | None = None,
) -> str | None:
    value = _client(namespace, client=client).get(active_key(instance_id, space_id))
    return str(value) if value else None


def acquire_active_podcast(
    instance_id: str,
    space_id: int,
    task_id: str,
    *,
    ttl: int = PODCAST_ACTIVE_TTL_SECONDS,
    client: redis.Redis | None = None,
    namespace: Any | None = None,
) -> bool:
    """Atomically set the active execution ID only when no slot is occupied."""
    if ttl <= 0:
        raise ValueError("podcast occupancy TTL must be positive")
    return bool(
        _client(namespace, client=client).set(
            active_key(instance_id, space_id),
            task_id,
            nx=True,
            ex=int(ttl),
        )
    )


def renew_active_podcast(
    instance_id: str,
    space_id: int,
    task_id: str,
    *,
    ttl: int = PODCAST_ACTIVE_TTL_SECONDS,
    client: redis.Redis | None = None,
    namespace: Any | None = None,
) -> bool:
    """Refresh TTL only when the stored execution ID still matches this one."""
    if ttl <= 0:
        raise ValueError("podcast occupancy TTL must be positive")
    result = _client(namespace, client=client).eval(
        _RENEW_SCRIPT,
        1,
        active_key(instance_id, space_id),
        task_id,
        int(ttl),
    )
    return bool(int(result))


def release_active_podcast(
    instance_id: str,
    space_id: int,
    task_id: str,
    *,
    client: redis.Redis | None = None,
    namespace: Any | None = None,
) -> bool:
    """Delete the slot only for the execution that owns it; late tasks are no-ops."""
    result = _client(namespace, client=client).eval(
        _RELEASE_SCRIPT,
        1,
        active_key(instance_id, space_id),
        task_id,
    )
    return bool(int(result))


def record_podcast_task_owner(
    instance_id: str,
    task_id: str,
    space_id: int,
    *,
    ttl: int = PODCAST_TASK_TTL_SECONDS,
    client: redis.Redis | None = None,
    namespace: Any | None = None,
) -> None:
    """Keep the minimal instance/space mapping for as long as Celery results."""
    if ttl <= 0:
        raise ValueError("podcast task ownership TTL must be positive")
    payload = {
        "instance_id": instance_id,
        "task_id": task_id,
        "search_space_id": int(space_id),
    }
    _client(namespace, client=client).setex(
        podcast_task_owner_key(instance_id, task_id),
        int(ttl),
        json.dumps(payload, separators=(",", ":"), sort_keys=True),
    )


def get_podcast_task_owner(
    instance_id: str,
    task_id: str,
    *,
    client: redis.Redis | None = None,
    namespace: Any | None = None,
) -> dict[str, Any] | None:
    raw = _client(namespace, client=client).get(
        podcast_task_owner_key(instance_id, task_id)
    )
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    try:
        space_id = int(payload["search_space_id"])
    except (KeyError, TypeError, ValueError):
        return None
    if (
        payload.get("instance_id") != instance_id
        or payload.get("task_id") != task_id
        or space_id <= 0
    ):
        return None
    return {
        "instance_id": instance_id,
        "task_id": task_id,
        "search_space_id": space_id,
    }


def clear_podcast_task_owner(
    instance_id: str,
    task_id: str,
    *,
    client: redis.Redis | None = None,
    namespace: Any | None = None,
) -> None:
    _client(namespace, client=client).delete(
        podcast_task_owner_key(instance_id, task_id)
    )


__all__ = [
    "PODCAST_ACTIVE_TTL_SECONDS",
    "PODCAST_TASK_TTL_SECONDS",
    "acquire_active_podcast",
    "active_key",
    "clear_podcast_task_owner",
    "get_active_podcast_task",
    "get_podcast_task_owner",
    "podcast_task_owner_key",
    "record_podcast_task_owner",
    "release_active_podcast",
    "renew_active_podcast",
]

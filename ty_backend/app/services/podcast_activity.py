"""Instance-scoped podcast occupancy and task-ownership records in Redis."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

from app.infrastructure.tasks import namespace as task_namespace

if TYPE_CHECKING:
    import redis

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
    import redis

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


def encode_podcast_task_owner(
    *,
    instance_id: str,
    task_id: str,
    space_id: int,
    payload: dict[str, Any] | None = None,
    podcast_id: int | None = None,
    created_at: float | None = None,
) -> str:
    """Serialize the owner record, keeping the dispatch payload for manual retry."""
    record: dict[str, Any] = {
        "instance_id": instance_id,
        "task_id": task_id,
        "search_space_id": int(space_id),
        "created_at": float(time.time() if created_at is None else created_at),
    }
    if podcast_id is not None:
        record["podcast_id"] = int(podcast_id)
    if payload is not None:
        record["payload"] = {
            "source_content": str(payload.get("source_content") or ""),
            "podcast_title": str(payload.get("podcast_title") or "Taiyi Podcast"),
            "user_prompt": payload.get("user_prompt"),
        }
    return json.dumps(record, separators=(",", ":"), sort_keys=True)


def decode_podcast_task_owner(
    raw: str | bytes | None, *, instance_id: str, task_id: str
) -> dict[str, Any] | None:
    """Rebuild the owner record only when it belongs to this instance and task."""
    if not raw:
        return None
    try:
        record = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    try:
        space_id = int(record["search_space_id"])
    except (KeyError, TypeError, ValueError):
        return None
    if (
        record.get("instance_id") != instance_id
        or record.get("task_id") != task_id
        or space_id <= 0
    ):
        return None
    try:
        created_at = float(record.get("created_at") or 0)
    except (TypeError, ValueError):
        created_at = 0.0
    podcast_id = record.get("podcast_id")
    try:
        podcast_id = int(podcast_id) if podcast_id is not None else None
    except (TypeError, ValueError):
        podcast_id = None
    payload = record.get("payload")
    return {
        "instance_id": instance_id,
        "task_id": task_id,
        "search_space_id": space_id,
        "created_at": created_at,
        "podcast_id": podcast_id,
        "payload": payload if isinstance(payload, dict) else None,
    }


def record_podcast_task_owner(
    instance_id: str,
    task_id: str,
    space_id: int,
    *,
    payload: dict[str, Any] | None = None,
    podcast_id: int | None = None,
    created_at: float | None = None,
    ttl: int = PODCAST_TASK_TTL_SECONDS,
    client: redis.Redis | None = None,
    namespace: Any | None = None,
) -> None:
    """Keep the instance/space mapping plus retry payload for as long as results."""
    if ttl <= 0:
        raise ValueError("podcast task ownership TTL must be positive")
    _client(namespace, client=client).setex(
        podcast_task_owner_key(instance_id, task_id),
        int(ttl),
        encode_podcast_task_owner(
            instance_id=instance_id,
            task_id=task_id,
            space_id=space_id,
            payload=payload,
            podcast_id=podcast_id,
            created_at=created_at,
        ),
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
    return decode_podcast_task_owner(raw, instance_id=instance_id, task_id=task_id)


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
    "decode_podcast_task_owner",
    "encode_podcast_task_owner",
    "get_active_podcast_task",
    "get_podcast_task_owner",
    "podcast_task_owner_key",
    "record_podcast_task_owner",
    "release_active_podcast",
    "renew_active_podcast",
]


def claim_podcast(
    instance_id: str, space_id: int, task_id: str, *, client=None
) -> bool:
    """Only one delivery may start generation, including duplicate task IDs."""
    key = podcast_task_owner_key(instance_id, task_id)
    return bool(
        _client(client=client).eval(
            """
        if redis.call('get', KEYS[1]) ~= ARGV[1] or redis.call('exists', KEYS[2]) == 0 then
            return 0
        end
        return redis.call('set', KEYS[3], '1', 'NX', 'EX', ARGV[2])
        """,
            3,
            active_key(instance_id, space_id),
            key,
            key + ":claimed",
            task_id,
            PODCAST_TASK_TTL_SECONDS,
        )
    )


def link_podcast(
    instance_id: str, task_id: str, space_id: int, podcast_id: int, *, client=None
) -> bool:
    """Merge the placeholder into the live owner without refreshing its TTL."""
    return bool(
        _client(client=client).eval(
            """
        if redis.call('get', KEYS[1]) ~= ARGV[1] then return 0 end
        local raw = redis.call('get', KEYS[2])
        if not raw then return 0 end
        local owner = cjson.decode(raw)
        if owner.task_id ~= ARGV[1] or owner.search_space_id ~= tonumber(ARGV[2])
            or owner.instance_id ~= ARGV[3] then return 0 end
        owner.podcast_id = tonumber(ARGV[4])
        redis.call('set', KEYS[2], cjson.encode(owner), 'KEEPTTL')
        return 1
        """,
            2,
            active_key(instance_id, space_id),
            podcast_task_owner_key(instance_id, task_id),
            task_id,
            space_id,
            instance_id,
            podcast_id,
        )
    )

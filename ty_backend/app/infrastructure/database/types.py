"""双库共享模型的方言类型适配。

原则：
- 通用类型保持可移植；PostgreSQL 通过 ``with_variant`` 保留 JSONB/ARRAY/vector。
- 默认值只写值，不写 PostgreSQL 转型（``'[]'::jsonb``），以便 SQLite 建表。
- 用户标识统一使用 FastAPI Users 的 GUID：PG 为 UUID，SQLite 为 36 位文本。
- 时间戳统一 UTC 写入，SQLite 回读时补上 UTC 时区。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi_users_db_sqlalchemy import GUID
from sqlalchemy import JSON, DateTime, String, Text
from sqlalchemy.dialects.postgresql import ARRAY as PG_ARRAY, JSONB as PG_JSONB
from sqlalchemy.types import TypeDecorator, TypeEngine

from app.bootstrap import current_settings


class UTCDateTime(TypeDecorator):
    """UTC 时间戳：写入归一为 UTC，SQLite 回读补 UTC。"""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class UUIDString(TypeDecorator):
    """以 36 位带连字符文本存储的 UUID，读回为 ``uuid.UUID``。"""

    impl = String(36)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, uuid.UUID):
            return str(value)
        return str(uuid.UUID(str(value)))

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return uuid.UUID(str(value))


def json_type(*, none_as_null: bool = False) -> TypeEngine:
    """通用 JSON，PostgreSQL 使用 JSONB 方言变体。

    ``none_as_null=True`` 用于需要区分 "SQL NULL / 空集合 / 非空集合" 的三态列。
    """
    return JSON(none_as_null=none_as_null).with_variant(
        PG_JSONB(none_as_null=none_as_null), "postgresql"
    )


def string_array_type() -> TypeEngine:
    """字符串数组：通用 JSON，PostgreSQL 使用 ARRAY(String)。"""
    return JSON().with_variant(PG_ARRAY(String), "postgresql")


def user_id_type() -> TypeEngine:
    """用户标识：与 FastAPI Users 的 GUID 同编码。"""
    return GUID()


def utc_datetime_type() -> TypeEngine:
    return UTCDateTime()


def uuid_string_type() -> TypeEngine:
    return UUIDString()


def embedding_type() -> TypeEngine:
    """Local 使用可空 Text 占位；Server 使用配置维度的 vector。"""
    settings = current_settings()
    if settings is not None and settings.is_local:
        return Text()
    from app.config import config

    dimension = config.embedding_dimension
    if not dimension:
        raise ValueError(
            "无法确定向量维度：请配置 EMBEDDING_MODEL 或 OPENAI_EMBEDDING_DIMENSION"
        )
    from pgvector.sqlalchemy import Vector

    return Vector(dimension)


def utcnow() -> datetime:
    return datetime.now(UTC)

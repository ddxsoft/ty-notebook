"""Local-only settings. Never serialize the decrypted document to the API."""

import asyncio
import base64
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_GROUPS = {
    "llm": "LLM_PROVIDER LLM_MODEL LLM_BASE_URL LLM_TEMPERATURE LLM_SUMMARY_MODEL LLM_SUMMARY_TEMPERATURE LLM_CONTEXT_WINDOW ANTHROPIC_MODEL ANTHROPIC_BASE_URL LLM_RESEARCH_MODEL LLM_RESEARCH_TEMPERATURE LLM_API_KEY ANTHROPIC_API_KEY",
    "translation": "TRANSLATION_ENABLED TRANSLATION_PROVIDER LLM_TRANSLATION_MODEL TRANSLATION_BASE_URL TRANSLATION_TEMPERATURE DEEPL_API_URL TRANSLATION_MAX_CONCURRENCY TRANSLATION_BATCH_MAX_BLOCKS TRANSLATION_API_KEY DEEPL_API_KEY",
    "writing": "READER_ENABLED READER_MAX_UPLOAD_MB WRITING_ENABLED WRITING_AI_ENABLED WRITING_EXPORT_ENABLED LLM_WRITING_MODEL WRITING_BASE_URL WRITING_TEMPERATURE WRITING_MAX_SNAPSHOTS_PER_CHAPTER WRITING_API_KEY",
    "agent": "DEEPAGENT_SUBAGENT_ENABLED SKILLS_ENABLED LONG_TERM_MEMORY_ENABLED",
    "zenkb": "ZENKB_ENABLED ZENKB_BASE_URL ZENKB_COLLECTION_IDS ZENKB_SEARCH_DEADLINE_MS ZENKB_ALLOW_DEGRADED ZENKB_API_TOKEN",
    "speech": "TTS_SERVICE TTS_BASE_URL TTS_API_KEY STT_SERVICE",
}
SETTINGS_GROUPS = tuple(_GROUPS)
FIELD_GROUP = {k: g for g, names in _GROUPS.items() for k in names.split()}
SECRET_FIELD_NAMES = frozenset(
    k for k in FIELD_GROUP if k.endswith(("_API_KEY", "_API_TOKEN"))
)
_LIMITS = {
    "LLM_CONTEXT_WINDOW": (1, 10000000),
    "TRANSLATION_MAX_CONCURRENCY": (1, 10),
    "TRANSLATION_BATCH_MAX_BLOCKS": (1, 20),
    "READER_MAX_UPLOAD_MB": (1, 500),
    "WRITING_MAX_SNAPSHOTS_PER_CHAPTER": (10, 500),
    "ZENKB_SEARCH_DEADLINE_MS": (1000, 30000),
}
_CHOICES = {
    "LLM_PROVIDER": ("auto", "openai_compatible", "anthropic"),
    "TRANSLATION_PROVIDER": ("openai_compatible", "deepl", "anthropic"),
}


@dataclass(frozen=True)
class SettingSpec:
    group: str
    name: str

    def validate(self, v):
        k = self.name
        if k.endswith(("_ENABLED", "_DEGRADED")):
            valid = type(v) is bool
        elif k.endswith("_TEMPERATURE"):
            valid = type(v) in (float, int) and 0 <= v <= 2
        elif k in _LIMITS:
            lo, hi = _LIMITS[k]
            valid = type(v) is int and lo <= v <= hi
        elif k == "ZENKB_COLLECTION_IDS":
            valid = isinstance(v, list) and all(
                isinstance(i, str) and i.strip() for i in v
            )
        else:
            valid = (
                isinstance(v, str) and v.strip() and v == v.strip() and len(v) <= 2048
            )
            if valid and k in _CHOICES:
                valid = v in _CHOICES[k]
            if valid and k.endswith("_URL"):
                u = urlsplit(v)
                valid = (
                    u.scheme in ("http", "https")
                    and u.hostname
                    and u.port != 0
                    and u.username is None
                    and not any(c.isspace() or c in "\\?#" for c in v)
                )
                if valid and k == "ZENKB_BASE_URL":
                    from app.services.zenkb_client import _normalize_base_url

                    return _normalize_base_url(v)
        if not valid:
            raise ValueError(k)
        return v


VALUE_FIELD_SPECS = {
    k: SettingSpec(g, k) for k, g in FIELD_GROUP.items() if k not in SECRET_FIELD_NAMES
}


def settings_file_path() -> Path:
    from app.bootstrap import current_settings

    settings = current_settings()
    if not settings or not settings.is_local or not settings.database_path:
        raise ValueError("需要本地数据库路径")
    return settings.database_path.resolve().with_name("local-settings.json")


def snapshot_env_baseline():
    from app.config import _ENV_BASELINE

    return dict(_ENV_BASELINE)


def derive_settings_fernet(secret_key):
    if not secret_key or not secret_key.strip():
        raise ValueError("缺少本地加密密钥")
    key = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"ty-notebook-local",
        info=b"ty-local-settings-v1",
    ).derive(secret_key.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def mask_secret(raw):
    if not raw:
        return None
    return raw[:3] + "****" + raw[-4:] if len(raw) >= 8 else "****"


@dataclass
class LocalSettingsDoc:
    revision: int = 0
    updated_at: str | None = None
    values: dict = field(default_factory=dict)
    secrets: dict = field(default_factory=dict, repr=False)
    unset: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    encrypted: dict = field(default_factory=dict, repr=False)


@dataclass
class ResolvedField:
    value: Any = field(repr=False)
    source: str
    configured: bool
    masked: str | None


ResolvedSettings = dict[str, ResolvedField]


def resolve_effective_settings(baseline, doc=None) -> ResolvedSettings:
    doc = doc or LocalSettingsDoc()
    merged = doc.values | doc.secrets
    result = {}
    for k in FIELD_GROUP:
        v = baseline.get(k)
        source = "env" if k in os.environ else "default"
        if k in merged:
            v, source = merged[k], "override"
        if k in doc.unset:
            v, source = False if isinstance(v, bool) else "", "unset"
        if k == "ZENKB_COLLECTION_IDS":
            v = tuple(v or ())
        result[k] = ResolvedField(
            v, source, bool(v), mask_secret(v) if k in SECRET_FIELD_NAMES else None
        )
    summary = result["LLM_SUMMARY_MODEL"]
    if not summary.value:
        summary.value = result["LLM_MODEL"].value
        summary.configured = bool(summary.value)
    return result


def apply_patch(doc, values=None, secrets=None, unset=None):
    values = {} if values is None else values
    secrets = {} if secrets is None else secrets
    unset = [] if unset is None else unset
    if (
        not isinstance(values, dict)
        or not isinstance(secrets, dict)
        or not isinstance(unset, list)
        or not all(isinstance(k, str) for k in unset)
    ):
        raise ValueError("配置格式错误")
    if (
        values.keys() - VALUE_FIELD_SPECS.keys()
        or secrets.keys() - SECRET_FIELD_NAMES
        or set(unset) - FIELD_GROUP.keys()
        or set(unset) & (values.keys() | secrets.keys())
    ):
        raise ValueError("配置字段错误")
    empty = set(doc.unset)
    for k, v in values.items():
        empty.discard(k)
        if v is None:
            doc.values.pop(k, None)
        else:
            doc.values[k] = VALUE_FIELD_SPECS[k].validate(v)
    for k, v in secrets.items():
        empty.discard(k)
        doc.encrypted.pop(k, None)
        doc.secrets.pop(k, None)
        if v == {"action": "unset"}:
            empty.add(k)
        elif v != {"action": "clear"}:
            if not isinstance(v, str) or not v.strip() or not v.isprintable():
                raise ValueError(k)
            doc.secrets[k] = v
    for k in unset:
        if k in _LIMITS or k in _CHOICES or k.endswith("_TEMPERATURE"):
            raise ValueError(k)
        doc.values.pop(k, None)
        doc.secrets.pop(k, None)
        doc.encrypted.pop(k, None)
        empty.add(k)
    doc.unset = sorted(empty)


def read_local_settings_file(path, secret_key):
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if (
            not isinstance(raw, dict)
            or raw.get("schema_version") != 1
            or type(raw["revision"]) is not int
            or raw["revision"] < 0
            or not isinstance(raw["updated_at"], str)
        ):
            raise ValueError
        datetime.fromisoformat(raw["updated_at"])
        doc = LocalSettingsDoc(raw["revision"], raw["updated_at"])
        apply_patch(doc, raw["values"], unset=raw["unset"])
        encrypted = raw["secrets"]
        if not isinstance(encrypted, dict) or encrypted.keys() - SECRET_FIELD_NAMES:
            raise ValueError
        for k, token in encrypted.items():
            if not isinstance(token, str):
                raise ValueError
            doc.encrypted[k] = token
            try:
                doc.secrets[k] = (
                    derive_settings_fernet(secret_key).decrypt(token.encode()).decode()
                )
            except (InvalidToken, ValueError):
                doc.warnings.append(f"{k} 解密失败，已回退到环境配置，请重新填写。")
        return doc
    except FileNotFoundError:
        return LocalSettingsDoc()
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return LocalSettingsDoc(warnings=["无法读取本地配置，已回退到环境配置。"])


def write_local_settings_patch(
    path, secret_key, *, values=None, secrets=None, unset=None
):
    doc = read_local_settings_file(path, secret_key)
    if doc.warnings and not doc.encrypted:
        raise ValueError("请先修复本地配置文件")
    apply_patch(doc, values, secrets, unset)
    for k, v in doc.secrets.items():
        if k not in doc.encrypted:
            doc.encrypted[k] = (
                derive_settings_fernet(secret_key).encrypt(v.encode()).decode()
            )
    doc.revision += 1
    doc.updated_at = datetime.now(UTC).isoformat()
    data = {
        "schema_version": 1,
        "revision": doc.revision,
        "updated_at": doc.updated_at,
        "values": doc.values,
        "secrets": doc.encrypted,
        "unset": doc.unset,
    }
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            json.dump(data, tmp, ensure_ascii=False)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
    return doc


_reload_lock = asyncio.Lock()
_last_seen = None


def _stamp(path):
    try:
        stat = path.stat()
        return path, stat.st_mtime_ns, stat.st_size, stat.st_ino
    except FileNotFoundError:
        return path, None


def _apply(path):
    from app.config import config

    doc = read_local_settings_file(path, config.SECRET_KEY)
    fields = resolve_effective_settings(snapshot_env_baseline(), doc)
    changed = config.apply_runtime_settings({k: f.value for k, f in fields.items()})
    return doc, changed


def reload_local_settings_sync():
    global _last_seen
    path = settings_file_path()
    stamp = _stamp(path)
    doc, _ = _apply(path)
    _last_seen = stamp, doc.revision
    return doc


async def _refresh(changed):
    if not changed:
        return
    from app.agents.new_chat.chat_deepagent import clear_agent_cache

    clear_agent_cache()
    if any(k.startswith("ZENKB_") for k in changed):
        from app.services.zenkb_client import close_zenkb_client, init_zenkb_client

        await close_zenkb_client()
        await init_zenkb_client()
    if "LONG_TERM_MEMORY_ENABLED" in changed:
        from app.agents.new_chat.memory_store import (
            close_memory_store,
            setup_memory_store_tables,
        )
        from app.config import config

        if config.LONG_TERM_MEMORY_ENABLED:
            await setup_memory_store_tables()
        else:
            await close_memory_store()


async def _reload(only_changed):
    global _last_seen
    async with _reload_lock:
        path = settings_file_path()
        stamp = _stamp(path)
        if only_changed and _last_seen and _last_seen[0] == stamp:
            return None
        doc, changed = _apply(path)
        await _refresh(changed)
        _last_seen = stamp, doc.revision
        return doc


async def reload_local_settings_async():
    return await _reload(False)


async def sync_local_settings_if_changed():
    from app.bootstrap import current_settings

    settings = current_settings()
    if not settings or not settings.is_local:
        return False
    return await _reload(True) is not None

"""Authenticated Local settings writes and non-persistent provider checks."""

import asyncio
import re
from time import monotonic
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.config import config
from app.infrastructure import local_settings as store
from app.routes.system_routes import (
    current_document,
    require_local_owner,
    settings_view,
)

router = APIRouter(
    prefix="/local/settings", dependencies=[Depends(require_local_owner)]
)
_save_lock = asyncio.Lock()


class Patch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    values: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, Any] = Field(default_factory=dict, repr=False)
    unset: list[str] = Field(default_factory=list)


class Probe(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    target: Literal["llm", "translation", "writing", "zenkb"]
    draft_unset: list[str] = Field(default_factory=list)
    draft_values: dict[str, Any] = Field(default_factory=dict)
    draft_secrets: dict[str, Any] = Field(default_factory=dict, repr=False)


def invalid():
    # FastAPI's default validation response includes the rejected input.
    return HTTPException(422, "配置字段或取值无效")


@router.put("")
async def save(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    async with _save_lock:
        try:
            patch = Patch.model_validate(await request.json())
            store.write_local_settings_patch(
                store.settings_file_path(), config.SECRET_KEY, **patch.model_dump()
            )
        except ValueError:
            raise invalid() from None
        except OSError:
            raise HTTPException(500, "无法保存本地配置") from None
        doc = await store.reload_local_settings_async()
        return settings_view(True, doc)


def _endpoint(target, v):
    if target == "zenkb":
        from app.services.zenkb_client import _normalize_base_url

        base = _normalize_base_url(v["ZENKB_BASE_URL"])
        return (
            base + "/api/v1/consumer/capabilities",
            {"Authorization": "Bearer " + (v["ZENKB_API_TOKEN"] or "")},
            None,
        )

    translation = target == "translation"
    writing = target == "writing"
    provider = v["TRANSLATION_PROVIDER"] if translation else v["LLM_PROVIDER"]
    if provider == "deepl":
        key = v["DEEPL_API_KEY"] or ""
        default = (
            "https://api-free.deepl.com"
            if key.endswith(":fx")
            else "https://api.deepl.com"
        )
        base = (
            (v["DEEPL_API_URL"] or default)
            .rstrip("/")
            .removesuffix("/translate")
            .removesuffix("/v2")
        )
        return base + "/v2/usage", {"Authorization": "DeepL-Auth-Key " + key}, "deepl"

    if provider == "auto":
        provider = (
            "anthropic"
            if v["ANTHROPIC_API_KEY"] or v["ANTHROPIC_MODEL"]
            else "openai_compatible"
        )
    base = key = model = None
    if translation:
        base, key, model = (
            v["TRANSLATION_BASE_URL"],
            v["TRANSLATION_API_KEY"],
            v["LLM_TRANSLATION_MODEL"],
        )
    elif writing and v["LLM_WRITING_MODEL"]:
        base, key, model = (
            v["WRITING_BASE_URL"],
            v["WRITING_API_KEY"],
            v["LLM_WRITING_MODEL"],
        )
        if base or key:
            provider = "openai_compatible"
            base = base or "https://api.openai.com/v1"

    if provider == "anthropic":
        base = (
            (base or v["ANTHROPIC_BASE_URL"] or "https://api.anthropic.com")
            .rstrip("/")
            .removesuffix("/v1")
        )
        headers = {
            "x-api-key": key or v["ANTHROPIC_API_KEY"] or "",
            "anthropic-version": "2023-06-01",
        }
        return (
            base + "/v1/models",
            headers,
            model or v["ANTHROPIC_MODEL"] or v["LLM_MODEL"],
        )
    base = base or v["LLM_BASE_URL"] or "https://api.openai.com/v1"
    key = key or v["LLM_API_KEY"]
    return (
        base.rstrip("/") + "/models",
        ({"Authorization": "Bearer " + key} if key else {}),
        model or v["LLM_MODEL"],
    )


async def _check(target, values):
    url, headers, model = _endpoint(target, values)
    async with asyncio.timeout(10), httpx.AsyncClient(timeout=10.0) as client:
        result = await client.get(url, headers=headers)
        if target == "zenkb" and result.status_code == 404:
            result = await client.get(
                url.replace("/consumer/capabilities", "/capabilities"), headers=headers
            )
        result.raise_for_status()
        if target == "zenkb":
            data = result.json()
            version = data.get("contract_version") if isinstance(data, dict) else None
            if not isinstance(version, str) or not re.fullmatch(r"3\.[0-9]+", version):
                raise ValueError("contract_version")
            return version
        return model


@router.post("/test")
async def probe(request: Request):
    doc = current_document()
    try:
        draft = Probe.model_validate(await request.json())
        store.apply_patch(
            doc, draft.draft_values, draft.draft_secrets, draft.draft_unset
        )
    except ValueError:
        raise invalid() from None
    fields = store.resolve_effective_settings(store.snapshot_env_baseline(), doc)
    start = monotonic()
    model = None
    ok = False
    try:
        model = await _check(draft.target, {k: f.value for k, f in fields.items()})
        ok = True
        detail = "连接成功"
    except (TimeoutError, httpx.TimeoutException):
        detail = "连接超时"
    except httpx.HTTPStatusError as exc:
        detail = f"服务返回 HTTP {exc.response.status_code}"
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        detail = "连接失败，请检查地址、凭据及服务版本"
    return {
        "ok": ok,
        "target": draft.target,
        "latency_ms": int((monotonic() - start) * 1000),
        "detail": detail,
        "model_or_version": model,
    }

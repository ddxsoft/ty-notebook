from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import config
from app.db import User, get_async_session
from app.infrastructure import local_settings as store
from app.services.local_identity import resolve_local_owner
from app.users import current_active_user

router = APIRouter()
_PUBLIC_FIELDS = frozenset(
    [
        "LLM_PROVIDER",
        "LLM_MODEL",
        "LLM_SUMMARY_MODEL",
        "ANTHROPIC_MODEL",
        "LLM_RESEARCH_MODEL",
        "TRANSLATION_ENABLED",
        "TRANSLATION_PROVIDER",
        "LLM_TRANSLATION_MODEL",
        "READER_ENABLED",
        "WRITING_ENABLED",
        "WRITING_AI_ENABLED",
        "WRITING_EXPORT_ENABLED",
        "LLM_WRITING_MODEL",
        "DEEPAGENT_SUBAGENT_ENABLED",
        "SKILLS_ENABLED",
        "LONG_TERM_MEMORY_ENABLED",
        "ZENKB_ENABLED",
        "ZENKB_ALLOW_DEGRADED",
        "TTS_SERVICE",
        "TTS_BASE_URL",
        "STT_SERVICE",
    ]
)


async def is_bound_local_owner(session, user) -> bool:
    if not config.is_local:
        return False
    owner = await resolve_local_owner(session)
    return owner is not None and owner.id == user.id


async def require_local_owner(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
) -> User:
    if not config.is_local:
        raise HTTPException(404)
    if not await is_bound_local_owner(session, user):
        raise HTTPException(403, "local_owner_required")
    return user


@router.get("/system/capabilities")
async def capabilities(
    request: Request,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    editable = await is_bound_local_owner(session, user)
    return {
        "profile": "local" if config.is_local else "server",
        "version": request.app.version,
        "features": {
            "team_management": not config.is_local,
            "semantic_search": not config.is_local,
            "settings_editable": editable,
            "maintenance_actions": editable,
            "task_center": True,
        },
    }


def settings_view(editable, doc):
    groups = {g: {} for g in store.SETTINGS_GROUPS}
    fields = store.resolve_effective_settings(store.snapshot_env_baseline(), doc)
    for k, f in fields.items():
        group = groups[store.FIELD_GROUP[k]]
        if k in store.SECRET_FIELD_NAMES:
            group[k] = {"configured": f.configured}
            if editable:
                group[k].update(masked=f.masked, source=f.source)
        elif editable:
            group[k] = {"value": f.value, "source": f.source}
        elif k in _PUBLIC_FIELDS:
            group[k] = {"value": f.value}
    return {
        "profile": "local" if config.is_local else "server",
        "editable": editable,
        "revision": doc.revision,
        "updated_at": doc.updated_at,
        "warnings": doc.warnings if editable else [],
        "groups": groups,
    }


def current_document():
    if config.is_local:
        return store.read_local_settings_file(
            store.settings_file_path(), config.SECRET_KEY
        )
    return store.LocalSettingsDoc()


@router.get("/system/settings")
async def system_settings(
    response: Response,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    response.headers["Cache-Control"] = "no-store"
    return settings_view(await is_bound_local_owner(session, user), current_document())


@router.get("/system/runtime")
async def runtime(
    request: Request,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    import os

    result = {
        "profile": "local" if config.is_local else "server",
        "version": request.app.version,
        "desktop_mode": os.getenv("TY_DESKTOP_MODE", "").strip() == "1",
        "search_mode": "hybrid_pgvector",
        "features": {
            k: getattr(config, k) for k in _PUBLIC_FIELDS if k.endswith("_ENABLED")
        },
    }
    if config.is_local:
        import asyncio

        from app.bootstrap import current_settings
        from app.infrastructure.database.local_search import search_status
        from app.services.local_maintenance import runtime_details
        from app.services.local_tools import collect_optional_capabilities

        status = await search_status(session)
        result["search_mode"] = "fts" if status.mode == "fts" else "degraded"
        if await is_bound_local_owner(session, user):
            settings = current_settings()
            result.update(await asyncio.to_thread(runtime_details, settings))
            result["fts_index"] = {"mode": status.mode, "reason": status.reason}
            result["optional_capabilities"] = await asyncio.to_thread(
                collect_optional_capabilities, settings
            )
    return result

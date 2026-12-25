from fastapi import APIRouter

from .documents_routes import router as documents_router
from .editor_routes import router as editor_router
from .logs_routes import router as logs_router
from .new_chat_routes import router as new_chat_router
from .notes_routes import router as notes_router
from .podcasts_routes import router as podcasts_router
from .rbac_routes import router as rbac_router
from .reader_routes import router as reader_router
from .search_spaces_routes import router as search_spaces_router
from .system_routes import router as system_router
from .tasks_routes import router as tasks_router
from .translation_routes import router as translation_router
from .writing_ai_routes import router as writing_ai_router
from .writing_jobs_routes import router as writing_jobs_router
from .writing_routes import router as writing_router
from .zenkb_routes import router as zenkb_router

router = APIRouter()

router.include_router(search_spaces_router)
router.include_router(system_router)
router.include_router(tasks_router)
router.include_router(rbac_router)  # RBAC routes for roles, members, invites
router.include_router(editor_router)
router.include_router(documents_router)
router.include_router(notes_router)
router.include_router(new_chat_router)  # Chat with assistant-ui persistence
router.include_router(podcasts_router)  # Podcast task status and audio
router.include_router(logs_router)
router.include_router(zenkb_router)  # ZenKB status, citation verify, feedback proxy
router.include_router(reader_router)  # Reader library, blocks, progress, imports
router.include_router(
    translation_router
)  # Reader translation SSE, proofreading, glossary
router.include_router(writing_router)  # Book writing studio (v0.4.0 M1)
router.include_router(writing_jobs_router)  # Writing jobs + reports (v0.4.0 M3)
router.include_router(
    writing_ai_router
)  # Book writing AI: inline edit + outline (v0.4.0 M2)

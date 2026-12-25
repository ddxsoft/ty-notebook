from fastapi import APIRouter, Depends, Query

from app.db import get_async_session
from app.services.task_center_service import list_unified_tasks
from app.users import current_active_user

router = APIRouter(prefix="/tasks")


@router.get("")
async def list_tasks(
    search_space_id: int | None = None,
    domain: str | None = None,
    status: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    session=Depends(get_async_session),
    user=Depends(current_active_user),
):
    return await list_unified_tasks(
        session,
        user,
        search_space_id=search_space_id,
        domain=domain,
        status=status,
        limit=limit,
    )

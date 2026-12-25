import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, PositiveInt

from app.bootstrap import current_settings
from app.infrastructure.database.local import LocalDatabaseError
from app.infrastructure.database.search_index import (
    check_local_index,
    rebuild_local_index,
)
from app.routes.system_routes import require_local_owner
from app.services import local_maintenance as maintenance

router = APIRouter(
    prefix="/local/maintenance", dependencies=[Depends(require_local_owner)]
)


class IndexRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    space_id: PositiveInt | None = None


def _index(space_id, rebuild):
    settings = current_settings()
    if rebuild:
        return asyncio.run(
            rebuild_local_index(settings, space_id, guard=maintenance.maintenance_guard)
        )[0]
    return asyncio.run(check_local_index(settings, space_id))[0]


async def _run(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except maintenance.MaintenanceBusyError:
        raise HTTPException(409, "有任务或维护操作正在进行，请稍后重试。") from None
    except (LocalDatabaseError, OSError):
        raise HTTPException(400, "无法完成维护，请检查空间与数据库状态。") from None


@router.get("/index-check")
async def index_check(space_id: int | None = Query(None, gt=0)):
    return await _run(_index, space_id, False)


@router.post("/index-rebuild")
async def index_rebuild(body: IndexRequest):
    return await _run(_index, body.space_id, True)


@router.post("/backups", status_code=201)
async def create_backup():
    return await _run(maintenance.create_online_backup, current_settings())


@router.get("/backups")
async def backups():
    return await _run(maintenance.list_backups, current_settings())


@router.post("/backups/{name}/verify")
async def verify(name: str):
    return await _run(maintenance.verify_backup, current_settings(), name)


@router.delete("/backups/{name}")
async def delete(name: str):
    return await _run(maintenance.delete_backup, current_settings(), name)

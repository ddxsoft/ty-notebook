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
from app.services import local_maintenance as maintenance, local_tools

router = APIRouter(
    prefix="/local/maintenance", dependencies=[Depends(require_local_owner)]
)


class IndexRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    space_id: PositiveInt | None = None


class FfmpegInstallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    download_url: str | None = None
    expected_sha256: str | None = None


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


@router.post("/tools/ffmpeg/install")
async def install_ffmpeg(body: FfmpegInstallRequest | None = None):
    req = body or FfmpegInstallRequest()
    try:
        return await asyncio.to_thread(
            local_tools.install_managed_ffmpeg,
            current_settings(),
            download_url=req.download_url,
            expected_sha256=req.expected_sha256,
        )
    except maintenance.MaintenanceBusyError as exc:
        raise HTTPException(409, str(exc) or "FFmpeg 正在安装中，请稍后重试。") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError as exc:
        raise HTTPException(400, f"FFmpeg 安装失败：{exc}") from None


@router.delete("/tools/ffmpeg")
async def remove_ffmpeg():
    try:
        return await asyncio.to_thread(
            local_tools.remove_managed_ffmpeg, current_settings()
        )
    except maintenance.MaintenanceBusyError as exc:
        raise HTTPException(409, str(exc) or "FFmpeg 正在操作中，请稍后重试。") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError as exc:
        raise HTTPException(400, f"卸载 FFmpeg 失败：{exc}") from None

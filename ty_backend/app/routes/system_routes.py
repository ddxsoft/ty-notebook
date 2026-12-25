from fastapi import APIRouter, Depends

from app.config import config
from app.users import current_active_user

router = APIRouter()


@router.get("/system/capabilities", dependencies=[Depends(current_active_user)])
async def capabilities():
    return {
        "profile": "local" if config.is_local else "server",
        "features": {
            "team_management": not config.is_local,
            "semantic_search": not config.is_local,
        },
    }

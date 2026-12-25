"""One-use Local launch tickets shared by launcher and API."""

import hashlib
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.bootstrap import current_settings
from app.config import config
from app.db import User, get_async_session
from app.infrastructure.tasks.namespace import runtime_task_namespace
from app.services.local_identity import bind_local_owner, resolve_local_owner
from app.users import fastapi_users, get_jwt_strategy

router = APIRouter()
optional_user = fastapi_users.current_user(active=True, optional=True)
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


@contextmanager
def _tickets():
    settings = current_settings()
    if not settings or not settings.is_local:
        raise RuntimeError("Local profile required")
    path = settings.database_path.with_suffix(".launch")
    path.touch(mode=0o600, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS ticket (digest TEXT, instance TEXT, expires REAL)"
        )
        yield conn


def clear_launch_ticket():
    with _tickets() as conn:
        conn.execute("DELETE FROM ticket")


def issue_launch_ticket(*, ttl: int = 60) -> str:
    ticket = secrets.token_urlsafe(32)
    with _tickets() as conn:
        conn.execute("DELETE FROM ticket")
        conn.execute(
            "INSERT INTO ticket VALUES (?, ?, ?)",
            (
                hashlib.sha256(ticket.encode()).hexdigest(),
                runtime_task_namespace().instance_id,
                time.time() + ttl,
            ),
        )
    return ticket


def consume_ticket(ticket: str) -> bool:
    with _tickets() as conn:
        return (
            conn.execute(
                "DELETE FROM ticket WHERE digest=? AND instance=? AND expires>?",
                (
                    hashlib.sha256(ticket.encode()).hexdigest(),
                    runtime_task_namespace().instance_id,
                    time.time(),
                ),
            ).rowcount
            == 1
        )


@router.post("/local/session/exchange")
async def exchange(
    request: Request,
    response: Response,
    user: User | None = Depends(optional_user),
    session: AsyncSession = Depends(get_async_session),
):
    origin = (config.NEXT_FRONTEND_URL or "").rstrip("/")
    api = urlsplit(config.BACKEND_URL or "")
    if (
        not request.client
        or request.client.host not in LOOPBACK
        or api.hostname not in LOOPBACK
        or urlsplit(origin).hostname not in LOOPBACK
        or request.headers.get("origin") != origin
        or request.headers.get("host") != api.netloc
        or any(
            k in request.headers
            for k in ("forwarded", "x-forwarded-for", "x-forwarded-host")
        )
        or request.url.query
    ):
        raise HTTPException(403, "invalid_launch_source")
    try:
        data = await request.json()
    except ValueError:
        data = None
    ticket = data.get("ticket") if isinstance(data, dict) else None
    if not isinstance(ticket, str) or not consume_ticket(ticket):
        raise HTTPException(
            401, "invalid_launch_ticket", headers={"Cache-Control": "no-store"}
        )
    owner = await resolve_local_owner(session)
    if owner is None:
        if not user or not await bind_local_owner(session, user):
            raise HTTPException(
                409,
                "owner_confirmation_required",
                headers={"Cache-Control": "no-store"},
            )
        owner = user
    response.headers["Cache-Control"] = "no-store"
    return {
        "access_token": await get_jwt_strategy().write_token(owner),
        "token_type": "bearer",
        "instance_id": runtime_task_namespace().instance_id,
        "user_id": str(owner.id),
    }

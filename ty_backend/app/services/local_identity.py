"""Local identity for a checked database pair."""

import secrets
from uuid import UUID

from fastapi_users.password import PasswordHelper
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SearchSpace, SearchSpaceMembership, User
from app.infrastructure.tasks.namespace import runtime_task_namespace


async def resolve_local_owner(session: AsyncSession) -> User | None:
    owner = await session.scalar(
        text("SELECT owner_user_id FROM local_instance WHERE instance_id=:instance"),
        {"instance": runtime_task_namespace().instance_id},
    )
    if not owner:
        return None
    return await session.scalar(
        select(User).where(User.id == UUID(owner), User.is_active.is_(True))
    )


async def bind_local_owner(session: AsyncSession, user: User) -> bool:
    if not user.is_active or not await session.scalar(
        select(SearchSpaceMembership.id).where(SearchSpaceMembership.user_id == user.id)
    ):
        return False
    result = await session.execute(
        text(
            "UPDATE local_instance SET owner_user_id=:owner "
            "WHERE instance_id=:instance AND owner_user_id IS NULL"
        ),
        {"owner": str(user.id), "instance": runtime_task_namespace().instance_id},
    )
    if result.rowcount != 1:
        return False
    await session.commit()
    return True


async def initialize_local_owner(
    session: AsyncSession, *, created: bool
) -> User | None:
    """Launcher passes created from init_local while holding the instance lock."""
    owner = await resolve_local_owner(session)
    if owner or not created or await session.scalar(select(User.id).limit(1)):
        return owner
    if (
        await session.scalar(text("SELECT owner_user_id FROM local_instance"))
        is not None
    ):
        return None
    from app.agents.new_chat.memory_store import guard_space_memory
    from app.routes.search_spaces_routes import create_default_roles_and_membership

    try:
        user = User(
            email="local@notebook.invalid",
            is_active=True,
            is_verified=True,
            is_superuser=False,
            hashed_password=PasswordHelper().hash(secrets.token_urlsafe(32)),
        )
        session.add(user)
        await session.flush()
        space = SearchSpace(name="我的工作空间", user_id=user.id)
        session.add(space)
        await session.flush()
        await guard_space_memory(space.id)
        await create_default_roles_and_membership(session, space.id, user.id)
        await session.flush()
        if not await bind_local_owner(session, user):
            raise RuntimeError("Local owner binding failed")
        return user
    except Exception:
        await session.rollback()
        raise

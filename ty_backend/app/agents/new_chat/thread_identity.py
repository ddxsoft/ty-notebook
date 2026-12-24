"""Trusted chat identity and per-process serialization."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import case, select, text, update

from app.agents.new_chat.checkpointer import bound_instance
from app.config import config
from app.db import NewChatThread, Permission, User
from app.utils.rbac import check_permission


class StaleThreadError(RuntimeError):
    pass


def saver_key(chat_id, instance_id, session_uuid):
    if instance_id is None and session_uuid is None:
        return str(chat_id)
    if not instance_id or not session_uuid:
        raise ValueError("incomplete local thread identity")
    return f"{UUID(str(instance_id))}:{UUID(str(session_uuid))}"


@dataclass(frozen=True)
class ThreadIdentity:
    chat_id: int
    search_space_id: int
    user_id: UUID
    instance_id: str | None
    session_uuid: UUID | None

    def __post_init__(self):
        if config.is_local and (not self.instance_id or not self.session_uuid):
            raise ValueError("missing local identity")
        saver_key(self.chat_id, self.instance_id, self.session_uuid)

    @property
    def saver_key(self):
        return saver_key(self.chat_id, self.instance_id, self.session_uuid)

    @classmethod
    def capture(cls, thread, user):
        return cls(
            thread.id,
            thread.search_space_id,
            user.id,
            bound_instance() if config.is_local else None,
            thread.session_uuid if config.is_local else None,
        )

    def predicates(self):
        filters = [
            NewChatThread.id == self.chat_id,
            NewChatThread.search_space_id == self.search_space_id,
        ]
        if self.instance_id:
            filters.extend(
                [
                    NewChatThread.session_uuid == self.session_uuid,
                    text(
                        "EXISTS (SELECT 1 FROM local_instance WHERE instance_id=:bound)"
                    ).bindparams(bound=self.instance_id),
                ]
            )
        return filters

    async def check_access(self, db, permission):
        user = await db.get(User, self.user_id)
        if not user or not user.is_active:
            raise PermissionError("inactive user")
        await check_permission(db, user, self.search_space_id, permission.value)

    async def claim(self, db, title, permission=Permission.CHATS_CREATE):
        await self.check_access(db, permission)
        values = {"updated_at": datetime.now(UTC)}
        if title:
            values["title"] = case(
                (NewChatThread.title == "New Chat", title[:100]),
                else_=NewChatThread.title,
            )
        result = await db.execute(
            update(NewChatThread)
            .where(*self.predicates())
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            raise StaleThreadError("thread changed before commit")

    async def authorize(self, db, permission=Permission.CHATS_CREATE):
        await self.check_access(db, permission)
        return (
            await db.execute(select(NewChatThread).where(*self.predicates()))
        ).scalar_one()


@dataclass
class Entry:
    lock: asyncio.Lock
    users: int = 0


_locks: dict[str, Entry] = {}


@asynccontextmanager
async def hold_thread(key: str):
    entry = _locks.setdefault(key, Entry(asyncio.Lock()))
    entry.users += 1
    try:
        async with entry.lock:
            yield
    finally:
        entry.users -= 1
        if not entry.users:
            del _locks[key]


_deleting_spaces = set()


@asynccontextmanager
async def hold_chat(identity):
    if identity.search_space_id in _deleting_spaces:
        raise RuntimeError("Space deletion in progress")
    async with hold_thread(identity.saver_key):
        if identity.search_space_id in _deleting_spaces:
            raise RuntimeError("Space deletion in progress")
        yield


@asynccontextmanager
async def deleting_space(space_id):
    if space_id in _deleting_spaces:
        raise RuntimeError("Space deletion in progress")
    _deleting_spaces.add(space_id)
    try:
        yield
    finally:
        _deleting_spaces.discard(space_id)


async def cleanup_thread(key):
    import logging

    from app.agents.new_chat.chat_deepagent import clear_agent_cache
    from app.agents.new_chat.checkpointer import get_checkpointer

    clear_agent_cache()
    try:
        saver = await get_checkpointer()
        await saver.adelete_thread(key)
        if await saver.aget_tuple({"configurable": {"thread_id": key}}):
            raise RuntimeError("Checkpoint still exists")
    except Exception:
        logging.getLogger(__name__).error(
            "Retry checkpoint removal for captured key %s", key
        )
        raise RuntimeError("Checkpoint cleanup failed") from None

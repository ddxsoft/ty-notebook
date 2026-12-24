import asyncio
import sys


def offline(event, args):
    if event == "socket.connect" and args[1][0] != "127.0.0.1":
        raise ConnectionRefusedError("offline test")


sys.addaudithook(offline)
from app.bootstrap import bootstrap

settings = bootstrap()
assert settings.is_local


async def seed():
    from app import db
    from app.agents.new_chat.thread_identity import ThreadIdentity

    async with db.async_session_maker() as session:
        user = db.User(
            email="owner@example.invalid",
            hashed_password="x",
            is_active=True,
            is_verified=True,
        )
        other = db.User(
            email="other@example.invalid",
            hashed_password="x",
            is_active=True,
            is_verified=True,
        )
        session.add_all([user, other])
        await session.flush()
        space = db.SearchSpace(name="A", user_id=user.id)
        session.add(space)
        await session.flush()
        session.add(
            db.SearchSpaceMembership(
                user_id=user.id, search_space_id=space.id, is_owner=True
            )
        )
        thread = db.NewChatThread(search_space_id=space.id)
        session.add(thread)
        await session.flush()
        identity = ThreadIdentity.capture(thread, user)
        await session.commit()
        return identity, other.id

def test_local_owner(probe):
    probe("""
from app import db
from app.services.local_identity import initialize_local_owner, resolve_local_owner, bind_local_owner
from sqlalchemy import select, func, text

async def main():
    async with db.async_session_maker() as s:
        user = await initialize_local_owner(s, created=True)
        assert user.is_active and not user.is_superuser
        assert (await initialize_local_owner(s, created=False)).id == user.id
        for model in (db.User, db.SearchSpace, db.SearchSpaceMembership):
            assert await s.scalar(select(func.count()).select_from(model)) == 1
        assert (await s.scalar(select(db.SearchSpaceMembership))).is_owner
        await s.execute(text("UPDATE local_instance SET owner_user_id=NULL"))
        await s.commit()
        assert await initialize_local_owner(s, created=False) is None
        assert await initialize_local_owner(s, created=True) is None
        assert await bind_local_owner(s, user)
        assert not await bind_local_owner(s, user)
        user.is_active = False
        await s.commit()
        assert await resolve_local_owner(s) is None
        assert await initialize_local_owner(s, created=True) is None

asyncio.run(main())
""")

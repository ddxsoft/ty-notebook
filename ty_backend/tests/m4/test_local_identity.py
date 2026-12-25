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


def test_local_exchange(probe):
    env = {
        "NEXT_FRONTEND_URL": "http://127.0.0.1:3000",
        "BACKEND_URL": "http://127.0.0.1:8000",
    }
    output = probe(
        """
import httpx
from app import db
from app.app import app
from app.services.local_identity import initialize_local_owner
from app.routes.local_session_routes import issue_launch_ticket

async def main():
    async with db.async_session_maker() as s:
        from fastapi_users.password import PasswordHelper
        from sqlalchemy import text
        owner = await initialize_local_owner(s, created=True)
        owner.hashed_password = PasswordHelper().hash("legacy-test")
        await s.execute(text("UPDATE local_instance SET owner_user_id=NULL"))
        await s.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000",headers={"Origin":"http://127.0.0.1:3000"}) as c:
        url = "/api/v1/local/session/exchange"
        assert (await c.get("/api/v1/system/capabilities")).status_code == 401
        assert (await c.get("/api/v1/searchspaces")).status_code == 401
        assert (await c.post(url,json={"ticket":issue_launch_ticket(ttl=-1)})).status_code == 401
        assert (await c.post(url,json={"ticket":issue_launch_ticket()})).status_code == 409
        login = await c.post("/auth/jwt/login", data={"username":owner.email,"password":"legacy-test"})
        c.headers["Authorization"] = "Bearer "+login.json()["access_token"]
        data = {"ticket":issue_launch_ticket()}
        for headers in ({"Origin":"http://evil.invalid"},{"Host":"evil.invalid"},{"X-Forwarded-For":"127.0.0.1"}):
            assert (await c.post(url,json=data,headers=headers)).status_code == 403
        responses = await asyncio.gather(c.post(url,json=data), c.post(url,json=data))
        assert sorted(r.status_code for r in responses) == [200,401], responses
        success = next(r for r in responses if r.status_code == 200)
        assert success.headers["cache-control"] == "no-store"
        token = success.json()["access_token"]
        c.headers["Authorization"] = "Bearer "+token
        assert (await c.get("/api/v1/searchspaces")).status_code == 200
        assert (await c.get("/api/v1/system/capabilities")).json() == {
            "profile":"local","features":{"team_management":False,"semantic_search":False,"task_center":True,"settings_editable":True,"maintenance_actions":True},"version":app.version}
        print("CREDENTIAL", token, issue_launch_ticket())
asyncio.run(main())
""",
        **env,
    )
    token, ticket = output.split("CREDENTIAL ")[1].splitlines()[0].split()
    probe(
        """
import os
from app.users import get_jwt_strategy
from app.routes.local_session_routes import consume_ticket
class Manager:
    def parse_id(self, value):
        raise AssertionError("foreign JWT accepted")
assert asyncio.run(get_jwt_strategy().read_token(os.environ["TOKEN"], Manager())) is None
assert not consume_ticket(os.environ["TICKET"])
""",
        new_pair=True,
        TOKEN=token,
        TICKET=ticket,
        **env,
    )


def test_server_excludes_launch(sandbox, tmp_path):
    import subprocess
    import sys

    from tests.m1.test_local import _env

    subprocess.run(
        [
            sys.executable,
            "-s",
            "-c",
            """
import asyncio, httpx
from app.bootstrap import bootstrap
bootstrap()
from types import SimpleNamespace
from chonkie import AutoEmbeddings
AutoEmbeddings.get_embeddings = lambda *a, **kw: SimpleNamespace(dimension=384)
from app.app import app
async def main():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        assert (await c.post("/api/v1/local/session/exchange")).status_code == 404
        from app.users import current_active_user
        app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(is_active=True)
        assert (await c.get("/api/v1/system/capabilities")).json() == {
            "profile":"server","features":{"team_management":True,"semantic_search":True,"task_center":True,"settings_editable":False,"maintenance_actions":False},"version":app.version}
        assert (await c.put("/api/v1/local/settings",json={})).status_code==404
        assert (await c.post("/api/v1/local/settings/test",json={})).status_code==404
        view = await c.get("/api/v1/system/settings")
        assert view.status_code==200 and not view.json()["editable"]
        assert all(k not in view.text for k in ("BASE_URL","DEEPL_API_URL","ZENKB_COLLECTION_IDS","masked"))
asyncio.run(main())
""",
        ],
        cwd=sandbox,
        env=_env(
            tmp_path,
            extra={
                "APP_PROFILE": "server",
                "DATABASE_URL": "postgresql+asyncpg://test:test@127.0.0.1:1/test",
            },
        ),
        check=True,
        timeout=90,
    )

def test_settings_permissions(probe):
    probe(
        """import httpx
from types import SimpleNamespace
from uuid import uuid4
from app import db
from app.app import app
from app.users import current_active_user
from app.services.local_identity import initialize_local_owner
from app.infrastructure import local_settings as s

async def main():
    async with db.async_session_maker() as session:
        owner=await initialize_local_owner(session,created=True)
    app.dependency_overrides[current_active_user]=lambda:owner
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1/api/v1/") as c:

        for editable in (True,False):
            caps=(await c.get("system/capabilities")).json()
            assert caps["version"]==app.version
            assert caps["features"]["settings_editable"]==caps["features"]["maintenance_actions"]==editable
            assert caps["features"]["task_center"]
            r=await c.get("system/settings")
            assert r.status_code==200 and "sk-private1234" not in r.text
            assert r.json()["editable"]==editable
            key=r.json()["groups"]["llm"]["LLM_API_KEY"]
            if editable:
                assert key["masked"]=="sk-****1234"
                assert "LLM_BASE_URL" in r.text
            else:
                assert key=={"configured":True}
                assert all(k not in r.text for k in ("BASE_URL","DEEPL_API_URL","ZENKB_COLLECTION_IDS","masked"))
            app.dependency_overrides[current_active_user]=lambda:SimpleNamespace(id=uuid4(),is_active=True,is_superuser=True)
asyncio.run(main())
""",
        LLM_API_KEY="sk-private1234",
    )

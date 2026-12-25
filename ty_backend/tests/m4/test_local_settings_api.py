def test_local_write_and_draft_probe(probe):
    output = probe(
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

        import respx, logging, io
        logs=io.StringIO()
        logging.getLogger().addHandler(logging.StreamHandler(logs))
        logging.getLogger().setLevel(logging.INFO)
        from app.config import config
        path=s.settings_file_path()
        url="local/settings"
        secret="draft-private-9876"
        for k,v in [("DATABASE_URL","bad"),("APP_PROFILE","server"),("LLM_TEMPERATURE",3),("TRANSLATION_MAX_CONCURRENCY",11),("LLM_BASE_URL","file:///x"),("ZENKB_BASE_URL","http://example.org")]:
            r=await c.put(url,json={"values":{k:v},"secrets":{"LLM_API_KEY":secret}})
            assert r.status_code==422 and secret not in r.text,r.status_code
        assert not path.exists()
        with respx.mock(assert_all_called=True) as mock:
            for target,values,key,endpoint in [
                ("llm",{"LLM_PROVIDER":"openai_compatible","LLM_BASE_URL":"https://example.org/v1"},"LLM_API_KEY","/v1/models"),
                ("llm",{"LLM_PROVIDER":"anthropic","ANTHROPIC_BASE_URL":"https://example.org"},"ANTHROPIC_API_KEY","/v1/models"),
                ("translation",{"TRANSLATION_PROVIDER":"deepl","DEEPL_API_URL":"https://example.org"},"DEEPL_API_KEY","/v2/usage"),
                ("translation",{"TRANSLATION_PROVIDER":"openai_compatible","TRANSLATION_BASE_URL":"https://example.org"},"TRANSLATION_API_KEY","/models"),
                ("writing",{"LLM_WRITING_MODEL":"draft","WRITING_BASE_URL":"https://example.org"},"WRITING_API_KEY","/models"),
                ("zenkb",{"ZENKB_BASE_URL":"https://example.org"},"ZENKB_API_TOKEN","/api/v1/consumer/capabilities")]:
                route=mock.get("https://example.org"+endpoint)
                route.side_effect=[httpx.Response(200,json={"contract_version":"3.2","data":[]}),httpx.Response(401,text=secret),httpx.ReadTimeout(secret)]
                for ok in (True,False,False):
                    r=await c.post(url+"/test",json={"target":target,"draft_values":values,"draft_secrets":{key:secret}})
                    assert r.status_code==200 and r.json()["ok"]==ok and secret not in r.text,r.status_code
                    assert secret in str(route.calls.last.request.headers.raw)
                    assert not path.exists()
            fallback=mock.get("https://main.example.org/v1/models").respond(200,json={"data":[]})
            r=await c.post(url+"/test",json={"target":"translation","draft_values":{"LLM_BASE_URL":"https://main.example.org/v1","TRANSLATION_PROVIDER":"openai_compatible"},"draft_unset":["TRANSLATION_BASE_URL"]})
            assert r.status_code==200 and r.json()["ok"] and fallback.called and not path.exists()
            mock.get("https://example.org/api/v1/consumer/capabilities").respond(404)
            mock.get("https://example.org/api/v1/capabilities").respond(200,json={"contract_version":"3.2"})
            r=await c.post(url+"/test",json={"target":"zenkb","draft_values":{"ZENKB_BASE_URL":"https://example.org"}})
            assert r.json()["model_or_version"]=="3.2" and not path.exists()
        r=await c.put(url,json={"values":{"LLM_MODEL":"updated"},"secrets":{"LLM_API_KEY":secret}})
        assert r.status_code==200 and r.json()["revision"]==1 and config.LLM_MODEL=="updated"
        assert secret not in r.text and secret not in path.read_text()
        assert (await c.get("system/settings")).json()==r.json()
        app.dependency_overrides[current_active_user]=lambda:SimpleNamespace(id=uuid4(),is_active=True)
        assert (await c.put(url,json={})).status_code==403
        assert (await c.post(url+"/test",json={"target":"llm"})).status_code==403
        assert secret not in logs.getvalue()
asyncio.run(main())
""",
        TRANSLATION_BASE_URL="https://old.example.org",
    )
    assert "draft-private-9876" not in output

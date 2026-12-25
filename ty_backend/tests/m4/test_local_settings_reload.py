def test_reload_and_runner(probe):
    probe(
        """
from unittest.mock import patch
import subprocess, sys
import os
from app.config import config
from app.infrastructure import local_settings as s
from app.services import llm_service as llm
from app.infrastructure.tasks import local_runner
async def main():
    path=s.settings_file_path()
    def save(**values):
        s.write_local_settings_patch(path,config.SECRET_KEY,values=values)
    save(LLM_PROVIDER="openai_compatible",LLM_MODEL="first")
    s.reload_local_settings_sync()
    assert not llm._use_anthropic()
    with patch.object(llm,"ChatOpenAI") as ctor:
        await llm.get_agent_llm()
        assert ctor.call_args.kwargs["model"]=="first"
    s.write_local_settings_patch(path,config.SECRET_KEY,values={"LLM_PROVIDER":"anthropic","ZENKB_ENABLED":True,"LONG_TERM_MEMORY_ENABLED":True},secrets={"ANTHROPIC_API_KEY":"changed"})
    with patch("app.agents.new_chat.chat_deepagent.clear_agent_cache") as clear, patch("app.services.zenkb_client.close_zenkb_client") as close, patch("app.services.zenkb_client.init_zenkb_client") as init, patch("app.agents.new_chat.memory_store.setup_memory_store_tables") as setup, patch("app.agents.new_chat.memory_store.close_memory_store") as stop:
        await s.reload_local_settings_async()
        clear.assert_called_once()
        close.assert_awaited_once()
        init.assert_awaited_once()
        setup.assert_awaited_once()
        with patch.object(llm,"ChatAnthropic") as ctor:
            await llm.get_agent_llm()
            assert ctor.call_args.kwargs["api_key"]=="changed"
            assert os.environ["ANTHROPIC_API_KEY"]=="old"
        # Simulate the API publishing a new revision while the runner stays alive.
        subprocess.run([sys.executable, "-s", "-c", '''
from app.config import config
from app.infrastructure import local_settings as s
s.write_local_settings_patch(s.settings_file_path(), config.SECRET_KEY,
    values={"LLM_MODEL":"next","LONG_TERM_MEMORY_ENABLED":False})
'''], check=True, timeout=60)
        async def handler():
            assert config.LLM_MODEL==config.LLM_SUMMARY_MODEL=="next"
            return True
        with patch("app.services.reader_handler._parse_reader_item_async",handler):
            assert await local_runner.execute("parse_reader_item_task",[],{},"id")
        stop.assert_awaited_once()
        assert not await s.sync_local_settings_if_changed()
asyncio.run(main())
""",
        ANTHROPIC_API_KEY="old",
        ANTHROPIC_MODEL="claude",
        LLM_API_KEY="test",
        LLM_SUMMARY_MODEL="",
    )

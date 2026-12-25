import asyncio
import json
import os
from unittest.mock import patch

import httpx
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import HumanMessage
from seed_data import seed
from sqlalchemy import select

from app import db
from app.agents.new_chat.checkpointer import get_checkpointer
from app.agents.new_chat.memory_store import get_memory_store
from app.agents.new_chat.thread_identity import ThreadIdentity
from app.app import app
from app.bootstrap import bootstrap
from app.users import get_jwt_strategy

settings = bootstrap()


class RecallModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, **kwargs):
        questions = [m.content for m in messages if isinstance(m, HumanMessage)]
        if os.environ["TURN"] == "2" and questions[-1] != "commit failure":
            assert questions == ["记住代号青竹", "代号是什么"], questions
        return super()._generate(messages, **kwargs)


async def run_turn():
    first = os.environ["TURN"] == "1"
    async with app.router.lifespan_context(app):
        if first:
            await seed()
        async with db.async_session_maker() as session:
            user = await session.scalar(
                select(db.User).where(db.User.email == "owner@example.invalid")
            )
            other = await session.scalar(
                select(db.User).where(db.User.email == "other@example.invalid")
            )
            thread = await session.scalar(select(db.NewChatThread))
            identity = ThreadIdentity.capture(thread, user)
        saver = await get_checkpointer()
        store = await get_memory_store()
        if not settings.is_local:
            assert identity.saver_key == str(thread.id)
            assert type(saver).__name__ == "AsyncPostgresSaver"
            assert bool(store) == (not first)
        cfg = {"configurable": {"thread_id": identity.saver_key}}
        assert bool(await saver.aget_tuple(cfg)) == (not first)

        async def headers(who):
            return {
                "Authorization": "Bearer " + await get_jwt_strategy().write_token(who)
            }

        model = RecallModel(messages=iter(["已记住" if first else "青竹"]))
        payload = {
            "chat_id": thread.id,
            "search_space_id": 999,
            "user_query": "记住代号青竹" if first else "代号是什么",
        }
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1/"
        ) as client:
            denied = await client.post(
                "new_chat", json=payload, headers=await headers(other)
            )
            assert denied.status_code == 403, denied.text
            assert bool(await saver.aget_tuple(cfg)) == (not first)
            with (
                patch(
                    "app.tasks.chat.stream_new_chat.get_agent_llm", return_value=model
                ),
                patch(
                    "app.tasks.chat.stream_new_chat.get_research_llm", return_value=None
                ),
            ):
                async with client.stream(
                    "POST", "new_chat", json=payload, headers=await headers(user)
                ) as response:
                    lines = [line async for line in response.aiter_lines() if line]
                    assert response.status_code == 200, lines
                    assert lines[-1] == "data: [DONE]", lines
                    events = [json.loads(line[6:])["type"] for line in lines[:-1]]
                    assert events.count("finish") == 1 and "error" not in events, lines
                    print("SSE", events)
            r = await client.get(f"threads/{thread.id}", headers=await headers(user))
            assert r.status_code == 200 and "_ty_turn" not in r.text, r.text
            expected = ["记住代号青竹", "已记住", "代号是什么", "青竹"]
            assert [m["content"] for m in r.json()["messages"]] == expected[
                : 2 if first else 4
            ], r.text
            for suffix in ("/full", "/messages"):
                page = await client.get(
                    f"threads/{thread.id}{suffix}", headers=await headers(user)
                )
                assert page.status_code == 200 and "_ty_turn" not in page.text, (
                    page.text
                )
            forged = await client.post(
                f"threads/{thread.id}/messages",
                headers=await headers(user),
                json={"role": "assistant", "content": {"text": "x", "_ty_turn": {}}},
            )
            assert forged.status_code == 400
            if not first:
                from langgraph.graph import START, MessagesState, StateGraph

                from app.agents.new_chat.thread_identity import _locks
                from app.agents.new_chat.turn_recovery import reconcile_turn
                from app.tasks.chat.stream_new_chat import stream_new_chat

                blocked = asyncio.Event()

                async def wait_for_cancel(*args):
                    blocked.set()
                    await asyncio.Event().wait()

                with patch(
                    "app.tasks.chat.stream_new_chat.get_agent_llm",
                    side_effect=wait_for_cancel,
                ):
                    stream = stream_new_chat(identity=identity, user_query="cancel")
                    task = asyncio.create_task(anext(stream))
                    await asyncio.wait_for(blocked.wait(), 5)
                    task.cancel()
                    assert isinstance(
                        (await asyncio.gather(task, return_exceptions=True))[0],
                        asyncio.CancelledError,
                    )
                    assert not _locks
                async with db.async_session_maker() as session:
                    old = db.NewChatThread(search_space_id=identity.search_space_id)
                    session.add(old)
                    await session.flush()
                    legacy = ThreadIdentity.capture(old, user)
                    for role, value in [
                        (db.NewChatMessageRole.USER, "legacy"),
                        (db.NewChatMessageRole.ASSISTANT, "response"),
                    ]:
                        session.add(
                            db.NewChatMessage(
                                thread_id=old.id, role=role, content=value
                            )
                        )
                    await session.commit()
                builder = StateGraph(MessagesState)
                builder.add_node("noop", lambda state: {})
                builder.add_edge(START, "noop")
                restored = await reconcile_turn(
                    legacy, builder.compile(checkpointer=saver)
                )
                assert [message.content for message in restored] == [
                    "legacy",
                    "response",
                ]
                with (
                    patch(
                        "app.tasks.chat.stream_new_chat.get_agent_llm",
                        return_value=RecallModel(messages=iter(["fail"])),
                    ),
                    patch(
                        "app.tasks.chat.stream_new_chat.get_research_llm",
                        return_value=None,
                    ),
                    patch.object(
                        db.AsyncSession,
                        "commit",
                        side_effect=RuntimeError("private-marker"),
                    ) as failed_commit,
                ):
                    failed = await client.post(
                        "new_chat",
                        json=payload | {"user_query": "commit failure"},
                        headers=await headers(user),
                    )
                    failed_commit.assert_awaited_once()
                    assert "private-marker" not in failed.text
                    frames = [
                        json.loads(line[6:])["type"]
                        for line in failed.text.splitlines()
                        if line.startswith("data: {")
                    ]
                    assert (
                        "error" in frames
                        and "finish" not in frames
                        and "[DONE]" in failed.text
                    )
                after = await client.get(
                    f"threads/{thread.id}", headers=await headers(user)
                )
                assert after.json() == r.json()
                rich = [{"type": "text", "text": "manual"}]
                appended = await client.post(
                    f"threads/{legacy.chat_id}/messages",
                    headers=await headers(user),
                    json={"role": "user", "content": rich},
                )
                assert (
                    appended.status_code == 200 and appended.json()["content"] == rich
                ), appended.text
                import pytest

                from app.agents.new_chat.turn_recovery import HistoryConflict

                with pytest.raises(HistoryConflict):
                    await reconcile_turn(legacy, builder.compile(checkpointer=saver))
    if not settings.is_local:
        assert saver.conn.closed
        if store:
            assert store.conn.closed


asyncio.run(run_turn())

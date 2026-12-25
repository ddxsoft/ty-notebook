"""Compare root checkpoints with committed turns. Never resume pending tools."""

from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from sqlalchemy import select

from app.agents.new_chat.thread_identity import ThreadIdentity
from app.db import NewChatMessage, NewChatMessageRole, async_session_maker


class HistoryConflict(RuntimeError):  # noqa: N818 - existing exception API
    pass


def public_content(value):
    if not isinstance(value, dict) or "_ty_turn" not in value:
        return value
    data = dict(value)
    marker = data.pop("_ty_turn")
    if isinstance(marker, dict) and marker.get("shape") == "string":
        return data.get("text", "")
    return data


def _text(value):
    if isinstance(value, dict):
        value = value.get("text")
    if isinstance(value, list):
        value = "\n".join(
            p["text"]
            for p in value
            if isinstance(p, dict)
            and p.get("type") == "text"
            and isinstance(p.get("text"), str)
        )
    if not isinstance(value, str) or not value.strip():
        raise HistoryConflict("Start a new conversation")
    return value


def _config(identity):
    return {"configurable": {"thread_id": identity.saver_key, "checkpoint_ns": ""}}


async def completed_checkpoint(identity, graph, turn_id):
    cfg = _config(identity)
    root = await graph.checkpointer.aget_tuple(cfg)
    if not root or not turn_id or root.metadata.get("turn_id") != turn_id:
        raise HistoryConflict("Unverified checkpoint")
    state = await graph.aget_state(cfg)
    cid = root.checkpoint["id"]
    if (
        state.next
        or state.tasks
        or state.interrupts
        or (state.metadata or {}).get("turn_id") != turn_id
        or state.config["configurable"].get("checkpoint_id") != cid
    ):
        raise HistoryConflict("Incomplete graph execution")
    return cid


async def reconcile_turn(identity: ThreadIdentity, graph: Any) -> list[BaseMessage]:
    async with async_session_maker() as db:
        await identity.authorize(db)
        rows = (
            await db.scalars(
                select(NewChatMessage)
                .where(NewChatMessage.thread_id == identity.chat_id)
                .order_by(NewChatMessage.id)
            )
        ).all()
    cfg = _config(identity)
    saver = graph.checkpointer
    root = await saver.aget_tuple(cfg)
    if not rows and not root:
        return []
    if len(rows) % 2 or any(
        row.role
        != (NewChatMessageRole.USER if i % 2 == 0 else NewChatMessageRole.ASSISTANT)
        for i, row in enumerate(rows)
    ):
        raise HistoryConflict("Start a new conversation")
    last = rows[-1].content if rows else None
    marker = last.get("_ty_turn") if isinstance(last, dict) else None
    if root and isinstance(marker, dict):
        try:
            if await completed_checkpoint(
                identity, graph, marker.get("turn_id")
            ) == marker.get("checkpoint_id"):
                return []
        except HistoryConflict:
            pass
    if root and not rows and not root.metadata.get("turn_id"):
        raise HistoryConflict("Start a new conversation")
    history = [
        (HumanMessage if i % 2 == 0 else AIMessage)(content=_text(row.content))
        for i, row in enumerate(rows)
    ]
    if root:
        await saver.adelete_thread(identity.saver_key)
        if await saver.aget_tuple(cfg):
            raise HistoryConflict("Checkpoint cleanup failed")
    return history

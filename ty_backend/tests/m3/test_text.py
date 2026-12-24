"""T1: Local text selection and chunking must never enter a model path."""

PROBE_CODE = r"""
import asyncio
from types import SimpleNamespace

from sqlalchemy import select, text

from app.config import config
from app.utils import document_converters
from app.services import llm_service


class ForbiddenModelAccess:
    def __init__(self, name):
        object.__setattr__(self, "_name", name)

    def __getattr__(self, attr):
        raise AssertionError(f"model entry {self._name}.{attr} was accessed")

    def __getitem__(self, key):
        raise AssertionError(f"model entry {self._name}[{key}] was accessed")

    def __call__(self, *args, **kwargs):
        raise AssertionError(f"model entry {self._name} was called")


def forbidden(*args, **kwargs):
    raise AssertionError("model factory or summary LLM entry was called")


assert config.EMBEDDING_MODEL is None
config._embedding_model_instance = ForbiddenModelAccess("embedding")
config._reranker_instance = ForbiddenModelAccess("reranker")
config._chunkers = ForbiddenModelAccess("chunkers")
import app.config.models as model_factories

model_factories.build_embedding_model = forbidden
model_factories.build_chunkers = forbidden
model_factories.build_reranker = forbidden
llm_service.get_document_summary_llm = forbidden

# Missing pure-text interface is the intended RED failure before T1.
from app.services.local_document_text import projection_text, split_text

from app import db
from seed_data import seed


async def exercise():
    samples = [
        "古琴谱与中医：" + "琴声入脉，药香入墨。" * 38,
        "English paragraphs stay searchable. " * 20,
        "def search(query):\n    return query.strip()\n\n# 代码块与尾注 " * 18,
        "甲" * 1300,
        "- 外层条目\n  - 内层条目之一\n    - 最深层\n  - 内层条目之二\n\n结尾只在末段出现",
        "",
        "前".join(["段"] * 45) + "末段独有词",
    ]
    for sample in samples:
        parts = split_text(sample)
        assert "".join(parts) == sample
        assert all(len(part) <= 512 for part in parts)
        if sample:
            assert parts and max(map(len, parts)) <= 512
        else:
            assert parts == []

    # Prefer paragraph, then newline, then hard cut; separators stay in the text.
    boundary = "甲" * 100 + "\n\n" + "乙" * 100 + "\n" + "丙" * 500
    assert split_text(boundary, limit=240) == [
        "甲" * 100 + "\n\n",
        "乙" * 100 + "\n",
        "丙" * 240,
        "丙" * 240,
        "丙" * 20,
    ]
    assert split_text("a" * 10 + "\n" + "b" * 10, limit=12) == [
        "a" * 10 + "\n",
        "b" * 10,
    ]

    chunks = await document_converters.create_document_chunks(samples[0])
    assert chunks and all(chunk.embedding is None for chunk in chunks)
    assert "".join(chunk.content for chunk in chunks) == samples[0]
    assert max(len(chunk.content) for chunk in chunks) <= 512
    assert await document_converters.create_document_chunks("") == []

    excerpt, embedding = await document_converters.generate_document_summary(
        samples[0], ForbiddenModelAccess("summary-llm"), {"title": "ignored"}
    )
    assert embedding is None
    assert excerpt == samples[0][:512]

    from app.agents.new_chat.checkpointer import (
        close_checkpointer,
        setup_checkpointer_tables,
    )

    await setup_checkpointer_tables()
    try:
        identity, _ = await seed()
    finally:
        await close_checkpointer()
    async with db.async_session_maker() as session:
        doc = db.Document(
            search_space_id=identity.search_space_id,
            title="古琴谱与中医",
            document_type=db.DocumentType.NOTE,
            content="摘要只用于展示",
            content_hash="m3-t1-body",
            blocknote_document=[],
            embedding=None,
            chunks=chunks,
        )
        session.add(doc)
        await session.flush()
        # Explicit empty editor content wins over non-empty chunks and content.
        assert await projection_text(doc, chunks) == ""
        raw = (
            await session.execute(
                text("SELECT embedding IS NULL, (SELECT COUNT(*) FROM chunks WHERE document_id=:id AND embedding IS NULL) FROM documents WHERE id=:id"),
                {"id": doc.id},
            )
        ).one()
        assert tuple(raw) == (1, len(chunks))
        await session.commit()

    # Only persisted chunks are used for an import without editor-authored content.
    async with db.async_session_maker() as session:
        imported = db.Document(
            search_space_id=identity.search_space_id,
            title="导入文件",
            document_type=db.DocumentType.FILE,
            document_metadata={"FILE_NAME": "导入.md"},
            content="截断摘要，不应优先",
            content_hash="m3-t1-import",
            blocknote_document=[],
            embedding=None,
        )
        session.add(imported)
        await session.flush()
        for part in ["首块，", "中段，\n\n", "尾段古琴谱"]:
            session.add(
                db.Chunk(document_id=imported.id, content=part, embedding=None)
            )
        await session.flush()
        persisted = list(
            (
                await session.scalars(
                    select(db.Chunk)
                    .where(db.Chunk.document_id == imported.id)
                    .order_by(db.Chunk.id)
                )
            ).all()
        )
        assert await projection_text(imported, list(reversed(persisted))) == "".join(
            chunk.content for chunk in persisted
        )
        assert "尾段古琴谱" in await projection_text(imported, persisted)
        assert await projection_text(imported, []) == "截断摘要，不应优先"

        # Auto-generated/editor markers separate an import copy from a deliberate clear.
        imported.document_metadata = {
            **(imported.document_metadata or {}),
            "_local_content_source": "editor",
        }
        assert await projection_text(imported, persisted) == ""
        imported.blocknote_document = [
            {"type": "paragraph", "content": [{"type": "text", "text": "新琴曲"}], "children": []}
        ]
        assert "新琴曲" in await projection_text(imported, persisted)
        await session.rollback()


asyncio.run(exercise())
"""


def test_no_model_and_complete_body(probe):
    output = probe(PROBE_CODE)
    assert "Traceback" not in output

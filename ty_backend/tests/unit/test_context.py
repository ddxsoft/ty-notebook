"""Unit tests for TaiyiContext and CitationRegistry."""

from dataclasses import is_dataclass

from app.agents.new_chat.context import (
    CitationEntry,
    CitationRegistry,
    TaiyiContext,
    TaiyiContextSchema,
)


def test_taiyi_context_is_dataclass_with_defaults():
    assert is_dataclass(TaiyiContext)
    assert TaiyiContextSchema is TaiyiContext

    sentinel_maker = object()
    ctx = TaiyiContext(
        search_space_id=7,
        user_id="user-abc",
        thread_id="42",
        session_maker=sentinel_maker,
    )
    assert ctx.search_space_id == 7
    assert ctx.user_id == "user-abc"
    assert ctx.thread_id == "42"
    assert ctx.session_maker is sentinel_maker
    assert ctx.zenkb_client is None
    assert ctx.zenkb_allowed_collections == ()
    assert ctx.zenkb_enabled_for_space is False
    assert isinstance(ctx.citation_registry, CitationRegistry)


def test_citation_registry_allocates_deterministic_keys_and_deduplicates():
    registry = CitationRegistry()

    entry_1 = CitationEntry(
        source="zenkb",
        chunk_id="chunk-uuid-1",
        document_id="doc-uuid-1",
        revision_id="rev-uuid-1",
        collection_id="col-uuid-1",
        title="Spec.pdf",
        reference="signed-ref-1",
        locator={"page_start": 3, "page_end": 3},
        request_id="req-1",
        ranking_method="model_rerank",
        score=0.92,
    )
    entry_2 = CitationEntry(
        source="zenkb",
        chunk_id="chunk-uuid-2",
        document_id="doc-uuid-1",
        revision_id="rev-uuid-1",
        collection_id="col-uuid-1",
        title="Spec.pdf",
        reference="signed-ref-2",
    )

    key_1 = registry.register(entry_1)
    key_1_dup = registry.register(entry_1)
    key_2 = registry.register(entry_2)

    assert key_1 == "zk-1"
    assert key_1_dup == "zk-1"
    assert key_2 == "zk-2"
    assert registry.get("zk-1") == entry_1
    assert registry.get("zk-missing") is None

    serialized = registry.to_dict()
    assert set(serialized.keys()) == {"zk-1", "zk-2"}
    assert serialized["zk-1"]["reference"] == "signed-ref-1"
    assert serialized["zk-1"]["locator"] == {"page_start": 3, "page_end": 3}

"""
Runtime context and per-turn citation registry for Taiyi agents.

LangGraph 1.x separates mutable persisted graph state from immutable
run-scoped dependencies (`context_schema`). `TaiyiContext` carries
per-request dependencies (DB session factory, space/user identity,
ZenKB runtime handles, and per-turn citation mappings) without
serializing them into checkpoints.
"""

from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


@dataclass(frozen=True, slots=True)
class CitationEntry:
    """Metadata bound to a short citation handle (e.g. `zk-1`)."""

    source: str
    chunk_id: str
    document_id: str
    title: str
    revision_id: str | None = None
    collection_id: str | None = None
    reference: str | None = None
    locator: dict[str, Any] | None = None
    request_id: str | None = None
    ranking_method: str | None = None
    score: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CitationRegistry:
    """Per-request registry mapping short handles (`zk-1`, `rd-1`) to full citation metadata."""

    def __init__(self, prefix: str = "zk") -> None:
        self._prefix = prefix
        self._entries: dict[str, CitationEntry] = {}
        self._dedupe: dict[tuple[str, str], str] = {}
        self._counters: dict[str, int] = {}

    def register(self, entry: CitationEntry, *, prefix: str | None = None) -> str:
        identity = (entry.source, entry.chunk_id)
        existing = self._dedupe.get(identity)
        if existing is not None:
            return existing

        resolved_prefix = (prefix or self._prefix).strip() or self._prefix
        next_num = self._counters.get(resolved_prefix, 0) + 1
        self._counters[resolved_prefix] = next_num
        key = f"{resolved_prefix}-{next_num}"
        self._entries[key] = entry
        self._dedupe[identity] = key
        return key

    def get(self, key: str) -> CitationEntry | None:
        return self._entries.get(key)

    def to_dict(self) -> dict[str, dict[str, Any]]:
        return {key: entry.to_dict() for key, entry in self._entries.items()}

    def __len__(self) -> int:
        return len(self._entries)


@dataclass(slots=True)
class TaiyiContext:
    """Run-scoped context injected via LangGraph `context=`."""

    search_space_id: int
    user_id: str
    thread_id: str
    session_maker: async_sessionmaker[AsyncSession] | Any
    zenkb_client: Any = None
    zenkb_allowed_collections: tuple[str, ...] = ()
    zenkb_enabled_for_space: bool = False
    zenkb_collection_catalog: tuple[tuple[str, str], ...] = ()
    citation_registry: CitationRegistry = field(default_factory=CitationRegistry)
    # v0.4.0 book writing: book/chapter bound to this run, plus assembled context.
    book_id: int | None = None
    chapter_id: int | None = None
    writing_mode: bool = False
    writing_context_prompt: str = ""


# Backwards-compatible alias for existing imports
TaiyiContextSchema = TaiyiContext

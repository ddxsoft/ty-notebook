"""Pydantic v2 schemas for the v0.4.0 book writing studio (M1)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.services.writing.templates import get_book_template

BookType = Literal["nonfiction", "technical", "academic", "fiction"]
BookStatus = Literal["planning", "drafting", "revising", "completed", "archived"]
ChapterNodeKind = Literal["frontmatter", "part", "chapter", "section", "appendix"]
ChapterStatus = Literal["idea", "outlined", "drafting", "reviewing", "final"]
SnapshotTrigger = Literal[
    "manual", "autosave", "ai_pre_apply", "pre_rollback", "export"
]
EntityType = Literal[
    "glossary",
    "concept",
    "argument",
    "case",
    "figure_formula",
    "character",
    "world_rule",
    "location",
    "faction",
    "timeline",
]
SourceType = Literal[
    "local_document",
    "local_note",
    "zenkb_chunk",
    "reader_block",
    "reader_annotation",
    "chat_synthesis",
    "manual_snippet",
]
SourceUsageRole = Literal["evidence", "quote", "background", "counterpoint"]
ProposalStatus = Literal["pending", "approved", "rejected"]
ProposalType = Literal[
    "entity_create",
    "entity_update",
    "summary_update",
    "chapter_patch",
    "outline_update",
]


class StyleGuideUpdate(BaseModel):
    """Partial style-guide override; unknown keys stay forward-compatible."""

    model_config = ConfigDict(extra="allow")

    pov: str | None = None
    tone: str | None = None
    tense: str | None = None
    citation_style: str | None = None
    formatting_rules: list[str] | None = None
    forbidden_phrases: list[str] | None = None
    sample_prose: str | None = None
    custom_instructions: str | None = None
    enabled_entity_types: list[EntityType] | None = None


class WritingStatusResponse(BaseModel):
    """Degraded-state friendly status, readable even when writing is disabled."""

    enabled: bool
    ai_enabled: bool
    export_enabled: bool
    writing_model: str = ""
    temperature: float = 0.4
    max_snapshots_per_chapter: int = 50
    export_formats: list[str] = Field(default_factory=list)


class BookTemplateRead(BaseModel):
    key: str
    name: str
    description: str
    style_guide: dict[str, Any]
    enabled_entity_types: list[str]
    default_target_word_count: int
    initial_chapters: list[dict[str, Any]]


class BeatItem(BaseModel):
    """One beat in a chapter's beat sheet."""

    id: str | None = None
    heading: str
    goal: str | None = None
    key_points: list[str] = Field(default_factory=list)
    target_words: int | None = None
    required_citations: list[str] = Field(default_factory=list)
    done: bool = False


class BookCreate(BaseModel):
    search_space_id: int
    title: str = Field(min_length=1, max_length=500)
    subtitle: str | None = Field(default=None, max_length=500)
    author: str | None = Field(default=None, max_length=300)
    book_type: BookType = "nonfiction"
    language: str = Field(default="zh-CN", max_length=16)
    status: BookStatus = "planning"
    description: str | None = None
    target_audience: str | None = Field(default=None, max_length=500)
    target_word_count: int | None = Field(default=None, gt=0, le=10_000_000)
    style_guide: dict[str, Any] | None = None
    source_scope: dict[str, Any] | None = None
    cover_config: dict[str, Any] | None = None
    initialize_from_template: bool = True


class BookUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    subtitle: str | None = Field(default=None, max_length=500)
    author: str | None = Field(default=None, max_length=300)
    book_type: BookType | None = None
    language: str | None = Field(default=None, max_length=16)
    status: BookStatus | None = None
    description: str | None = None
    target_audience: str | None = Field(default=None, max_length=500)
    target_word_count: int | None = Field(default=None, gt=0, le=10_000_000)
    style_guide: StyleGuideUpdate | None = None
    source_scope: dict[str, Any] | None = None
    cover_config: dict[str, Any] | None = None


class BookRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    search_space_id: int
    created_by_id: UUID | None = None
    title: str
    subtitle: str | None = None
    author: str | None = None
    book_type: str
    language: str
    status: str
    description: str | None = None
    target_audience: str | None = None
    target_word_count: int
    style_guide: dict[str, Any] = Field(default_factory=dict)
    source_scope: dict[str, Any] = Field(default_factory=dict)
    cover_config: dict[str, Any] = Field(default_factory=dict)
    linked_reader_item_id: int | None = None
    total_chapters: int = 0
    total_word_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @computed_field
    @property
    def enabled_entity_types(self) -> list[str]:
        """Effective truth-library tabs: book override, else template default."""
        raw = (self.style_guide or {}).get("enabled_entity_types")
        if isinstance(raw, list):
            return [str(item) for item in raw]
        return list(get_book_template(self.book_type).enabled_entity_types)


class BookListResponse(BaseModel):
    items: list[BookRead]
    total: int


class ChapterOutlineItem(BaseModel):
    """Lightweight outline node (never carries the full Markdown body)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    book_id: int
    parent_id: int | None = None
    chapter_key: str
    node_kind: str
    order_index: int
    level: int
    title: str
    status: str
    outline_brief: str | None = None
    word_count: int = 0
    target_word_count: int | None = None
    version: int = 1
    updated_at: datetime | None = None
    children: list[ChapterOutlineItem] = Field(default_factory=list)


class ChapterCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    node_kind: ChapterNodeKind = "chapter"
    parent_id: int | None = None
    chapter_key: str | None = Field(default=None, max_length=128)
    status: ChapterStatus = "idea"
    outline_brief: str | None = None
    beat_sheet: list[BeatItem] = Field(default_factory=list)
    target_word_count: int | None = Field(default=None, gt=0, le=10_000_000)


class ChapterUpdate(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=500)
    outline_brief: str | None = None
    status: ChapterStatus | None = None
    content_md: str | None = None
    target_word_count: int | None = Field(default=None, gt=0, le=10_000_000)
    beat_sheet: list[BeatItem] | None = None
    citations_json: dict[str, Any] | None = None
    summary: str | None = None
    summary_is_manual: bool | None = None
    create_snapshot: bool = True
    snapshot_trigger: SnapshotTrigger | None = None
    snapshot_label: str | None = Field(default=None, max_length=200)


class BookEntityCreate(BaseModel):
    entity_type: Any
    name: str = Field(min_length=1, max_length=300)
    aliases: list[str] = Field(default_factory=list)
    summary: str = ""
    attributes: dict[str, Any] = Field(default_factory=dict)
    chapter_ids: list[int] = Field(default_factory=list)
    is_always_inject: bool = False
    sort_order: int = 0
    source_refs: list[Any] = Field(default_factory=list)


class BookEntityUpdate(BaseModel):
    entity_type: Any = None
    name: str | None = Field(default=None, min_length=1, max_length=300)
    aliases: list[str] | None = None
    summary: str | None = None
    attributes: dict[str, Any] | None = None
    chapter_ids: list[int] | None = None
    is_always_inject: bool | None = None
    sort_order: int | None = None
    source_refs: list[Any] | None = None


class BookEntityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    book_id: int
    entity_type: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    summary: str = ""
    attributes: dict[str, Any] = Field(default_factory=dict)
    chapter_ids: list[int] = Field(default_factory=list)
    is_always_inject: bool = False
    sort_order: int = 0
    source_refs: list[Any] = Field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class MergedGlossaryTermRead(BaseModel):
    source_term: str
    target_term: str
    notes: str | None = None
    scope: Literal["book", "space"]
    entity_id: int | None = None
    overrides_space: bool = False


class ChapterRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    book_id: int
    parent_id: int | None = None
    chapter_key: str
    node_kind: str
    order_index: int
    level: int
    title: str
    status: str
    outline_brief: str | None = None
    beat_sheet: list[BeatItem] = Field(default_factory=list)
    content_md: str = ""
    summary: str | None = None
    summary_is_manual: bool = False
    citations_json: dict[str, Any] = Field(default_factory=dict)
    word_count: int = 0
    target_word_count: int | None = None
    content_hash: str = ""
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ChapterReorderItem(BaseModel):
    id: int
    parent_id: int | None = None


class ChapterReorderRequest(BaseModel):
    items: list[ChapterReorderItem] = Field(min_length=1)


class SnapshotCreate(BaseModel):
    label: str | None = Field(default=None, max_length=200)


class SnapshotRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    book_id: int
    chapter_id: int
    version: int
    trigger: str
    label: str | None = None
    title: str
    outline_brief: str | None = None
    word_count: int = 0
    created_by_id: UUID | None = None
    created_at: datetime | None = None


class SnapshotDiffLine(BaseModel):
    op: Literal["equal", "insert", "delete"]
    old_line: int | None = None
    new_line: int | None = None
    text: str


class SnapshotDiffResponse(BaseModel):
    snapshot_id: int
    chapter_id: int
    snapshot_version: int
    current_version: int
    added_lines: int
    removed_lines: int
    old_word_count: int
    new_word_count: int
    word_delta: int
    lines: list[SnapshotDiffLine]


class SnapshotRestoreResponse(BaseModel):
    snapshot_id: int
    chapter: ChapterRead


class BookSourceCreate(BaseModel):
    """One reader/note/ZenKB excerpt bound to a chapter or the whole book."""

    chapter_id: int | None = Field(default=None, ge=1)
    source_type: SourceType
    source_ref_id: str | None = Field(default=None, max_length=255)
    citation_key: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=500)
    excerpt: str = ""
    locator: dict[str, Any] | None = None
    usage_role: SourceUsageRole = "evidence"
    author_note: str | None = None


class BookSourceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    book_id: int
    chapter_id: int | None = None
    source_type: str
    source_ref_id: str | None = None
    citation_key: str | None = None
    title: str
    excerpt: str = ""
    locator: dict[str, Any] | None = None
    usage_role: str
    author_note: str | None = None
    created_at: datetime | None = None


class ProposalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    book_id: int
    chapter_id: int | None = None
    proposal_type: str
    target_id: int | None = None
    title: str
    rationale: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    status: str
    source_job_id: int | None = None
    reviewed_by_id: UUID | None = None
    reviewed_at: datetime | None = None
    created_at: datetime | None = None


class ProposalListResponse(BaseModel):
    items: list[ProposalRead]
    pending_count: int = 0


class ProposalApplyRequest(BaseModel):
    payload_override: dict[str, Any] | None = None
    expected_version: int | None = Field(default=None, ge=1)
    summary_is_manual: bool | None = None


class ProposalApplyResponse(BaseModel):
    proposal: ProposalRead
    chapter: ChapterRead | None = None
    entity: BookEntityRead | None = None
    created_chapter_ids: list[int] = Field(default_factory=list)


class ProposalRejectRequest(BaseModel):
    reason: str | None = None


BookJobType = Literal["draft_chapter", "consistency_check", "bible_sync", "export_book"]
BookJobStatus = Literal["queued", "running", "completed", "failed", "cancelled"]


class BookJobCreate(BaseModel):
    job_type: BookJobType
    chapter_id: int | None = Field(default=None, ge=1)
    params: dict[str, Any] = Field(default_factory=dict)


class BookJobRead(BaseModel):
    can_retry_paid: bool = False
    model_config = ConfigDict(from_attributes=True)

    id: int
    search_space_id: int
    book_id: int
    chapter_id: int | None = None
    job_type: str
    status: str
    params: dict[str, Any] = Field(default_factory=dict)
    progress_current: int = 0
    progress_total: int = 0
    progress_message: str | None = None
    result_payload: dict[str, Any] | None = None
    artifact_path: str | None = None
    celery_task_id: str | None = None
    error_message: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ConsistencyIssueRead(BaseModel):
    id: str
    severity: str = "warning"
    category: str = "semantic"
    chapter_id: int | None = None
    chapter_title: str | None = None
    excerpt: str = ""
    conflict_with: str = ""
    description: str = ""
    suggested_fix: str = ""
    resolved: bool = False


class ConsistencyReportRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    book_id: int
    scope: str
    target_chapter_ids: list[int] = Field(default_factory=list)
    summary: str = ""
    issues: list[ConsistencyIssueRead] = Field(default_factory=list)
    error_count: int = 0
    warning_count: int = 0
    job_id: int | None = None
    created_at: datetime | None = None


class ConsistencyIssueUpdate(BaseModel):
    resolved: bool


class BookPublishToReaderRequest(BaseModel):
    """Options for pushing the current book draft into the Reader Layer."""

    include_statuses: list[ChapterStatus] | None = None
    auto_number_chapters: bool = True
    normalize_typography: bool = True
    citation_mode: Literal["endnotes", "chapter_notes", "inline"] = "inline"


class BookPublishToReaderResponse(BaseModel):
    reader_item_id: int
    created: bool
    total_chapters: int
    total_blocks: int
    inherited_translations: int = 0


class ChatToBookSourcesRequest(BaseModel):
    chapter_id: int | None = Field(default=None, ge=1)
    title: str = Field(min_length=1, max_length=500)
    content_md: str = Field(min_length=1)
    usage_role: SourceUsageRole = "evidence"
    author_note: str | None = None
    include_citations: bool = True
    citations: dict[str, dict[str, Any]] = Field(default_factory=dict)
    source_ref_id: str | None = Field(default=None, max_length=255)


class ChatToBookDraftRequest(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    content_md: str = Field(min_length=1)
    parent_id: int | None = Field(default=None, ge=1)
    node_kind: ChapterNodeKind = "chapter"
    status: ChapterStatus = "drafting"
    citations: dict[str, dict[str, Any]] = Field(default_factory=dict)


class ChatToBookDraftResponse(BaseModel):
    chapter: ChapterRead
    sources: list[BookSourceRead] = Field(default_factory=list)


class ResearchOutlineNode(BaseModel):
    chapter_key: str = Field(min_length=1, max_length=128)
    parent_key: str | None = Field(default=None, max_length=128)
    node_kind: ChapterNodeKind = "chapter"
    level: int = Field(default=1, ge=1, le=5)
    title: str = Field(min_length=1, max_length=500)
    outline_brief: str | None = None
    beat_sheet: list[Any] = Field(default_factory=list)
    citation_keys: list[str] = Field(default_factory=list)


class FromResearchPreviewRequest(BaseModel):
    search_space_id: int = Field(ge=1)
    research_text: str = Field(min_length=1)
    citations: dict[str, dict[str, Any]] = Field(default_factory=dict)
    target_book_id: int | None = Field(default=None, ge=1)
    book_type: BookType = "nonfiction"


class FromResearchPreviewResponse(BaseModel):
    title: str
    book_type: str
    description: str = ""
    chapters: list[ResearchOutlineNode] = Field(default_factory=list)


class FromResearchApplyRequest(BaseModel):
    search_space_id: int = Field(ge=1)
    mode: Literal["create_new", "append"]
    target_book_id: int | None = Field(default=None, ge=1)
    title: str = Field(min_length=1, max_length=500)
    book_type: BookType = "nonfiction"
    description: str | None = None
    research_text: str = ""
    citations: dict[str, dict[str, Any]] = Field(default_factory=dict)
    chapters: list[ResearchOutlineNode] = Field(min_length=1)


class FromResearchApplyResponse(BaseModel):
    mode: Literal["create_new", "append"]
    book_id: int
    proposal_id: int | None = None
    created_chapter_ids: list[int] = Field(default_factory=list)


class BibleGraphNode(BaseModel):
    id: int
    entity_type: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    summary: str = ""
    chapter_ids: list[int] = Field(default_factory=list)
    chapter_count: int = 0
    in_degree: int = 0
    out_degree: int = 0
    is_always_inject: bool = False
    timeline_order: int | None = None
    timeline_label: str | None = None
    timeline_lane: str | None = None


class BibleGraphEdge(BaseModel):
    id: str
    source_id: int
    target_id: int | None = None
    target_name: str
    is_unresolved_target: bool = False
    relation_type: str
    direction: Literal["directed", "bidirectional"] = "directed"
    strength: Literal["primary", "secondary"] = "primary"
    note: str = ""
    chapter_id: int | None = None


class BibleGraphResponse(BaseModel):
    nodes: list[BibleGraphNode] = Field(default_factory=list)
    edges: list[BibleGraphEdge] = Field(default_factory=list)
    stats: dict[str, int] = Field(default_factory=dict)


class BibleTimelineItem(BaseModel):
    id: int
    entity_type: str
    name: str
    summary: str = ""
    timeline_order: int | None = None
    timeline_label: str | None = None
    timeline_lane: str | None = None
    chapter_ids: list[int] = Field(default_factory=list)


class BibleTimelineLane(BaseModel):
    lane: str
    chapter_id: int | None = None
    chapter_title: str | None = None
    items: list[BibleTimelineItem] = Field(default_factory=list)


class BibleTimelineResponse(BaseModel):
    axis: Literal["chronological", "chapter"]
    lanes: list[BibleTimelineLane] = Field(default_factory=list)
    unscheduled_count: int = 0
    unscheduled_entities: list[BibleTimelineItem] = Field(default_factory=list)


class BookSourceUpdate(BaseModel):
    chapter_id: int | None = Field(default=None, ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=500)
    excerpt: str | None = None
    usage_role: SourceUsageRole | None = None
    author_note: str | None = None
    locator: dict[str, Any] | None = None


class BookCitationAuditResponse(BaseModel):
    summary: dict[str, int] = Field(default_factory=dict)
    unresolved_handles: list[dict[str, Any]] = Field(default_factory=list)
    unused_sources: list[dict[str, Any]] = Field(default_factory=list)
    missing_locator_citations: list[dict[str, Any]] = Field(default_factory=list)
    chapter_coverage: list[dict[str, Any]] = Field(default_factory=list)
    source_distribution: dict[str, int] = Field(default_factory=dict)

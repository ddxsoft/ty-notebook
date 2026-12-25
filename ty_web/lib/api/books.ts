import { apiFetch as fetch, BACKEND_URL, getAuthHeaders, readApiError } from "./client";

export type BookType = "nonfiction" | "technical" | "academic" | "fiction";
export type BookStatus =
    | "planning"
    | "drafting"
    | "revising"
    | "completed"
    | "archived";
export type ChapterNodeKind =
    | "frontmatter"
    | "part"
    | "chapter"
    | "section"
    | "appendix";
export type ChapterStatus =
    | "idea"
    | "outlined"
    | "drafting"
    | "reviewing"
    | "final";
export type SnapshotTrigger =
    | "manual"
    | "autosave"
    | "ai_pre_apply"
    | "pre_rollback"
    | "export";

export interface WritingStatusResponse {
    enabled: boolean;
    ai_enabled: boolean;
    export_enabled: boolean;
    writing_model: string;
    temperature: number;
    max_snapshots_per_chapter: number;
    export_formats: string[];
}

export interface BookTemplate {
    key: BookType;
    name: string;
    description: string;
    style_guide: Record<string, unknown>;
    enabled_entity_types: string[];
    default_target_word_count: number;
    initial_chapters: Array<Record<string, unknown>>;
}

export interface BeatItem {
    id?: string | null;
    heading: string;
    goal?: string | null;
    key_points?: string[];
    target_words?: number | null;
    required_citations?: string[];
    done?: boolean;
}

export interface BookRead {
    id: number;
    search_space_id: number;
    created_by_id?: string | null;
    title: string;
    subtitle?: string | null;
    author?: string | null;
    book_type: BookType | string;
    language: string;
    status: BookStatus | string;
    description?: string | null;
    target_audience?: string | null;
    target_word_count: number;
    style_guide: Record<string, unknown>;
    source_scope: Record<string, unknown>;
    cover_config: Record<string, unknown>;
    linked_reader_item_id?: number | null;
    total_chapters: number;
    total_word_count: number;
    created_at?: string | null;
    updated_at?: string | null;
}

export interface BookListResponse {
    items: BookRead[];
    total: number;
}

export interface BookCreatePayload {
    search_space_id: number;
    title: string;
    subtitle?: string | null;
    author?: string | null;
    book_type: BookType;
    language?: string;
    description?: string | null;
    target_audience?: string | null;
    target_word_count?: number;
    style_guide?: Record<string, unknown>;
    source_scope?: Record<string, unknown>;
    cover_config?: Record<string, unknown>;
    initialize_from_template?: boolean;
}

export interface BookUpdatePayload {
    title?: string;
    subtitle?: string | null;
    author?: string | null;
    book_type?: BookType;
    language?: string;
    status?: BookStatus;
    description?: string | null;
    target_audience?: string | null;
    target_word_count?: number;
    style_guide?: Record<string, unknown>;
    source_scope?: Record<string, unknown>;
    cover_config?: Record<string, unknown>;
}

export interface ChapterOutlineItem {
    id: number;
    book_id: number;
    parent_id?: number | null;
    chapter_key: string;
    node_kind: ChapterNodeKind | string;
    order_index: number;
    level: number;
    title: string;
    status: ChapterStatus | string;
    outline_brief?: string | null;
    word_count: number;
    target_word_count?: number | null;
    version: number;
    updated_at?: string | null;
    children: ChapterOutlineItem[];
}

export interface ChapterRead {
    id: number;
    book_id: number;
    parent_id?: number | null;
    chapter_key: string;
    node_kind: ChapterNodeKind | string;
    order_index: number;
    level: number;
    title: string;
    status: ChapterStatus | string;
    outline_brief?: string | null;
    beat_sheet: BeatItem[];
    content_md: string;
    summary?: string | null;
    summary_is_manual: boolean;
    citations_json: Record<string, unknown>;
    word_count: number;
    target_word_count?: number | null;
    content_hash: string;
    version: number;
    created_at?: string | null;
    updated_at?: string | null;
}

export interface ChapterCreatePayload {
    title: string;
    node_kind?: ChapterNodeKind;
    parent_id?: number | null;
    chapter_key?: string | null;
    status?: ChapterStatus;
    outline_brief?: string | null;
    beat_sheet?: BeatItem[];
    target_word_count?: number | null;
}

export interface ChapterUpdatePayload {
    expected_version?: number;
    title?: string;
    outline_brief?: string | null;
    status?: ChapterStatus;
    content_md?: string;
    target_word_count?: number | null;
    beat_sheet?: BeatItem[];
    citations_json?: Record<string, unknown>;
    summary?: string | null;
    summary_is_manual?: boolean;
    create_snapshot?: boolean;
    /** Set to "ai_pre_apply" when an AI replacement is adopted (writes a保护快照 first). */
    snapshot_trigger?: SnapshotTrigger;
    snapshot_label?: string | null;
}

export type EntityType =
    | "glossary"
    | "concept"
    | "argument"
    | "case"
    | "figure_formula"
    | "character"
    | "world_rule"
    | "location"
    | "faction"
    | "timeline";

export interface BookEntityRead {
    id: number;
    book_id: number;
    entity_type: EntityType | string;
    name: string;
    aliases: string[];
    summary: string;
    attributes: Record<string, unknown>;
    chapter_ids: number[];
    is_always_inject: boolean;
    sort_order: number;
    source_refs: unknown[];
    created_at?: string | null;
    updated_at?: string | null;
}

export interface BookEntityPayload {
    entity_type: EntityType | string;
    name: string;
    aliases?: string[];
    summary?: string;
    attributes?: Record<string, unknown>;
    chapter_ids?: number[];
    is_always_inject?: boolean;
    sort_order?: number;
    source_refs?: unknown[];
}

export type BookEntityUpdatePayload = Partial<BookEntityPayload>;

export interface MergedGlossaryTerm {
    source_term: string;
    target_term: string;
    notes?: string | null;
    scope: "book" | "space";
    entity_id?: number | null;
    overrides_space: boolean;
}

export type InlineEditAction =
    | "expand"
    | "condense"
    | "rewrite_academic"
    | "rewrite_accessible"
    | "add_evidence"
    | "de_ai"
    | "custom";

export interface InlineEditPayload {
    selected_text: string;
    action: InlineEditAction;
    custom_instruction?: string | null;
}

export interface InlineDiffLine {
    op: "equal" | "insert" | "delete";
    old_line?: number | null;
    new_line?: number | null;
    text: string;
}

export interface InlineDiffSummary {
    added_lines: number;
    removed_lines: number;
    lines: InlineDiffLine[];
}

export interface InlineEditDonePayload {
    replacement_text: string;
    diff: InlineDiffSummary;
    citations?: Record<string, Record<string, unknown>>;
}

export interface InlineEditCallbacks {
    onStart?: (payload: { action: string; book_id: number; chapter_id: number | null }) => void;
    onDelta?: (text: string) => void;
    onCitationMap?: (citations: Record<string, Record<string, unknown>>) => void;
    onDone?: (payload: InlineEditDonePayload) => void;
    onError?: (message: string) => void;
}

export interface OutlineSuggestDonePayload {
    outline_text: string;
}

export interface OutlineSuggestCallbacks {
    onStart?: () => void;
    onDelta?: (text: string) => void;
    onDone?: (payload: OutlineSuggestDonePayload) => void;
    onError?: (message: string) => void;
}

export interface ChapterReorderItem {
    id: number;
    parent_id?: number | null;
}

export interface SnapshotRead {
    id: number;
    book_id: number;
    chapter_id: number;
    version: number;
    trigger: SnapshotTrigger | string;
    label?: string | null;
    title: string;
    outline_brief?: string | null;
    word_count: number;
    created_by_id?: string | null;
    created_at?: string | null;
}

export interface SnapshotDiffLine {
    op: "equal" | "insert" | "delete";
    old_line?: number | null;
    new_line?: number | null;
    text: string;
}

export interface SnapshotDiffResponse {
    snapshot_id: number;
    chapter_id: number;
    snapshot_version: number;
    current_version: number;
    added_lines: number;
    removed_lines: number;
    old_word_count: number;
    new_word_count: number;
    word_delta: number;
    lines: SnapshotDiffLine[];
}

export interface SnapshotRestoreResponse {
    snapshot_id: number;
    chapter: ChapterRead;
}

export type SourceType =
    | "local_document"
    | "local_note"
    | "zenkb_chunk"
    | "reader_block"
    | "reader_annotation"
    | "chat_synthesis"
    | "manual_snippet";

export type SourceUsageRole =
    | "evidence"
    | "quote"
    | "background"
    | "counterpoint";

export interface BookSourceRead {
    id: number;
    book_id: number;
    chapter_id?: number | null;
    source_type: SourceType | string;
    source_ref_id?: string | null;
    citation_key?: string | null;
    title: string;
    excerpt: string;
    locator?: Record<string, unknown> | null;
    usage_role: SourceUsageRole | string;
    author_note?: string | null;
    created_at?: string | null;
}

export interface BookSourceDraftInput {
    source_type: SourceType | string;
    source_ref_id?: string | null;
    citation_key?: string | null;
    title: string;
    excerpt: string;
    locator?: Record<string, unknown> | null;
    author_note?: string | null;
}

export interface BookSourcePayload extends BookSourceDraftInput {
    chapter_id?: number | null;
    usage_role?: SourceUsageRole;
}

export type ProposalType =
    | "entity_create"
    | "entity_update"
    | "summary_update"
    | "chapter_patch"
    | "outline_update";

export type ProposalStatus = "pending" | "approved" | "rejected";

export interface ProposalRead {
    id: number;
    book_id: number;
    chapter_id?: number | null;
    proposal_type: ProposalType | string;
    target_id?: number | null;
    title: string;
    rationale: string;
    payload: Record<string, unknown>;
    status: ProposalStatus | string;
    source_job_id?: number | null;
    reviewed_by_id?: string | null;
    reviewed_at?: string | null;
    created_at?: string | null;
}

export interface ProposalListResponse {
    items: ProposalRead[];
    pending_count: number;
}

export interface ProposalApplyPayload {
    payload_override?: Record<string, unknown> | null;
    expected_version?: number | null;
    summary_is_manual?: boolean | null;
}

export interface ProposalApplyResponse {
    proposal: ProposalRead;
    chapter?: ChapterRead | null;
    entity?: BookEntityRead | null;
    created_chapter_ids: number[];
}

export interface ConsistencyIssue {
    id: string;
    severity: "error" | "warning" | "info" | string;
    category: string;
    chapter_id?: number | null;
    chapter_title?: string | null;
    excerpt: string;
    conflict_with?: string;
    description: string;
    suggested_fix?: string;
    resolved: boolean;
}

export interface ConsistencyReportRead {
    id: number;
    book_id: number;
    scope: string;
    target_chapter_ids: number[];
    summary: string;
    issues: ConsistencyIssue[];
    error_count: number;
    warning_count: number;
    job_id?: number | null;
    created_at?: string | null;
}

export type BookJobType =
    | "draft_chapter"
    | "consistency_check"
    | "bible_sync"
    | "export_book";

export type BookJobStatus =
    | "retryable"
    | "pending_reconcile"
    | "queued"
    | "running"
    | "completed"
    | "failed"
    | "cancelled";

export interface BookJobRead {
    can_retry_paid?: boolean;
    id: number;
    search_space_id: number;
    book_id: number;
    chapter_id?: number | null;
    job_type: BookJobType | string;
    status: BookJobStatus | string;
    params: Record<string, unknown>;
    progress_current: number;
    progress_total: number;
    progress_message?: string | null;
    result_payload?: Record<string, unknown> | null;
    artifact_path?: string | null;
    celery_task_id?: string | null;
    error_message?: string | null;
    created_at?: string | null;
    updated_at?: string | null;
}

export interface BookJobCreatePayload {
    job_type: BookJobType;
    chapter_id?: number | null;
    params?: Record<string, unknown>;
}

/** Raised when another tab/session saved the chapter first (HTTP 409). */
export class ChapterVersionConflictError extends Error {
    readonly currentVersion: number;
    readonly currentUpdatedAt: string | null;

    constructor(
        message: string,
        currentVersion: number,
        currentUpdatedAt: string | null = null,
    ) {
        super(message);
        this.name = "ChapterVersionConflictError";
        this.currentVersion = currentVersion;
        this.currentUpdatedAt = currentUpdatedAt;
    }
}

async function requestJson<T>(
    path: string,
    init: RequestInit | undefined,
    fallback: string,
): Promise<T> {
    const response = await fetch(`${BACKEND_URL}${path}`, init);
    if (!response.ok) {
        throw new Error(await readApiError(response, fallback));
    }
    return (await response.json()) as T;
}

function jsonHeaders(): HeadersInit {
    return {
        "Content-Type": "application/json",
        ...getAuthHeaders(),
    };
}

export async function getWritingStatus(): Promise<WritingStatusResponse> {
    return requestJson<WritingStatusResponse>(
        "/books/status",
        { cache: "no-store", headers: getAuthHeaders() },
        "无法读取书籍写作模块状态",
    );
}

export async function getBookTemplates(): Promise<BookTemplate[]> {
    return requestJson<BookTemplate[]>(
        "/books/templates",
        { cache: "no-store", headers: getAuthHeaders() },
        "无法读取书籍模板",
    );
}

export async function getBooks(
    searchSpaceId: number,
    params?: {
        bookType?: BookType;
        query?: string;
        offset?: number;
        limit?: number;
    },
): Promise<BookListResponse> {
    const search = new URLSearchParams({
        search_space_id: String(searchSpaceId),
    });
    if (params?.bookType) {
        search.set("book_type", params.bookType);
    }
    const query = params?.query?.trim();
    if (query) {
        search.set("query", query);
    }
    if (typeof params?.offset === "number") {
        search.set("offset", String(params.offset));
    }
    if (typeof params?.limit === "number") {
        search.set("limit", String(params.limit));
    }
    return requestJson<BookListResponse>(
        `/books?${search.toString()}`,
        { cache: "no-store", headers: getAuthHeaders() },
        "无法读取书架",
    );
}

export async function createBook(
    payload: BookCreatePayload,
): Promise<BookRead> {
    return requestJson<BookRead>(
        "/books",
        {
            method: "POST",
            headers: jsonHeaders(),
            body: JSON.stringify(payload),
        },
        "创建书籍失败",
    );
}

export async function getBook(bookId: number): Promise<BookRead> {
    return requestJson<BookRead>(
        `/books/${bookId}`,
        { cache: "no-store", headers: getAuthHeaders() },
        "无法读取书籍信息",
    );
}

export async function updateBook(
    bookId: number,
    payload: BookUpdatePayload,
): Promise<BookRead> {
    return requestJson<BookRead>(
        `/books/${bookId}`,
        {
            method: "PUT",
            headers: jsonHeaders(),
            body: JSON.stringify(payload),
        },
        "更新书籍信息失败",
    );
}

export async function deleteBook(
    bookId: number,
): Promise<{ message: string; book_id: number }> {
    return requestJson<{ message: string; book_id: number }>(
        `/books/${bookId}`,
        { method: "DELETE", headers: getAuthHeaders() },
        "删除书籍失败",
    );
}

export async function getBookChapters(
    bookId: number,
): Promise<ChapterOutlineItem[]> {
    return requestJson<ChapterOutlineItem[]>(
        `/books/${bookId}/chapters`,
        { cache: "no-store", headers: getAuthHeaders() },
        "无法读取章节大纲",
    );
}

export async function createBookChapter(
    bookId: number,
    payload: ChapterCreatePayload,
): Promise<ChapterRead> {
    return requestJson<ChapterRead>(
        `/books/${bookId}/chapters`,
        {
            method: "POST",
            headers: jsonHeaders(),
            body: JSON.stringify(payload),
        },
        "新建章节失败",
    );
}

export async function reorderBookChapters(
    bookId: number,
    items: ChapterReorderItem[],
): Promise<ChapterOutlineItem[]> {
    return requestJson<ChapterOutlineItem[]>(
        `/books/${bookId}/chapters/reorder`,
        {
            method: "PUT",
            headers: jsonHeaders(),
            body: JSON.stringify({ items }),
        },
        "调整大纲顺序失败",
    );
}

export async function getBookChapter(
    bookId: number,
    chapterId: number,
): Promise<ChapterRead> {
    return requestJson<ChapterRead>(
        `/books/${bookId}/chapters/${chapterId}`,
        { cache: "no-store", headers: getAuthHeaders() },
        "无法读取章节内容",
    );
}

export async function updateBookChapter(
    bookId: number,
    chapterId: number,
    payload: ChapterUpdatePayload,
): Promise<ChapterRead> {
    const response = await fetch(
        `${BACKEND_URL}/books/${bookId}/chapters/${chapterId}`,
        {
            method: "PUT",
            headers: jsonHeaders(),
            body: JSON.stringify(payload),
        },
    );
    if (response.status === 409) {
        let message = "章节已被其他窗口更新，请重新加载最新版本";
        let currentVersion = 0;
        let currentUpdatedAt: string | null = null;
        try {
            const data = (await response.json()) as {
                detail?: {
                    message?: string;
                    current_version?: number;
                    current_updated_at?: string | null;
                };
            };
            const detail = data?.detail;
            if (detail && typeof detail === "object") {
                if (typeof detail.message === "string") {
                    message = detail.message;
                }
                if (typeof detail.current_version === "number") {
                    currentVersion = detail.current_version;
                }
                if (typeof detail.current_updated_at === "string") {
                    currentUpdatedAt = detail.current_updated_at;
                }
            }
        } catch {
            // Fall back to the generic conflict message.
        }
        throw new ChapterVersionConflictError(
            message,
            currentVersion,
            currentUpdatedAt,
        );
    }
    if (!response.ok) {
        throw new Error(await readApiError(response, "保存章节失败"));
    }
    return (await response.json()) as ChapterRead;
}

export async function deleteBookChapter(
    bookId: number,
    chapterId: number,
): Promise<{
    message: string;
    chapter_id: number;
    deleted_chapter_ids: number[];
    total_chapters: number;
    total_word_count: number;
}> {
    return requestJson(
        `/books/${bookId}/chapters/${chapterId}`,
        { method: "DELETE", headers: getAuthHeaders() },
        "删除章节失败",
    );
}

export async function getChapterSnapshots(
    bookId: number,
    chapterId: number,
): Promise<SnapshotRead[]> {
    return requestJson<SnapshotRead[]>(
        `/books/${bookId}/chapters/${chapterId}/snapshots`,
        { cache: "no-store", headers: getAuthHeaders() },
        "无法读取快照历史",
    );
}

export async function createChapterSnapshot(
    bookId: number,
    chapterId: number,
    label?: string,
): Promise<SnapshotRead> {
    return requestJson<SnapshotRead>(
        `/books/${bookId}/chapters/${chapterId}/snapshots`,
        {
            method: "POST",
            headers: jsonHeaders(),
            body: JSON.stringify({ label: label?.trim() || null }),
        },
        "创建快照失败",
    );
}

export async function getChapterSnapshotDiff(
    bookId: number,
    chapterId: number,
    snapshotId: number,
): Promise<SnapshotDiffResponse> {
    return requestJson<SnapshotDiffResponse>(
        `/books/${bookId}/chapters/${chapterId}/snapshots/${snapshotId}/diff`,
        { cache: "no-store", headers: getAuthHeaders() },
        "无法读取快照差异",
    );
}

export async function restoreChapterSnapshot(
    bookId: number,
    chapterId: number,
    snapshotId: number,
): Promise<SnapshotRestoreResponse> {
    return requestJson<SnapshotRestoreResponse>(
        `/books/${bookId}/chapters/${chapterId}/snapshots/${snapshotId}/restore`,
        { method: "POST", headers: getAuthHeaders() },
        "恢复快照失败",
    );
}

// ---------------------------------------------------------------------------
// v0.4.0 M2: truth library (dual-mode entities) and two-level glossary
// ---------------------------------------------------------------------------

export async function getBookEntities(
    bookId: number,
    params?: { entityType?: EntityType | string; chapterId?: number; query?: string },
): Promise<BookEntityRead[]> {
    const search = new URLSearchParams();
    if (params?.entityType) {
        search.set("entity_type", params.entityType);
    }
    if (typeof params?.chapterId === "number") {
        search.set("chapter_id", String(params.chapterId));
    }
    const query = params?.query?.trim();
    if (query) {
        search.set("query", query);
    }
    const suffix = search.toString() ? `?${search.toString()}` : "";
    return requestJson<BookEntityRead[]>(
        `/books/${bookId}/entities${suffix}`,
        { cache: "no-store", headers: getAuthHeaders() },
        "无法读取真相库",
    );
}

export async function createBookEntity(
    bookId: number,
    payload: BookEntityPayload,
): Promise<BookEntityRead> {
    return requestJson<BookEntityRead>(
        `/books/${bookId}/entities`,
        {
            method: "POST",
            headers: jsonHeaders(),
            body: JSON.stringify(payload),
        },
        "新建设定卡失败",
    );
}

export async function updateBookEntity(
    bookId: number,
    entityId: number,
    payload: BookEntityUpdatePayload,
): Promise<BookEntityRead> {
    return requestJson<BookEntityRead>(
        `/books/${bookId}/entities/${entityId}`,
        {
            method: "PUT",
            headers: jsonHeaders(),
            body: JSON.stringify(payload),
        },
        "更新设定卡失败",
    );
}

export async function deleteBookEntity(
    bookId: number,
    entityId: number,
): Promise<{ message: string }> {
    return requestJson<{ message: string }>(
        `/books/${bookId}/entities/${entityId}`,
        { method: "DELETE", headers: getAuthHeaders() },
        "删除设定卡失败",
    );
}

export async function getBookMergedGlossary(
    bookId: number,
): Promise<MergedGlossaryTerm[]> {
    return requestJson<MergedGlossaryTerm[]>(
        `/books/${bookId}/glossary`,
        { cache: "no-store", headers: getAuthHeaders() },
        "无法读取两级术语表",
    );
}

// ---------------------------------------------------------------------------
// v0.4.0 M2: SSE clients for inline rewrite and outline suggestion
// ---------------------------------------------------------------------------

interface SseHandlers {
    onEvent: (event: string, payload: Record<string, unknown>) => void;
}

/** Parse one SSE body line-by-line and dispatch `(event, data)` pairs. */
export async function readSseStream(
    response: Response,
    handlers: SseHandlers,
): Promise<void> {
    const reader = response.body?.getReader();
    if (!reader) {
        throw new Error("当前浏览器不支持流式响应");
    }
    const decoder = new TextDecoder();
    let buffer = "";
    let eventName = "message";
    const dataLines: string[] = [];

    const flush = () => {
        if (dataLines.length === 0) {
            return;
        }
        const raw = dataLines.join("\n");
        dataLines.length = 0;
        try {
            handlers.onEvent(eventName, JSON.parse(raw) as Record<string, unknown>);
        } catch {
            // Ignore malformed frames instead of killing the stream.
        }
        eventName = "message";
    };

    for (;;) {
        const { done, value } = await reader.read();
        if (done) {
            break;
        }
        buffer += decoder.decode(value, { stream: true });
        let newlineIndex = buffer.indexOf("\n");
        while (newlineIndex >= 0) {
            const line = buffer.slice(0, newlineIndex).replace(/\r$/, "");
            buffer = buffer.slice(newlineIndex + 1);
            if (line === "") {
                flush();
            } else if (line.startsWith("event:")) {
                eventName = line.slice("event:".length).trim();
            } else if (line.startsWith("data:")) {
                dataLines.push(line.slice("data:".length).trimStart());
            }
            newlineIndex = buffer.indexOf("\n");
        }
    }
    flush();
}

async function streamPost(
    path: string,
    body: unknown,
    handlers: SseHandlers,
    signal?: AbortSignal,
): Promise<void> {
    const response = await fetch(`${BACKEND_URL}${path}`, {
        method: "POST",
        headers: jsonHeaders(),
        body: JSON.stringify(body),
        signal,
    });
    if (!response.ok) {
        throw new Error(await readApiError(response, "AI 请求失败"));
    }
    await readSseStream(response, handlers);
}

export async function streamBookInlineEdit(
    bookId: number,
    chapterId: number,
    payload: InlineEditPayload,
    callbacks: InlineEditCallbacks,
    signal?: AbortSignal,
): Promise<void> {
    await streamPost(
        `/books/${bookId}/chapters/${chapterId}/ai/inline-edit`,
        payload,
        {
            onEvent: (event, data) => {
                switch (event) {
                    case "start":
                        callbacks.onStart?.(
                            data as unknown as {
                                action: string;
                                book_id: number;
                                chapter_id: number | null;
                            },
                        );
                        break;
                    case "delta":
                        callbacks.onDelta?.(String(data.text ?? ""));
                        break;
                    case "citation_map":
                        callbacks.onCitationMap?.(
                            (data.citations ?? {}) as Record<
                                string,
                                Record<string, unknown>
                            >,
                        );
                        break;
                    case "done":
                        callbacks.onDone?.(
                            data as unknown as InlineEditDonePayload,
                        );
                        break;
                    case "error":
                        callbacks.onError?.(String(data.message ?? "AI 请求失败"));
                        break;
                    default:
                        break;
                }
            },
        },
        signal,
    );
}

export async function streamBookOutlineSuggest(
    bookId: number,
    payload: { topic: string; chapter_id?: number | null },
    callbacks: OutlineSuggestCallbacks,
    signal?: AbortSignal,
): Promise<void> {
    await streamPost(
        `/books/${bookId}/ai/outline-suggest`,
        payload,
        {
            onEvent: (event, data) => {
                switch (event) {
                    case "start":
                        callbacks.onStart?.();
                        break;
                    case "delta":
                        callbacks.onDelta?.(String(data.text ?? ""));
                        break;
                    case "done":
                        callbacks.onDone?.(
                            data as unknown as OutlineSuggestDonePayload,
                        );
                        break;
                    case "error":
                        callbacks.onError?.(String(data.message ?? "大纲推导失败"));
                        break;
                    default:
                        break;
                }
            },
        },
        signal,
    );
}

// ---------------------------------------------------------------------------
// v0.4.0 M3: source library, proposals, consistency reports and jobs
// ---------------------------------------------------------------------------

export async function getBookSources(
    bookId: number,
    params?: {
        chapterId?: number | null;
        includeBookWide?: boolean;
        usageRole?: SourceUsageRole | string;
        query?: string;
    },
): Promise<BookSourceRead[]> {
    const search = new URLSearchParams();
    if (typeof params?.chapterId === "number") {
        search.set("chapter_id", String(params.chapterId));
    }
    if (typeof params?.includeBookWide === "boolean") {
        search.set("include_book_wide", String(params.includeBookWide));
    }
    if (params?.usageRole) {
        search.set("usage_role", params.usageRole);
    }
    const query = params?.query?.trim();
    if (query) {
        search.set("query", query);
    }
    const suffix = search.toString() ? `?${search.toString()}` : "";
    return requestJson<BookSourceRead[]>(
        `/books/${bookId}/sources${suffix}`,
        { cache: "no-store", headers: getAuthHeaders() },
        "无法读取素材箱",
    );
}

export async function createBookSource(
    bookId: number,
    payload: BookSourcePayload,
): Promise<BookSourceRead> {
    return requestJson<BookSourceRead>(
        `/books/${bookId}/sources`,
        {
            method: "POST",
            headers: jsonHeaders(),
            body: JSON.stringify(payload),
        },
        "加入书稿素材失败",
    );
}

export async function deleteBookSource(
    bookId: number,
    sourceId: number,
): Promise<{ message: string; source_id: number }> {
    return requestJson(
        `/books/${bookId}/sources/${sourceId}`,
        { method: "DELETE", headers: getAuthHeaders() },
        "删除素材失败",
    );
}

export async function getBookProposals(
    bookId: number,
    params?: {
        status?: ProposalStatus | string;
        chapterId?: number;
        proposalType?: ProposalType | string;
    },
): Promise<ProposalListResponse> {
    const search = new URLSearchParams();
    if (params?.status) {
        search.set("status", params.status);
    }
    if (typeof params?.chapterId === "number") {
        search.set("chapter_id", String(params.chapterId));
    }
    if (params?.proposalType) {
        search.set("proposal_type", params.proposalType);
    }
    const suffix = search.toString() ? `?${search.toString()}` : "";
    return requestJson<ProposalListResponse>(
        `/books/${bookId}/proposals${suffix}`,
        { cache: "no-store", headers: getAuthHeaders() },
        "无法读取待审提案",
    );
}

export async function applyBookProposal(
    bookId: number,
    proposalId: number,
    payload: ProposalApplyPayload = {},
): Promise<ProposalApplyResponse> {
    return requestJson<ProposalApplyResponse>(
        `/books/${bookId}/proposals/${proposalId}/apply`,
        {
            method: "POST",
            headers: jsonHeaders(),
            body: JSON.stringify(payload),
        },
        "采纳提案失败",
    );
}

export async function rejectBookProposal(
    bookId: number,
    proposalId: number,
    reason?: string,
): Promise<ProposalRead> {
    return requestJson<ProposalRead>(
        `/books/${bookId}/proposals/${proposalId}/reject`,
        {
            method: "POST",
            headers: jsonHeaders(),
            body: JSON.stringify({ reason: reason?.trim() || null }),
        },
        "拒绝提案失败",
    );
}

export async function createBookJob(
    bookId: number,
    payload: BookJobCreatePayload,
): Promise<BookJobRead> {
    return requestJson<BookJobRead>(
        `/books/${bookId}/jobs`,
        {
            method: "POST",
            headers: jsonHeaders(),
            body: JSON.stringify(payload),
        },
        "创建后台任务失败",
    );
}

export async function getBookJobs(
    bookId: number,
    params?: { status?: BookJobStatus | string; jobType?: BookJobType | string; limit?: number },
): Promise<BookJobRead[]> {
    const search = new URLSearchParams();
    if (params?.status) {
        search.set("status", params.status);
    }
    if (params?.jobType) {
        search.set("job_type", params.jobType);
    }
    if (typeof params?.limit === "number") {
        search.set("limit", String(params.limit));
    }
    const suffix = search.toString() ? `?${search.toString()}` : "";
    return requestJson<BookJobRead[]>(
        `/books/${bookId}/jobs${suffix}`,
        { cache: "no-store", headers: getAuthHeaders() },
        "无法读取后台任务",
    );
}

export async function retryBookJob(bookId: number, jobId: number): Promise<BookJobRead> {
    return requestJson<BookJobRead>(
        `/books/${bookId}/jobs/${jobId}/retry`,
        { method: "POST", headers: getAuthHeaders() },
        "重试后台任务失败",
    );
}

export async function cancelBookJob(
    bookId: number,
    jobId: number,
): Promise<BookJobRead> {
    return requestJson<BookJobRead>(
        `/books/${bookId}/jobs/${jobId}/cancel`,
        { method: "POST", headers: getAuthHeaders() },
        "取消后台任务失败",
    );
}

export async function getConsistencyReports(
    bookId: number,
    limit = 20,
): Promise<ConsistencyReportRead[]> {
    return requestJson<ConsistencyReportRead[]>(
        `/books/${bookId}/consistency-reports?limit=${limit}`,
        { cache: "no-store", headers: getAuthHeaders() },
        "无法读取一致性报告",
    );
}

export async function updateConsistencyIssue(
    bookId: number,
    reportId: number,
    issueId: string,
    resolved: boolean,
): Promise<ConsistencyReportRead> {
    return requestJson<ConsistencyReportRead>(
        `/books/${bookId}/consistency-reports/${reportId}/issues/${encodeURIComponent(
            issueId,
        )}`,
        {
            method: "PATCH",
            headers: jsonHeaders(),
            body: JSON.stringify({ resolved }),
        },
        "更新问题状态失败",
    );
}

// ---------------------------------------------------------------------------
// v0.4.0 M4: export jobs, authenticated downloads and reader publish
// ---------------------------------------------------------------------------

export type ExportFormat = "markdown_zip" | "epub" | "pdf" | "docx";
export type PdfPageSize = "A4" | "B5" | "6x9in";
export type CitationMode = "endnotes" | "chapter_notes" | "inline";
export type ExportTemplateId =
    | "classic_book"
    | "academic_monograph"
    | "technical_manual"
    | "warm_fiction"
    | "minimal_report";
export type ExportFontFamily = "serif_sc" | "sans_sc" | "academic_cn";
export type ExportFooterStyle = "page_of_total" | "page_number" | "none";
export type ChapterHeadingStyle = "standard" | "centered" | "ornamental";

export interface ExportPresetConfig {
    template_id: ExportTemplateId;
    font_family: ExportFontFamily;
    font_size_pt: number;
    line_height: number;
    header_text?: string | null;
    footer_style: ExportFooterStyle;
    chapter_heading_style: ChapterHeadingStyle;
    pdf_page_size?: PdfPageSize;
}

export interface ExportOptions {
    include_statuses?: string[] | null;
    auto_number_chapters?: boolean;
    normalize_typography?: boolean;
    normalize_punctuation?: boolean;
    citation_mode?: CitationMode;
    pdf_page_size?: PdfPageSize;
    include_cover?: boolean;
    include_toc?: boolean;
    create_export_snapshot?: boolean;
    template_id?: ExportTemplateId;
    font_family?: ExportFontFamily;
    font_size_pt?: number;
    line_height?: number;
    header_text?: string | null;
    footer_style?: ExportFooterStyle;
    chapter_heading_style?: ChapterHeadingStyle;
}

export type BookExportOptions = ExportOptions;

export interface PublishToReaderOptions {
    includeStatuses?: string[] | null;
    autoNumberChapters?: boolean;
    normalizeTypography?: boolean;
    citationMode?: CitationMode;
}

export interface PublishToReaderResponse {
    reader_item_id: number;
    created: boolean;
    total_chapters: number;
    total_blocks: number;
    inherited_translations: number;
}

function filenameFromDisposition(disposition: string | null): string | null {
    if (!disposition) {
        return null;
    }
    const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
    if (encoded?.[1]) {
        try {
            return decodeURIComponent(encoded[1].trim());
        } catch {
            return encoded[1].trim();
        }
    }
    const quoted = /filename="?([^";]+)"?/i.exec(disposition);
    return quoted?.[1]?.trim() ?? null;
}

/**
 * Download an export artifact through an authenticated fetch and a Blob URL.
 * A bare `<a href="/api/backend/...">` would hit the API without the Bearer
 * token and fail with 401.
 */
export async function downloadBookExport(
    bookId: number,
    jobId: number,
    fallbackFilename?: string,
): Promise<string> {
    const response = await fetch(
        `${BACKEND_URL}/books/${bookId}/exports/${jobId}/download`,
        { headers: getAuthHeaders() },
    );
    if (!response.ok) {
        throw new Error(await readApiError(response, "下载导出文件失败"));
    }
    const blob = await response.blob();
    const filename =
        filenameFromDisposition(response.headers.get("Content-Disposition")) ||
        fallbackFilename ||
        `book-${bookId}-${jobId}`;
    const objectUrl = URL.createObjectURL(blob);
    try {
        const anchor = document.createElement("a");
        anchor.href = objectUrl;
        anchor.download = filename;
        anchor.rel = "noopener";
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
    } finally {
        URL.revokeObjectURL(objectUrl);
    }
    return filename;
}

export async function publishBookToReader(
    bookId: number,
    options: PublishToReaderOptions = {},
): Promise<PublishToReaderResponse> {
    return requestJson<PublishToReaderResponse>(
        `/books/${bookId}/publish-to-reader`,
        {
            method: "POST",
            headers: jsonHeaders(),
            body: JSON.stringify({
                include_statuses: options.includeStatuses ?? null,
                auto_number_chapters: options.autoNumberChapters ?? true,
                normalize_typography: options.normalizeTypography ?? true,
                citation_mode: options.citationMode ?? "inline",
            }),
        },
        "发布到阅读器失败",
    );
}

export interface ResearchOutlineNode {
    chapter_key: string;
    parent_key?: string | null;
    node_kind: ChapterNodeKind;
    level: number;
    title: string;
    outline_brief?: string | null;
    beat_sheet?: unknown[];
    citation_keys?: string[];
}

export interface FromResearchPreviewResponse {
    title: string;
    book_type: BookType;
    description: string;
    chapters: ResearchOutlineNode[];
}

export interface FromResearchApplyResponse {
    mode: "create_new" | "append";
    book_id: number;
    proposal_id: number | null;
    created_chapter_ids: number[];
}

export async function importChatToBookSources(
    bookId: number,
    payload: {
        chapter_id?: number | null;
        title: string;
        content_md: string;
        usage_role?: SourceUsageRole;
        author_note?: string | null;
        include_citations?: boolean;
        citations?: Record<string, unknown>;
        source_ref_id?: string | null;
    },
): Promise<BookSourceRead[]> {
    return requestJson<BookSourceRead[]>(
        `/books/${bookId}/from-chat/sources`,
        {
            method: "POST",
            headers: jsonHeaders(),
            body: JSON.stringify(payload),
        },
        "保存研究结论为素材失败",
    );
}

export async function createChapterDraftFromChat(
    bookId: number,
    payload: {
        title: string;
        content_md: string;
        parent_id?: number | null;
        node_kind?: ChapterNodeKind;
        status?: ChapterStatus;
        citations?: Record<string, unknown>;
    },
): Promise<{ chapter: ChapterRead; sources: BookSourceRead[] }> {
    return requestJson<{ chapter: ChapterRead; sources: BookSourceRead[] }>(
        `/books/${bookId}/from-chat/draft-chapter`,
        {
            method: "POST",
            headers: jsonHeaders(),
            body: JSON.stringify(payload),
        },
        "从研究结论生成草稿章失败",
    );
}

export async function previewBookFromResearch(payload: {
    search_space_id: number;
    research_text: string;
    citations?: Record<string, unknown>;
    target_book_id?: number | null;
    book_type?: BookType;
}): Promise<FromResearchPreviewResponse> {
    return requestJson<FromResearchPreviewResponse>(
        "/books/from-research/preview",
        {
            method: "POST",
            headers: jsonHeaders(),
            body: JSON.stringify(payload),
        },
        "AI 提炼大纲预览失败",
    );
}

export async function applyBookFromResearch(payload: {
    search_space_id: number;
    mode: "create_new" | "append";
    target_book_id?: number | null;
    title: string;
    book_type?: BookType;
    description?: string | null;
    research_text?: string;
    citations?: Record<string, unknown>;
    chapters: ResearchOutlineNode[];
}): Promise<FromResearchApplyResponse> {
    return requestJson<FromResearchApplyResponse>(
        "/books/from-research/apply",
        {
            method: "POST",
            headers: jsonHeaders(),
            body: JSON.stringify(payload),
        },
        "应用研究大纲失败",
    );
}

export interface BibleGraphNode {
    id: number;
    entity_type: string;
    name: string;
    aliases: string[];
    summary: string;
    chapter_ids: number[];
    chapter_count: number;
    in_degree: number;
    out_degree: number;
    is_always_inject: boolean;
    timeline_order: number | null;
    timeline_label: string | null;
    timeline_lane: string | null;
}

export interface BibleGraphEdge {
    id: string;
    source_id: number;
    target_id: number | null;
    target_name: string;
    is_unresolved_target: boolean;
    relation_type: string;
    direction: "directed" | "bidirectional";
    strength: "primary" | "secondary";
    note: string;
    chapter_id: number | null;
}

export interface BibleGraphResponse {
    nodes: BibleGraphNode[];
    edges: BibleGraphEdge[];
    stats: Record<string, number>;
}

export interface BibleTimelineItem {
    id: number;
    entity_type: string;
    name: string;
    summary: string;
    timeline_order: number | null;
    timeline_label: string | null;
    timeline_lane: string | null;
    chapter_ids: number[];
}

export interface BibleTimelineLane {
    lane: string;
    chapter_id: number | null;
    chapter_title: string | null;
    items: BibleTimelineItem[];
}

export interface BibleTimelineResponse {
    axis: "chronological" | "chapter";
    lanes: BibleTimelineLane[];
    unscheduled_count: number;
    unscheduled_entities: BibleTimelineItem[];
}

export async function getBookBibleGraph(
    bookId: number,
    options?: { entityType?: string; chapterId?: number; q?: string },
): Promise<BibleGraphResponse> {
    const params = new URLSearchParams();
    if (options?.entityType) params.set("entity_type", options.entityType);
    if (typeof options?.chapterId === "number") {
        params.set("chapter_id", String(options.chapterId));
    }
    if (options?.q) params.set("q", options.q);
    const suffix = params.size > 0 ? `?${params.toString()}` : "";
    return requestJson<BibleGraphResponse>(
        `/books/${bookId}/bible/graph${suffix}`,
        { cache: "no-store", headers: getAuthHeaders() },
        "加载真相库关系图失败",
    );
}

export async function getBookBibleTimeline(
    bookId: number,
    options?: {
        axis?: "chronological" | "chapter";
        entityType?: string;
        lane?: string;
    },
): Promise<BibleTimelineResponse> {
    const params = new URLSearchParams();
    if (options?.axis) params.set("axis", options.axis);
    if (options?.entityType) params.set("entity_type", options.entityType);
    if (options?.lane) params.set("lane", options.lane);
    const suffix = params.size > 0 ? `?${params.toString()}` : "";
    return requestJson<BibleTimelineResponse>(
        `/books/${bookId}/bible/timeline${suffix}`,
        { cache: "no-store", headers: getAuthHeaders() },
        "加载真相库时间线失败",
    );
}

export interface BookCitationAuditResponse {
    summary: {
        total_citations: number;
        unique_resolved_keys: number;
        unresolved_count: number;
        unused_sources_count: number;
        missing_locator_count: number;
    };
    unresolved_handles: Array<{
        key: string;
        chapter_id: number;
        chapter_key: string;
        chapter_title: string;
        line_number: number;
        snippet: string;
    }>;
    unused_sources: Array<{
        source_id: number;
        chapter_id: number | null;
        citation_key: string;
        title: string;
        source_type: string;
        usage_role: string;
    }>;
    missing_locator_citations: Array<{
        key: string;
        source_id: number | null;
        title: string;
        source_type: string;
        chapter_ids: number[];
    }>;
    chapter_coverage: Array<{
        chapter_id: number;
        chapter_title: string;
        citation_count: number;
        bound_source_count: number;
        unresolved_count: number;
        unused_source_count: number;
    }>;
    source_distribution: Record<string, number>;
}

export async function getBookCitationAudit(
    bookId: number,
    chapterId?: number | null,
): Promise<BookCitationAuditResponse> {
    const suffix =
        typeof chapterId === "number" ? `?chapter_id=${chapterId}` : "";
    return requestJson<BookCitationAuditResponse>(
        `/books/${bookId}/citations/audit${suffix}`,
        { cache: "no-store", headers: getAuthHeaders() },
        "加载引用体检报告失败",
    );
}

export async function updateBookSource(
    bookId: number,
    sourceId: number,
    payload: {
        chapter_id?: number | null;
        title?: string;
        excerpt?: string;
        usage_role?: SourceUsageRole;
        author_note?: string | null;
        locator?: Record<string, unknown> | null;
    },
): Promise<BookSourceRead> {
    return requestJson<BookSourceRead>(
        `/books/${bookId}/sources/${sourceId}`,
        {
            method: "PUT",
            headers: jsonHeaders(),
            body: JSON.stringify(payload),
        },
        "更新书稿素材失败",
    );
}

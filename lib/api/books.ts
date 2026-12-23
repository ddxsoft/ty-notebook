import { BACKEND_URL, getAuthHeaders, readApiError } from "./client";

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

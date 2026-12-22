export interface Document {
    id: number;
    title: string;
    content?: string;
    raw_content?: string;
    created_at: string;
    updated_at?: string;
    document_type?: string;
    document_metadata?: Record<string, unknown> | null;
    search_space_id?: number;
}

export interface PaginatedResponse<T> {
    items: T[];
    total: number;
    page: number;
    page_size: number;
    has_more: boolean;
}

const BACKEND_URL = "/api/backend";

export interface SearchSpace {
    id: number;
    name: string;
    description?: string | null;
    zenkb_collection_ids?: string[] | null;
}

export interface ThreadListItem {
    id: number;
    title: string;
    archived: boolean;
    createdAt: string;
    updatedAt: string;
}

export interface ThreadListResponse {
    threads: ThreadListItem[];
    archived_threads: ThreadListItem[];
}

export interface ChatThread {
    id: number;
    title: string;
    archived: boolean;
    search_space_id: number;
    created_at: string;
    updated_at: string;
}

export interface ThreadHistoryResponse {
    messages: Array<{
        id: number;
        role: string;
        content: unknown;
        created_at: string;
        thread_id: number;
    }>;
}

export interface ZenKBCollectionItem {
    id: string;
    title: string;
    state?: string;
}

export interface ZenKBStatus {
    enabled: boolean;
    ready: boolean;
    contract_version?: string | null;
    supports_documents_list?: boolean;
    reason?: string | null;
    scope_reason?: string | null;
    space_enabled: boolean;
    space_collection_ids?: string[] | null;
    allowed_collection_ids: string[];
    collections: ZenKBCollectionItem[];
}

export interface ZenKBDocumentItem {
    document_id: string;
    revision_id?: string | null;
    collection_id: string;
    collection_title?: string | null;
    title: string;
    media_type?: string | null;
    source_kind?: string;
    page_count?: number | null;
    char_count?: number | null;
    tags?: string[];
    updated_at?: string | null;
    reader_item_id?: number | null;
    reading_progress_percent?: number | null;
    translation_status?: string | null;
}

export interface ZenKBDocumentListResponse {
    supported: boolean;
    reason: string;
    contract_version?: string | null;
    items: ZenKBDocumentItem[];
    next_cursor?: string | null;
    total?: number | null;
    allowed_collection_ids: string[];
    collections: ZenKBCollectionItem[];
}

export interface ZenKBLocator {
    page_start?: number | null;
    page_end?: number | null;
    start_line?: number | null;
    end_line?: number | null;
    [key: string]: unknown;
}

export interface ZenKBCitationEntry {
    source: string;
    chunk_id: string;
    document_id: string;
    title: string;
    revision_id?: string | null;
    collection_id?: string | null;
    reference?: string | null;
    locator?: ZenKBLocator | null;
    request_id?: string | null;
    ranking_method?: string | null;
    score?: number | null;
    [key: string]: unknown;
}

export interface ZenKBMetrics {
    type?: string;
    query?: string | null;
    request_id?: string | null;
    status?: string | null;
    hits?: number;
    ranking_method?: string | null;
    reranker_model?: string | null;
    duration_ms?: number | null;
    stage_timings_ms?: Record<string, number | null> | null;
    warnings?: Array<Record<string, unknown> | string> | null;
}

export interface ZenKBResolvedNeighbor {
    chunk_id?: string;
    id?: string;
    text?: string;
    locator?: ZenKBLocator | null;
    [key: string]: unknown;
}

export interface ZenKBResolvedCitation {
    request_id?: string;
    collection_id: string;
    document_id: string;
    revision_id?: string | null;
    chunk_id: string;
    text: string;
    locator?: ZenKBLocator | null;
    neighbors?: ZenKBResolvedNeighbor[];
    superseded?: boolean;
    current_revision_id?: string | null;
    truncated?: boolean;
    [key: string]: unknown;
}

export interface DocumentChunkLookup {
    id: number;
    title: string;
    document_type?: string;
    document_metadata?: Record<string, unknown> | null;
    content?: string;
    content_hash?: string;
    unique_identifier_hash?: string | null;
    created_at?: string;
    updated_at?: string | null;
    search_space_id?: number;
    chunks: Array<{
        id: number;
        content: string;
        document_id: number;
        created_at?: string;
        updated_at?: string | null;
    }>;
}

export type BlockNoteContentItem =
    | string
    | {
          type?: string;
          text?: string;
          styles?: Record<string, unknown>;
      };

export interface BlockNoteBlock {
    type?: string;
    content?: BlockNoteContentItem[];
    children?: BlockNoteBlock[];
}

export interface EditorContent {
    document_id: number;
    title: string;
    document_type: string;
    blocknote_document: BlockNoteBlock[];
    updated_at: string | null;
}

export interface Podcast {
    id: number;
    title: string;
    podcast_transcript?: Array<Record<string, unknown>> | null;
    file_location?: string | null;
    search_space_id: number;
    created_at: string;
}

export interface RoleRead {
    id: number;
    name: string;
    description?: string | null;
    permissions: string[];
    is_default: boolean;
    is_system_role: boolean;
    search_space_id: number;
    created_at: string;
}

export interface MembershipRead {
    id: number;
    user_id: string;
    search_space_id: number;
    role_id: number | null;
    is_owner: boolean;
    joined_at: string;
    created_at: string;
    role?: RoleRead | null;
    user_email?: string | null;
}

export interface InviteRead {
    id: number;
    invite_code: string;
    search_space_id: number;
    created_by_id?: string | null;
    uses_count: number;
    is_active: boolean;
    created_at: string;
    name?: string | null;
    role_id?: number | null;
    expires_at?: string | null;
    max_uses?: number | null;
    role?: RoleRead | null;
}

export interface UserSearchSpaceAccess {
    search_space_id: number;
    search_space_name: string;
    is_owner: boolean;
    role_name?: string | null;
    permissions: string[];
}

export function getAuthToken(): string | null {
    if (typeof window !== "undefined") {
        const stored = window.localStorage.getItem("auth_token");
        if (stored) {
            return stored;
        }
    }
    return process.env.NEXT_PUBLIC_AUTH_TOKEN || null;
}

function getAuthHeaders(): HeadersInit {
    const token = getAuthToken();
    return token ? { Authorization: `Bearer ${token}` } : {};
}

async function readApiError(
    response: Response,
    fallback: string,
): Promise<string> {
    const text = await response.text().catch(() => "");
    if (text) {
        try {
            const data = JSON.parse(text) as { detail?: unknown };
            if (typeof data.detail === "string") {
                return data.detail;
            }
        } catch {
            return text;
        }
    }
    return fallback;
}

export async function getSearchSpaces(): Promise<SearchSpace[]> {
    const res = await fetch(`${BACKEND_URL}/searchspaces`, {
        cache: "no-store",
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error("Failed to fetch search spaces");
    }
    return res.json();
}

export async function createSearchSpace(
    name: string = "默认知识库",
    description: string = "默认知识库",
): Promise<SearchSpace> {
    const res = await fetch(`${BACKEND_URL}/searchspaces`, {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
            ...getAuthHeaders(),
        },
        body: JSON.stringify({
            name,
            description,
        }),
    });
    if (!res.ok) {
        throw new Error("Failed to create search space");
    }
    return res.json();
}

export async function getOrCreateSearchSpaceId(): Promise<number> {
    if (typeof window !== "undefined") {
        const cached = window.localStorage.getItem("active_search_space_id");
        if (cached) {
            const parsed = Number(cached);
            if (!Number.isNaN(parsed)) {
                return parsed;
            }
        }
    }

    const spaces = await getSearchSpaces();
    const chosen = spaces[0];
    if (chosen) {
        if (typeof window !== "undefined") {
            window.localStorage.setItem(
                "active_search_space_id",
                String(chosen.id),
            );
        }
        return chosen.id;
    }

    const created = await createSearchSpace();
    if (typeof window !== "undefined") {
        window.localStorage.setItem(
            "active_search_space_id",
            String(created.id),
        );
    }
    return created.id;
}

export async function createChatThread(
    searchSpaceId: number,
    title: string = "New Chat",
): Promise<ChatThread> {
    const res = await fetch(`${BACKEND_URL}/threads`, {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
            ...getAuthHeaders(),
        },
        body: JSON.stringify({
            title,
            search_space_id: searchSpaceId,
        }),
    });
    if (!res.ok) {
        throw new Error("Failed to create chat thread");
    }
    return res.json();
}

export async function getDocuments(
    searchSpaceId: number = 1,
    options?: { query?: string; documentTypes?: string[]; pageSize?: number },
): Promise<Document[]> {
    const pageSize = options?.pageSize ?? 100;
    const query = options?.query?.trim();
    const documentTypes = options?.documentTypes?.filter(Boolean);
    const typeParam =
        documentTypes && documentTypes.length > 0
            ? `&document_types=${encodeURIComponent(documentTypes.join(","))}`
            : "";

    const baseUrl = query
        ? `${BACKEND_URL}/documents/search?search_space_id=${searchSpaceId}&title=${encodeURIComponent(
              query,
          )}`
        : `${BACKEND_URL}/documents?search_space_id=${searchSpaceId}`;

    try {
        const res = await fetch(`${baseUrl}&page_size=${pageSize}${typeParam}`, {
            cache: "no-store",
            headers: getAuthHeaders(),
        });
        if (!res.ok) throw new Error('Failed to fetch documents');
        const data: PaginatedResponse<Document> = await res.json();
        return data.items || [];
    } catch (error) {
        console.error(error);
        return [];
    }
}

export async function uploadFile(file: File, searchSpaceId: number = 1) {
    const formData = new FormData();
    formData.append('files', file);
    formData.append('search_space_id', searchSpaceId.toString());

    const res = await fetch(`${BACKEND_URL}/documents/fileupload`, {
        method: 'POST',
        body: formData,
        headers: getAuthHeaders(),
    });

    if (!res.ok) throw new Error('Upload failed');
    return res.json();
}

export async function getDocument(documentId: number): Promise<Document> {
    const res = await fetch(`${BACKEND_URL}/documents/${documentId}/raw`, {
        cache: "no-store",
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error("Failed to fetch document");
    }
    return res.json();
}

export async function deleteDocument(documentId: number): Promise<void> {
    const res = await fetch(`${BACKEND_URL}/documents/${documentId}`, {
        method: "DELETE",
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error("Failed to delete document");
    }
}

export async function getThreads(
    searchSpaceId: number,
): Promise<ThreadListResponse> {
    const res = await fetch(
        `${BACKEND_URL}/threads?search_space_id=${searchSpaceId}`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error("Failed to fetch chat threads");
    }
    return res.json();
}

export async function getThreadHistory(
    threadId: number,
): Promise<ThreadHistoryResponse> {
    const res = await fetch(`${BACKEND_URL}/threads/${threadId}`, {
        cache: "no-store",
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error("Failed to fetch thread history");
    }
    return res.json();
}

export async function getNotes(
    searchSpaceId: number,
    pageSize: number = 100,
): Promise<Document[]> {
    const res = await fetch(
        `${BACKEND_URL}/search-spaces/${searchSpaceId}/notes?page_size=${pageSize}`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error("Failed to fetch notes");
    }
    const data: PaginatedResponse<Document> = await res.json();
    return data.items || [];
}

export async function createNote(
    searchSpaceId: number,
    title: string,
    blocknote_document?: BlockNoteBlock[],
): Promise<Document> {
    const res = await fetch(
        `${BACKEND_URL}/search-spaces/${searchSpaceId}/notes`,
        {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                ...getAuthHeaders(),
            },
            body: JSON.stringify({ title, blocknote_document }),
        },
    );
    if (!res.ok) {
        const detail = await res.text().catch(() => "");
        throw new Error(
            `Failed to create note (${res.status}): ${detail || res.statusText}`,
        );
    }
    return res.json();
}

export async function deleteNote(
    searchSpaceId: number,
    noteId: number,
): Promise<void> {
    const res = await fetch(
        `${BACKEND_URL}/search-spaces/${searchSpaceId}/notes/${noteId}`,
        {
            method: "DELETE",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error("Failed to delete note");
    }
}

export async function getEditorContent(
    searchSpaceId: number,
    documentId: number,
): Promise<EditorContent> {
    const res = await fetch(
        `${BACKEND_URL}/search-spaces/${searchSpaceId}/documents/${documentId}/editor-content`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error("Failed to fetch editor content");
    }
    return res.json();
}

export async function saveEditorContent(
    searchSpaceId: number,
    documentId: number,
    blocknote_document: BlockNoteBlock[],
): Promise<{ status: string; document_id: number; updated_at: string }> {
    const res = await fetch(
        `${BACKEND_URL}/search-spaces/${searchSpaceId}/documents/${documentId}/save`,
        {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                ...getAuthHeaders(),
            },
            body: JSON.stringify({ blocknote_document }),
        },
    );
    if (!res.ok) {
        throw new Error("Failed to save document");
    }
    return res.json();
}

export async function getPodcasts(
    searchSpaceId: number,
): Promise<Podcast[]> {
    const res = await fetch(
        `${BACKEND_URL}/podcasts?search_space_id=${searchSpaceId}`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error("Failed to fetch podcasts");
    }
    return res.json();
}

export async function getPodcast(podcastId: number): Promise<Podcast> {
    const res = await fetch(`${BACKEND_URL}/podcasts/${podcastId}`, {
        cache: "no-store",
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error("Failed to fetch podcast");
    }
    return res.json();
}

export async function deletePodcast(podcastId: number): Promise<void> {
    const res = await fetch(`${BACKEND_URL}/podcasts/${podcastId}`, {
        method: "DELETE",
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error("Failed to delete podcast");
    }
}

export function getPodcastAudioUrl(podcastId: number): string {
    return `${BACKEND_URL}/podcasts/${podcastId}/audio`;
}

export async function getMyAccess(
    searchSpaceId: number,
): Promise<UserSearchSpaceAccess> {
    const res = await fetch(
        `${BACKEND_URL}/searchspaces/${searchSpaceId}/my-access`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error("Failed to fetch access info");
    }
    return res.json();
}

export async function getMembers(
    searchSpaceId: number,
): Promise<MembershipRead[]> {
    const res = await fetch(
        `${BACKEND_URL}/searchspaces/${searchSpaceId}/members`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error("Failed to fetch members");
    }
    return res.json();
}

export async function getRoles(
    searchSpaceId: number,
): Promise<RoleRead[]> {
    const res = await fetch(
        `${BACKEND_URL}/searchspaces/${searchSpaceId}/roles`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error("Failed to fetch roles");
    }
    return res.json();
}

export async function getInvites(
    searchSpaceId: number,
): Promise<InviteRead[]> {
    const res = await fetch(
        `${BACKEND_URL}/searchspaces/${searchSpaceId}/invites`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error("Failed to fetch invites");
    }
    return res.json();
}

export async function createInvite(
    searchSpaceId: number,
): Promise<InviteRead> {
    const res = await fetch(
        `${BACKEND_URL}/searchspaces/${searchSpaceId}/invites`,
        {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                ...getAuthHeaders(),
            },
            body: JSON.stringify({}),
        },
    );
    if (!res.ok) {
        throw new Error("Failed to create invite");
    }
    return res.json();
}

export async function updateSearchSpace(
    searchSpaceId: number,
    payload: {
        name?: string;
        description?: string | null;
        zenkb_collection_ids?: string[] | null;
    },
): Promise<SearchSpace> {
    const res = await fetch(`${BACKEND_URL}/searchspaces/${searchSpaceId}`, {
        method: "PUT",
        headers: {
            "Content-Type": "application/json",
            ...getAuthHeaders(),
        },
        body: JSON.stringify(payload),
    });
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to update search space"),
        );
    }
    return res.json();
}

export async function getDocumentByChunk(
    chunkId: number,
): Promise<DocumentChunkLookup> {
    const res = await fetch(`${BACKEND_URL}/documents/by-chunk/${chunkId}`, {
        cache: "no-store",
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to fetch document chunk"),
        );
    }
    return res.json();
}

export async function getZenKBStatus(
    searchSpaceId: number,
): Promise<ZenKBStatus> {
    const res = await fetch(
        `${BACKEND_URL}/zenkb/status?search_space_id=${searchSpaceId}`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error(await readApiError(res, "Failed to fetch ZenKB status"));
    }
    return res.json();
}

export async function getZenKBDocuments(
    searchSpaceId: number,
    options?: {
        collectionId?: string | null;
        query?: string;
        cursor?: string | null;
        limit?: number;
    },
): Promise<ZenKBDocumentListResponse> {
    const params = new URLSearchParams({
        search_space_id: String(searchSpaceId),
    });
    if (options?.collectionId) {
        params.set("collection_id", options.collectionId);
    }
    const query = options?.query?.trim();
    if (query) {
        params.set("query", query);
    }
    if (options?.cursor) {
        params.set("cursor", options.cursor);
    }
    if (typeof options?.limit === "number") {
        params.set("limit", String(options.limit));
    }
    const res = await fetch(
        `${BACKEND_URL}/zenkb/documents?${params.toString()}`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to fetch ZenKB documents"),
        );
    }
    return res.json();
}

export async function resolveZenKBCitation(payload: {
    search_space_id: number;
    reference: string;
    before?: number;
    after?: number;
}): Promise<ZenKBResolvedCitation> {
    const res = await fetch(`${BACKEND_URL}/zenkb/citations/resolve`, {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
            ...getAuthHeaders(),
        },
        body: JSON.stringify(payload),
    });
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to resolve ZenKB citation"),
        );
    }
    return res.json();
}

export async function submitZenKBFeedback(payload: {
    search_space_id: number;
    request_id: string;
    chunk_id: string;
    relevance: "relevant" | "irrelevant";
}): Promise<{ accepted: boolean; feedback_id?: string }> {
    const res = await fetch(`${BACKEND_URL}/zenkb/feedback`, {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
            ...getAuthHeaders(),
        },
        body: JSON.stringify(payload),
    });
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to submit ZenKB feedback"),
        );
    }
    return res.json();
}

// ---------------------------------------------------------------------------
// Reader Layer (v0.3.0 M2)
// ---------------------------------------------------------------------------

export interface ReaderItem {
    id: number;
    search_space_id: number;
    source_type: string;
    source_id: string;
    source_collection_id?: string | null;
    source_revision_id?: string | null;
    title: string;
    author?: string | null;
    kind: "book" | "article" | string;
    format: string;
    source_lang: string;
    parse_status: "pending" | "parsing" | "ready" | "failed" | string;
    parse_error?: string | null;
    total_chapters: number;
    total_blocks: number;
    item_metadata?: Record<string, unknown> | null;
    created_at?: string | null;
    updated_at?: string | null;
    reading_progress_percent?: number | null;
    progress_percent?: number | null;
    last_chapter_id?: number | null;
    last_block_id?: number | null;
    last_chapter_title?: string | null;
    last_read_at?: string | null;
}

export interface ReaderItemListResponse {
    items: ReaderItem[];
    total: number;
}

export interface ReaderOpenRequest {
    search_space_id: number;
    source_type: string;
    source_id: string;
    revision_id?: string | null;
    page?: number | null;
    start_line?: number | null;
    chunk_id?: string | null;
    quote?: string | null;
}

export interface ReaderOpenResponse {
    item_id: number;
    parse_status: string;
    initial_chapter_id?: number | null;
    initial_block_id?: number | null;
    parse_error?: string | null;
}

export interface ReaderChapterNode {
    id: number;
    reader_item_id: number;
    parent_id?: number | null;
    chapter_key: string;
    order_index: number;
    level: number;
    title: string;
    locator?: Record<string, unknown> | null;
    block_count: number;
    char_count: number;
    translation_status?: string | null;
    children: ReaderChapterNode[];
}

export interface ReaderTocResponse {
    item_id: number;
    chapters: ReaderChapterNode[];
    total_chapters: number;
    stale: boolean;
    latest_revision_id?: string | null;
}

export interface ReaderSyncResponse {
    item_id: number;
    synced: boolean;
    source_revision_id?: string | null;
    latest_revision_id?: string | null;
    inherited_translations: number;
    preserved_user_edits: number;
    total_chapters: number;
    total_blocks: number;
}

export interface ReaderBlockRead {
    id: number;
    reader_item_id: number;
    chapter_id: number;
    order_index: number;
    block_type: string;
    source_text: string;
    content_hash: string;
    locator?: Record<string, unknown> | null;
    translatable: boolean;
    translation?: BlockTranslationRead | null;
}

export interface BlockTranslationRead {
    translated_text: string;
    target_lang: string;
    style: string;
    provider: string;
    model_name: string;
    is_user_edited: boolean;
    updated_at?: string | null;
}

export type TranslationStyle = "standard" | "academic" | "literal";
export type ReaderViewMode =
    | "original"
    | "side-by-side"
    | "interleaved"
    | "translation-only";

export interface TranslationStatusResponse {
    enabled: boolean;
    ready: boolean;
    provider: string;
    model_name: string;
    reason: string;
}

export interface TranslationJobRead {
    id: number | null;
    search_space_id: number;
    reader_item_id: number;
    chapter_id?: number | null;
    target_lang: string;
    style: string;
    status: string;
    total_blocks: number;
    completed_blocks: number;
    skipped_blocks: number;
    failed_blocks: number;
    celery_task_id?: string | null;
    error_message?: string | null;
    created_by_id?: string | null;
    created_at?: string | null;
    updated_at?: string | null;
    estimated_chars?: number;
}

export interface TranslationJobEstimate {
    dry_run: true;
    total_blocks: number;
    estimated_chars: number;
}

export interface GlossaryTermRead {
    id: number;
    search_space_id: number;
    reader_item_id?: number | null;
    source_term: string;
    target_term: string;
    notes?: string | null;
    created_at?: string | null;
    updated_at?: string | null;
}

export interface TranslateStreamEvent {
    event:
        | "block_cached"
        | "block_start"
        | "block_delta"
        | "block_done"
        | "block_error"
        | "stream_done"
        | string;
    block_id?: number;
    translated_text?: string | null;
    text?: string | null;
    delta?: string;
    error?: string;
    skipped?: boolean;
    status?: string;
    fallback_text?: string;
    fallback?: boolean;
    is_user_edited?: boolean;
    translation?: BlockTranslationRead | null;
}

export interface ReaderChapterBlocksResponse {
    item_id: number;
    chapter_id: number;
    chapter_title: string;
    blocks: ReaderBlockRead[];
    prev_chapter_id?: number | null;
    next_chapter_id?: number | null;
    prev_chapter_title?: string | null;
    next_chapter_title?: string | null;
}

export interface ReaderBookmark {
    chapter_id: number;
    block_id: number;
    label?: string;
    note?: string;
    created_at?: string;
}

export interface ReadingProgressRead {
    id?: number | null;
    reader_item_id: number;
    last_chapter_id?: number | null;
    last_block_id?: number | null;
    progress_percent: number;
    bookmarks: ReaderBookmark[];
    view_prefs: Record<string, unknown>;
    last_read_at?: string | null;
}

export interface ReadingProgressUpdate {
    last_chapter_id?: number | null;
    last_block_id?: number | null;
    progress_percent?: number;
    bookmarks?: ReaderBookmark[];
    view_prefs?: Record<string, unknown>;
}

export async function getReaderItems(
    searchSpaceId: number,
    options?: {
        sourceType?: string | null;
        kind?: string | null;
        query?: string;
        recent?: boolean;
        offset?: number;
        limit?: number;
    },
): Promise<ReaderItemListResponse> {
    const params = new URLSearchParams({
        search_space_id: String(searchSpaceId),
    });
    if (options?.sourceType) {
        params.set("source_type", options.sourceType);
    }
    if (options?.kind) {
        params.set("kind", options.kind);
    }
    const query = options?.query?.trim();
    if (query) {
        params.set("query", query);
    }
    if (options?.recent) {
        params.set("recent", "true");
    }
    if (typeof options?.offset === "number") {
        params.set("offset", String(options.offset));
    }
    if (typeof options?.limit === "number") {
        params.set("limit", String(options.limit));
    }
    const res = await fetch(`${BACKEND_URL}/reader/items?${params.toString()}`, {
        cache: "no-store",
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error(await readApiError(res, "Failed to fetch reader items"));
    }
    return res.json();
}

export async function openReaderItem(
    payload: ReaderOpenRequest,
): Promise<ReaderOpenResponse> {
    const res = await fetch(`${BACKEND_URL}/reader/open`, {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
            ...getAuthHeaders(),
        },
        body: JSON.stringify(payload),
    });
    if (!res.ok) {
        throw new Error(await readApiError(res, "Failed to open reader item"));
    }
    return res.json();
}

export async function importReaderFile(
    file: File,
    searchSpaceId: number,
    alsoIndexToKb: boolean = false,
): Promise<ReaderOpenResponse> {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("search_space_id", String(searchSpaceId));
    formData.append("also_index_to_kb", String(alsoIndexToKb));
    const res = await fetch(`${BACKEND_URL}/reader/import/file`, {
        method: "POST",
        body: formData,
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error(await readApiError(res, "Failed to import reader file"));
    }
    return res.json();
}

export async function importReaderUrl(payload: {
    search_space_id: number;
    url: string;
    also_index_to_kb?: boolean;
}): Promise<ReaderOpenResponse> {
    const res = await fetch(`${BACKEND_URL}/reader/import/url`, {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
            ...getAuthHeaders(),
        },
        body: JSON.stringify(payload),
    });
    if (!res.ok) {
        throw new Error(await readApiError(res, "Failed to import reader URL"));
    }
    return res.json();
}

export async function getReaderItem(itemId: number): Promise<ReaderItem> {
    const res = await fetch(`${BACKEND_URL}/reader/items/${itemId}`, {
        cache: "no-store",
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error(await readApiError(res, "Failed to fetch reader item"));
    }
    return res.json();
}

export async function deleteReaderItem(
    itemId: number,
): Promise<{ message: string; item_id: number }> {
    const res = await fetch(`${BACKEND_URL}/reader/items/${itemId}`, {
        method: "DELETE",
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error(await readApiError(res, "Failed to delete reader item"));
    }
    return res.json();
}

export async function getReaderToc(
    itemId: number,
    options?: { targetLang?: string; style?: TranslationStyle },
): Promise<ReaderTocResponse> {
    const params = new URLSearchParams();
    if (options?.targetLang) {
        params.set("target_lang", options.targetLang);
        params.set("style", options.style ?? "standard");
    }
    const suffix = params.size > 0 ? `?${params.toString()}` : "";
    const res = await fetch(`${BACKEND_URL}/reader/items/${itemId}/toc${suffix}`, {
        cache: "no-store",
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error(await readApiError(res, "Failed to fetch reader TOC"));
    }
    return res.json();
}

export async function syncReaderItem(
    itemId: number,
    force: boolean = false,
): Promise<ReaderSyncResponse> {
    const params = new URLSearchParams();
    if (force) {
        params.set("force", "true");
    }
    const suffix = params.size > 0 ? `?${params.toString()}` : "";
    const res = await fetch(
        `${BACKEND_URL}/reader/items/${itemId}/sync${suffix}`,
        {
            method: "POST",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error(await readApiError(res, "Failed to sync reader item"));
    }
    return res.json();
}

export async function getReaderChapterBlocks(
    itemId: number,
    chapterId: number,
    options?: { targetLang?: string; style?: TranslationStyle },
): Promise<ReaderChapterBlocksResponse> {
    const params = new URLSearchParams();
    if (options?.targetLang) {
        params.set("target_lang", options.targetLang);
        params.set("style", options.style ?? "standard");
    }
    const suffix = params.size > 0 ? `?${params.toString()}` : "";
    const res = await fetch(
        `${BACKEND_URL}/reader/items/${itemId}/chapters/${chapterId}/blocks${suffix}`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to fetch reader chapter blocks"),
        );
    }
    return res.json();
}

export async function getReadingProgress(
    itemId: number,
): Promise<ReadingProgressRead> {
    const res = await fetch(`${BACKEND_URL}/reader/items/${itemId}/progress`, {
        cache: "no-store",
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to fetch reading progress"),
        );
    }
    return res.json();
}

export async function saveReadingProgress(
    itemId: number,
    payload: ReadingProgressUpdate,
): Promise<ReadingProgressRead> {
    const res = await fetch(`${BACKEND_URL}/reader/items/${itemId}/progress`, {
        method: "PUT",
        headers: {
            "Content-Type": "application/json",
            ...getAuthHeaders(),
        },
        body: JSON.stringify(payload),
    });
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to save reading progress"),
        );
    }
    return res.json();
}

// ---------------------------------------------------------------------------
// Reader Translation Engine (v0.3.0 M3)
// ---------------------------------------------------------------------------

export async function getTranslationStatus(): Promise<TranslationStatusResponse> {
    const res = await fetch(`${BACKEND_URL}/reader/translation/status`, {
        cache: "no-store",
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to fetch translation status"),
        );
    }
    return res.json();
}

export async function streamChapterTranslation(
    itemId: number,
    chapterId: number,
    payload: {
        block_ids: number[];
        target_lang: string;
        style: TranslationStyle;
        force?: boolean;
    },
    options: {
        signal?: AbortSignal;
        onEvent: (event: TranslateStreamEvent) => void;
    },
): Promise<void> {
    const res = await fetch(
        `${BACKEND_URL}/reader/items/${itemId}/chapters/${chapterId}/translate-stream`,
        {
            method: "POST",
            cache: "no-store",
            signal: options.signal,
            headers: {
                "Content-Type": "application/json",
                ...getAuthHeaders(),
            },
            body: JSON.stringify(payload),
        },
    );
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to stream chapter translation"),
        );
    }
    if (!res.body) {
        throw new Error("Translation stream is unavailable in this browser");
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    const dispatchFrame = (frame: string) => {
        let frameEvent = "message";
        const dataLines: string[] = [];
        for (const rawLine of frame.split(/\r?\n/)) {
            const line = rawLine.endsWith("\r")
                ? rawLine.slice(0, -1)
                : rawLine;
            if (!line || line.startsWith(":")) continue;
            const colon = line.indexOf(":");
            const field = colon === -1 ? line : line.slice(0, colon);
            let value = colon === -1 ? "" : line.slice(colon + 1);
            if (value.startsWith(" ")) value = value.slice(1);
            if (field === "event") {
                frameEvent = value.trim();
            } else if (field === "data") {
                dataLines.push(value);
            }
        }
        if (dataLines.length === 0) return;
        let parsed: unknown;
        try {
            parsed = JSON.parse(dataLines.join("\n"));
        } catch {
            return;
        }
        if (typeof parsed !== "object" || parsed === null) return;
        const payloadObject = parsed as Record<string, unknown>;
        const eventName =
            frameEvent !== "message"
                ? frameEvent
                : typeof payloadObject.event === "string"
                  ? payloadObject.event
                  : "message";
        options.onEvent({
            ...payloadObject,
            event: eventName,
        } as TranslateStreamEvent);
    };

    try {
        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            let separator = /\r?\n\r?\n/.exec(buffer);
            while (separator) {
                const frame = buffer.slice(0, separator.index);
                buffer = buffer.slice(
                    separator.index + separator[0].length,
                );
                dispatchFrame(frame);
                separator = /\r?\n\r?\n/.exec(buffer);
            }
        }
        buffer += decoder.decode();
        if (buffer.trim()) dispatchFrame(buffer);
    } finally {
        try {
            await reader.cancel();
        } catch {
            // The stream is already closed or the fetch was aborted.
        }
    }
}

export async function saveBlockTranslation(
    blockId: number,
    payload: {
        translated_text: string;
        target_lang: string;
        style: TranslationStyle;
    },
): Promise<BlockTranslationRead> {
    const res = await fetch(
        `${BACKEND_URL}/reader/blocks/${blockId}/translation`,
        {
            method: "PUT",
            headers: {
                "Content-Type": "application/json",
                ...getAuthHeaders(),
            },
            body: JSON.stringify(payload),
        },
    );
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to save block translation"),
        );
    }
    return res.json();
}

export async function createTranslationJob(
    itemId: number,
    payload: {
        chapter_id?: number | null;
        target_lang: string;
        style: TranslationStyle;
        skip_references?: boolean;
        skip_user_edited?: boolean;
        dry_run?: boolean;
    },
): Promise<TranslationJobRead | TranslationJobEstimate> {
    const res = await fetch(
        `${BACKEND_URL}/reader/items/${itemId}/translate-jobs`,
        {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                ...getAuthHeaders(),
            },
            body: JSON.stringify(payload),
        },
    );
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to create translation job"),
        );
    }
    return res.json();
}

export async function getTranslationJobs(
    itemId: number,
): Promise<TranslationJobRead[]> {
    const res = await fetch(
        `${BACKEND_URL}/reader/items/${itemId}/translate-jobs`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to fetch translation jobs"),
        );
    }
    return res.json();
}

export async function cancelTranslationJob(
    jobId: number,
): Promise<TranslationJobRead> {
    const res = await fetch(
        `${BACKEND_URL}/reader/translate-jobs/${jobId}/cancel`,
        {
            method: "POST",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to cancel translation job"),
        );
    }
    return res.json();
}

export async function getGlossaryTerms(
    searchSpaceId: number,
    readerItemId?: number | null,
): Promise<GlossaryTermRead[]> {
    const params = new URLSearchParams({
        search_space_id: String(searchSpaceId),
    });
    if (typeof readerItemId === "number") {
        params.set("reader_item_id", String(readerItemId));
    }
    const res = await fetch(
        `${BACKEND_URL}/reader/glossary?${params.toString()}`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to fetch glossary terms"),
        );
    }
    return res.json();
}

export async function createGlossaryTerm(payload: {
    search_space_id: number;
    reader_item_id?: number | null;
    source_term: string;
    target_term: string;
    notes?: string | null;
}): Promise<GlossaryTermRead> {
    const res = await fetch(`${BACKEND_URL}/reader/glossary`, {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
            ...getAuthHeaders(),
        },
        body: JSON.stringify(payload),
    });
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to create glossary term"),
        );
    }
    return res.json();
}

export async function deleteGlossaryTerm(
    termId: number,
): Promise<{ message: string; term_id: number }> {
    const res = await fetch(`${BACKEND_URL}/reader/glossary/${termId}`, {
        method: "DELETE",
        headers: getAuthHeaders(),
    });
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to delete glossary term"),
        );
    }
    return res.json();
}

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

import { apiFetch as fetch, BACKEND_URL, getAuthHeaders, readApiError } from "./client";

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

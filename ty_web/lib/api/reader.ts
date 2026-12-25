import { apiFetch as fetch, BACKEND_URL, getAuthHeaders, readApiError } from "./client";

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
    preserved_annotations?: number;
    orphaned_annotations?: number;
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
    can_retry_paid?: boolean;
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

export type ReaderAnnotationColor =
    | "amber"
    | "emerald"
    | "sky"
    | "rose"
    | "violet";

export type ReaderAnnotationKind =
    | "note"
    | "evidence"
    | "claim"
    | "counterpoint"
    | "question"
    | "lore"
    | "foreshadow"
    | "quote";

export interface ReaderAnnotationRead {
    id: number;
    search_space_id: number;
    reader_item_id: number;
    chapter_id: number | null;
    block_id: number | null;
    created_by_id?: string | null;
    target_side: "source" | "translation";
    target_lang: string | null;
    translation_style: string | null;
    quote_text: string;
    content_hash: string;
    start_offset: number | null;
    end_offset: number | null;
    color: ReaderAnnotationColor;
    kind: ReaderAnnotationKind;
    note_text: string;
    tags: string[];
    is_orphaned: boolean;
    created_at?: string | null;
    updated_at?: string | null;
    item_title?: string | null;
    item_source_type?: string | null;
    chapter_title?: string | null;
    locator?: Record<string, unknown> | null;
}

export interface ReaderAnnotationListResponse {
    items: ReaderAnnotationRead[];
    total: number;
}

export interface ReaderAnnotationCreateInput {
    block_id: number;
    target_side?: "source" | "translation";
    target_lang?: string | null;
    translation_style?: string | null;
    quote_text: string;
    start_offset?: number | null;
    end_offset?: number | null;
    color?: ReaderAnnotationColor;
    kind?: ReaderAnnotationKind;
    note_text?: string;
    tags?: string[];
}

export interface ReaderAnnotationUpdateInput {
    color?: ReaderAnnotationColor;
    kind?: ReaderAnnotationKind;
    note_text?: string;
    tags?: string[];
    quote_text?: string;
}

export interface ReaderCitationNeighbor {
    block_id: number;
    order_index: number;
    source_text: string;
}

export interface ReaderCitationResolved {
    reader_item_id: number;
    item_title: string;
    item_author?: string | null;
    source_type: string;
    format: string;
    chapter_id: number | null;
    chapter_title: string | null;
    block_id: number | null;
    order_index: number | null;
    source_text: string;
    translation?: BlockTranslationRead | null;
    neighbors: ReaderCitationNeighbor[];
    annotations: ReaderAnnotationRead[];
    locator: Record<string, unknown>;
    is_orphaned: boolean;
}

export async function getItemAnnotations(
    itemId: number,
    options?: {
        chapterId?: number | null;
        kind?: string;
        tag?: string;
        q?: string;
        includeOrphaned?: boolean;
    },
): Promise<ReaderAnnotationListResponse> {
    const params = new URLSearchParams();
    if (typeof options?.chapterId === "number") {
        params.set("chapter_id", String(options.chapterId));
    }
    if (options?.kind) params.set("kind", options.kind);
    if (options?.tag) params.set("tag", options.tag);
    if (options?.q) params.set("q", options.q);
    if (typeof options?.includeOrphaned === "boolean") {
        params.set("include_orphaned", String(options.includeOrphaned));
    }
    const suffix = params.size > 0 ? `?${params.toString()}` : "";
    const res = await fetch(
        `${BACKEND_URL}/reader/items/${itemId}/annotations${suffix}`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to fetch reader annotations"),
        );
    }
    return res.json();
}

export async function getSpaceAnnotations(
    searchSpaceId: number,
    options?: {
        readerItemId?: number | null;
        kind?: string;
        tag?: string;
        q?: string;
        includeOrphaned?: boolean;
        limit?: number;
        offset?: number;
    },
): Promise<ReaderAnnotationListResponse> {
    const params = new URLSearchParams({
        search_space_id: String(searchSpaceId),
    });
    if (typeof options?.readerItemId === "number") {
        params.set("reader_item_id", String(options.readerItemId));
    }
    if (options?.kind) params.set("kind", options.kind);
    if (options?.tag) params.set("tag", options.tag);
    if (options?.q) params.set("q", options.q);
    if (typeof options?.includeOrphaned === "boolean") {
        params.set("include_orphaned", String(options.includeOrphaned));
    }
    if (typeof options?.limit === "number") {
        params.set("limit", String(options.limit));
    }
    if (typeof options?.offset === "number") {
        params.set("offset", String(options.offset));
    }
    const res = await fetch(
        `${BACKEND_URL}/reader/annotations?${params.toString()}`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to fetch space annotations"),
        );
    }
    return res.json();
}

export async function createItemAnnotation(
    itemId: number,
    payload: ReaderAnnotationCreateInput,
): Promise<ReaderAnnotationRead> {
    const res = await fetch(
        `${BACKEND_URL}/reader/items/${itemId}/annotations`,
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
            await readApiError(res, "Failed to create reader annotation"),
        );
    }
    return res.json();
}

export async function updateReaderAnnotation(
    annotationId: number,
    payload: ReaderAnnotationUpdateInput,
): Promise<ReaderAnnotationRead> {
    const res = await fetch(
        `${BACKEND_URL}/reader/annotations/${annotationId}`,
        {
            method: "PATCH",
            headers: {
                "Content-Type": "application/json",
                ...getAuthHeaders(),
            },
            body: JSON.stringify(payload),
        },
    );
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to update reader annotation"),
        );
    }
    return res.json();
}

export async function deleteReaderAnnotation(
    annotationId: number,
): Promise<void> {
    const res = await fetch(
        `${BACKEND_URL}/reader/annotations/${annotationId}`,
        {
            method: "DELETE",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to delete reader annotation"),
        );
    }
}

export async function resolveReaderCitation(params: {
    searchSpaceId: number;
    readerItemId: number;
    blockId?: number | null;
    annotationId?: number | null;
    targetLang?: string | null;
    translationStyle?: string | null;
}): Promise<ReaderCitationResolved> {
    const query = new URLSearchParams({
        search_space_id: String(params.searchSpaceId),
        reader_item_id: String(params.readerItemId),
    });
    if (typeof params.blockId === "number") {
        query.set("block_id", String(params.blockId));
    }
    if (typeof params.annotationId === "number") {
        query.set("annotation_id", String(params.annotationId));
    }
    if (params.targetLang) {
        query.set("target_lang", params.targetLang);
    }
    if (params.translationStyle) {
        query.set("translation_style", params.translationStyle);
    }
    const res = await fetch(
        `${BACKEND_URL}/reader/citations/resolve?${query.toString()}`,
        {
            cache: "no-store",
            headers: getAuthHeaders(),
        },
    );
    if (!res.ok) {
        throw new Error(
            await readApiError(res, "Failed to resolve reader citation"),
        );
    }
    return res.json();
}

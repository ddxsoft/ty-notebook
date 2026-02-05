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
        throw new Error("Failed to create note");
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

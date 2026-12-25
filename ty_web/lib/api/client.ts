export const BACKEND_URL = "/api/backend";

export type LocalSession = { instance_id: string; user_id: string; access_token: string };
let instance: string | null = null;
let session: LocalSession | null = null;

export function configureSession(id: string | null, value: LocalSession | null) {
    instance = id;
    session = value;
}

export function isLocal() {
    return instance !== null;
}

export function spaceKey() {
    return session ? `active_search_space_id:${session.instance_id}:${session.user_id}` : "active_search_space_id";
}

export function getAuthToken(): string | null {
    if (isLocal()) return session?.access_token ?? null;
    return typeof window === "undefined" ? null : localStorage.getItem("auth_token");
}

export async function apiFetch(input: RequestInfo | URL, init?: RequestInit) {
    const active = session;
    const response = await globalThis.fetch(input, init);
    if (response.status === 401 && active && session === active) {
        sessionStorage.removeItem("ty:local:" + instance);
        session = null;
        window.dispatchEvent(new Event("ty:expired"));
    }
    return response;
}

export function getAuthHeaders(): HeadersInit {
    const token = getAuthToken();
    return token ? { Authorization: `Bearer ${token}` } : {};
}

export async function readApiError(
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
            if (
                typeof data.detail === "object" &&
                data.detail !== null &&
                typeof (data.detail as { message?: unknown }).message ===
                    "string"
            ) {
                return (data.detail as { message: string }).message;
            }
        } catch {
            return text;
        }
    }
    return fallback;
}

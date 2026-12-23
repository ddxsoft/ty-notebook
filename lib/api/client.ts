export const BACKEND_URL = "/api/backend";

export function getAuthToken(): string | null {
    if (typeof window !== "undefined") {
        const stored = window.localStorage.getItem("auth_token");
        if (stored) {
            return stored;
        }
    }
    return process.env.NEXT_PUBLIC_AUTH_TOKEN || null;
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

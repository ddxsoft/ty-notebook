/**
 * Resolve the backend API base at request time. Never cache the value at
 * module scope: the same built Web artifact must serve different instances.
 */
export function backendApiBase(raw: string | undefined = process.env.BACKEND_URL): URL {
    const value = raw?.trim()
    if (!value) {
        throw new Error("BACKEND_URL is required for this Web instance")
    }
    const base = new URL(value)
    if (base.protocol !== "http:" && base.protocol !== "https:") {
        throw new Error("BACKEND_URL must use http or https")
    }
    base.hash = ""
    base.search = ""
    const path = base.pathname.replace(/\/+$/, "")
    base.pathname = path.endsWith("/api/v1") ? path : `${path}/api/v1`
    return base
}

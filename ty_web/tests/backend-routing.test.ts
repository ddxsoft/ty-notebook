// @vitest-environment node
import { NextRequest } from "next/server"
import { afterEach, describe, expect, it, vi } from "vitest"

import { GET, POST } from "@/app/api/backend/[...path]/route"
import { POST as chatPOST } from "@/app/api/chat/route"
import { getAuthToken } from "@/lib/api/client"
import { backendApiBase } from "@/lib/server/backend-url"

const originalBackend = process.env.BACKEND_URL
const originalToken = process.env.NEXT_PUBLIC_AUTH_TOKEN

function context(path: string[]) {
    return { params: Promise.resolve({ path }) }
}

afterEach(() => {
    vi.restoreAllMocks()
    if (originalBackend === undefined) delete process.env.BACKEND_URL
    else process.env.BACKEND_URL = originalBackend
    if (originalToken === undefined) delete process.env.NEXT_PUBLIC_AUTH_TOKEN
    else process.env.NEXT_PUBLIC_AUTH_TOKEN = originalToken
})

describe("runtime backend routing", () => {
    it("resolves REST and SSE from the same request-time backend", () => {
        process.env.BACKEND_URL = "http://127.0.0.1:8101/"
        const rest = backendApiBase()
        const withPrefix = backendApiBase("http://127.0.0.1:8101/api/v1/")
        expect(rest.origin).toBe("http://127.0.0.1:8101")
        expect(rest.pathname).toBe("/api/v1")
        expect(withPrefix.pathname).toBe("/api/v1")
        expect(withPrefix.toString().match(/\/api\/v1/g)).toHaveLength(1)
        process.env.BACKEND_URL = "http://127.0.0.1:8102/api/v1"
        const switched = backendApiBase()
        expect(switched.origin).toBe("http://127.0.0.1:8102")
        expect(switched.pathname).toBe("/api/v1")
        delete process.env.BACKEND_URL
        expect(() => backendApiBase()).toThrow("BACKEND_URL")
    })

    it("forwards method, query, multi-segment path, upload, auth and errors", async () => {
        process.env.BACKEND_URL = "http://127.0.0.1:8101"
        const fetchMock = vi
            .spyOn(globalThis, "fetch")
            .mockResolvedValueOnce(
                new Response(JSON.stringify({ ok: true }), {
                    status: 201,
                    headers: { "content-type": "application/json", "set-cookie": "sid=a; Path=/" },
                }),
            )
            .mockResolvedValueOnce(new Response("denied", { status: 418 }))
        const body = new Uint8Array([0, 1, 2, 255])
        const request = new NextRequest(
            "http://localhost:8081/api/backend/documents/upload?page=2&q=hello+world",
            {
                method: "POST",
                headers: {
                    authorization: "Bearer instance-a-token",
                    cookie: "session=a",
                    "content-type": "application/octet-stream",
                },
                body,
            },
        )
        const response = await POST(request, context(["documents", "upload"]))
        expect(fetchMock).toHaveBeenCalledTimes(1)
        const [target, init] = fetchMock.mock.calls[0] as [URL, RequestInit]
        expect(target.origin).toBe("http://127.0.0.1:8101")
        expect(target.pathname).toBe("/api/v1/documents/upload")
        expect(target.searchParams.get("page")).toBe("2")
        expect(target.searchParams.get("q")).toBe("hello world")
        expect(init.method).toBe("POST")
        expect(new Headers(init.headers).get("authorization")).toBe("Bearer instance-a-token")
        expect(new Headers(init.headers).get("cookie")).toBe("session=a")
        expect(init.signal).toBe(request.signal)
        expect(Array.from(new Uint8Array(init.body as ArrayBuffer))).toEqual(Array.from(body))
        expect(response.status).toBe(201)
        expect(response.headers.get("set-cookie")).toContain("sid=a")
        expect(await response.json()).toEqual({ ok: true })

        const error = await POST(
            new NextRequest("http://localhost:8081/api/backend/fail", { method: "POST", body: "x" }),
            context(["fail"]),
        )
        expect(error.status).toBe(418)
        expect(await error.text()).toBe("denied")
    })

    it("streams binary downloads without transforming bytes", async () => {
        process.env.BACKEND_URL = "http://127.0.0.1:8101/api/v1"
        const payload = new Uint8Array([37, 80, 68, 70, 0, 255, 128])
        vi.spyOn(globalThis, "fetch").mockResolvedValue(
            new Response(payload, {
                headers: {
                    "content-type": "application/pdf",
                    "content-disposition": 'attachment; filename="book.pdf"',
                    "content-length": String(payload.length),
                },
            }),
        )
        const response = await GET(
            new NextRequest("http://localhost:8081/api/backend/books/export/download"),
            context(["books", "export", "download"]),
        )
        expect(response.headers.get("content-type")).toBe("application/pdf")
        expect(response.headers.get("content-disposition")).toContain("book.pdf")
        expect(new Uint8Array(await response.arrayBuffer())).toEqual(payload)
    })

    it("does not cache or aggregate SSE and cancels upstream on disconnect", async () => {
        process.env.BACKEND_URL = "http://127.0.0.1:8101"
        let upstreamCancelled = false
        const encoder = new TextEncoder()
        const upstream = new ReadableStream<Uint8Array>({
            start(controller) {
                controller.enqueue(encoder.encode("data: first-frame\n\n"))
            },
            cancel() {
                upstreamCancelled = true
            },
        })
        vi.spyOn(globalThis, "fetch").mockResolvedValue(
            new Response(upstream, {
                headers: { "content-type": "text/event-stream", "cache-control": "private" },
            }),
        )
        const request = new NextRequest("http://localhost:8081/api/backend/new_chat", {
            headers: { accept: "text/event-stream" },
        })
        const response = await GET(request, context(["new_chat"]))
        expect(response.headers.get("content-type")).toContain("text/event-stream")
        expect(response.headers.get("cache-control")).toBe("no-cache, no-transform")
        expect(response.headers.get("x-accel-buffering")).toBe("no")
        const reader = response.body!.getReader()
        const first = await Promise.race([
            reader.read(),
            new Promise<never>((_, reject) =>
                setTimeout(() => reject(new Error("SSE was buffered")), 500),
            ),
        ])
        expect(new TextDecoder().decode(first.value)).toContain("data: first-frame")
        await reader.cancel("client disconnected")
        await new Promise((resolve) => setTimeout(resolve, 0))
        expect(upstreamCancelled).toBe(true)
    })

    it("switches target without rebuild and never injects a public dev token", async () => {
        process.env.NEXT_PUBLIC_AUTH_TOKEN = "must-not-be-used"
        expect(getAuthToken()).toBeNull()
        const fetchMock = vi
            .spyOn(globalThis, "fetch")
            .mockImplementation(async () => new Response("ok", { status: 200 }))
        for (const origin of ["http://127.0.0.1:8101", "http://127.0.0.1:8102"]) {
            process.env.BACKEND_URL = origin
            const response = await GET(
                new NextRequest("http://localhost:8081/api/backend/status"),
                context(["status"]),
            )
            expect(response.status).toBe(200)
            const [target] = fetchMock.mock.calls.at(-1) as [URL, RequestInit]
            expect(target.origin).toBe(origin)
        }

        fetchMock.mockClear()
        fetchMock.mockResolvedValue(
            new Response("data: [DONE]\n\n", { headers: { "content-type": "text/event-stream" } }),
        )
        process.env.BACKEND_URL = "http://127.0.0.1:8103/api/v1"
        const chat = await chatPOST(
            new NextRequest("http://localhost:8081/api/chat", {
                method: "POST",
                headers: { "content-type": "application/json" },
                body: JSON.stringify({
                    messages: [{ role: "user", content: "hello" }],
                    chat_id: 7,
                    search_space_id: 1,
                }),
            }),
        )
        expect(chat.status).toBe(200)
        const [target, init] = fetchMock.mock.calls[0] as [URL, RequestInit]
        expect(target.toString()).toBe("http://127.0.0.1:8103/api/v1/new_chat")
        expect(new Headers(init.headers).get("authorization")).toBeNull()
    })
})

import { NextRequest, NextResponse } from "next/server"

import { backendApiBase } from "@/lib/server/backend-url"

export const dynamic = "force-dynamic"
export const runtime = "nodejs"

const HOP_BY_HOP = new Set([
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
])

type RouteContext = { params: Promise<{ path: string[] }> }

function upstreamUrl(request: NextRequest, path: string[]): URL {
    const base = backendApiBase()
    const encoded = path.map((segment) => encodeURIComponent(segment)).join("/")
    const target = new URL(base)
    target.pathname = `${base.pathname.replace(/\/$/, "")}/${encoded}`
    target.search = request.nextUrl.search
    return target
}

function responseHeaders(upstream: Response): Headers {
    const headers = new Headers(upstream.headers)
    for (const name of HOP_BY_HOP) headers.delete(name)
    // fetch has already decoded the body; forwarding content-encoding would
    // make the browser decode it a second time.
    headers.delete("content-encoding")
    if (headers.get("content-type")?.includes("text/event-stream")) {
        headers.set("cache-control", "no-cache, no-transform")
        headers.set("x-accel-buffering", "no")
    }
    return headers
}

async function proxy(request: NextRequest, context: RouteContext): Promise<Response> {
    try {
        const { path } = await context.params
        const target = upstreamUrl(request, path)
        const headers = new Headers(request.headers)
        for (const name of HOP_BY_HOP) headers.delete(name)
        if (path.join("/") === "local/session/exchange") {
            // Next adds proxy metadata. The API checks its direct peer and the original Origin.
            for (const name of ["forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto"]) headers.delete(name)
            if (request.headers.get("host") !== new URL(request.headers.get("origin") || "http://invalid").host)
                return new Response(null, {status: 403})
        }
        const method = request.method.toUpperCase()
        const init: RequestInit = {
            method,
            headers,
            redirect: "manual",
            cache: "no-store",
            signal: request.signal,
        }
        if (method !== "GET" && method !== "HEAD") {
            init.body = await request.arrayBuffer()
        }
        const upstream = await fetch(target, init)
        const responseInit: ResponseInit = {
            status: upstream.status,
            statusText: upstream.statusText,
            headers: responseHeaders(upstream),
        }
        if (!upstream.body) return new Response(null, responseInit)

        const reader = upstream.body.getReader()
        const stream = new ReadableStream<Uint8Array>({
            async pull(controller) {
                try {
                    const { done, value } = await reader.read()
                    if (done) {
                        controller.close()
                    } else if (value) {
                        controller.enqueue(value)
                    }
                } catch (error) {
                    if (request.signal.aborted) {
                        controller.close()
                    } else {
                        controller.error(error)
                    }
                }
            },
            cancel(reason) {
                return reader.cancel(reason)
            },
        })
        return new Response(stream, responseInit)
    } catch (error) {
        if (request.signal.aborted) return new Response(null, { status: 499 })
        const missing = error instanceof Error && error.message.includes("BACKEND_URL")
        return NextResponse.json(
            {
                detail: missing
                    ? "Backend target is not configured for this Web instance"
                    : "Backend target is unavailable",
            },
            { status: missing ? 503 : 502 },
        )
    }
}

export const GET = proxy
export const POST = proxy
export const PUT = proxy
export const PATCH = proxy
export const DELETE = proxy
export const HEAD = proxy
export const OPTIONS = proxy

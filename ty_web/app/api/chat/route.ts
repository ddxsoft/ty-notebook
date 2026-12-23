import { NextRequest, NextResponse } from 'next/server';

export const runtime = 'edge';

type IncomingMessage = {
    role: string;
    content: unknown;
};

type IncomingPayload = {
    messages?: IncomingMessage[];
    search_space_id?: number;
    chat_id?: number;
    mentioned_document_ids?: number[];
};

function isAbortError(error: unknown): boolean {
    return (
        typeof error === 'object' &&
        error !== null &&
        'name' in error &&
        ['AbortError', 'TimeoutError'].includes(
            String((error as { name?: unknown }).name),
        )
    );
}

export async function POST(req: NextRequest) {
    try {
        const { messages, search_space_id, chat_id, mentioned_document_ids } =
            (await req.json()) as IncomingPayload;

        if (!messages || messages.length === 0) {
            return new NextResponse('No messages provided', { status: 400 });
        }

        const lastMessage = messages[messages.length - 1];
        const userQuery =
            typeof lastMessage.content === 'string'
                ? lastMessage.content
                : JSON.stringify(lastMessage.content ?? '');

        if (chat_id === undefined || chat_id === null) {
            return new NextResponse('Missing chat_id', { status: 400 });
        }
        const chatId = Number(chat_id);
        if (Number.isNaN(chatId)) {
            return new NextResponse('Invalid chat_id', { status: 400 });
        }

        const backendUrl = process.env.BACKEND_URL || 'http://localhost:8000';
        const apiBaseUrl = backendUrl.endsWith('/api/v1')
            ? backendUrl
            : `${backendUrl}/api/v1`;

        const cookie = req.headers.get('cookie');
        const authHeader = req.headers.get('authorization')
            || (process.env.NEXT_PUBLIC_AUTH_TOKEN
                ? `Bearer ${process.env.NEXT_PUBLIC_AUTH_TOKEN}`
                : undefined);

        const response = await fetch(`${apiBaseUrl}/new_chat`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                ...(cookie ? { 'Cookie': cookie } : {}),
                ...(authHeader ? { 'Authorization': authHeader } : {}),
            },
            body: JSON.stringify({
                chat_id: chatId,
                user_query: userQuery,
                search_space_id: search_space_id || 1,
                messages: messages.map((m) => ({
                    role: m.role, // "user" or "assistant"
                    content: m.content,
                })),
                mentioned_document_ids:
                    Array.isArray(mentioned_document_ids) && mentioned_document_ids.length > 0
                        ? mentioned_document_ids
                        : undefined,
            }),
            // Forward browser aborts so FastAPI cancels the LangGraph run and
            // any in-flight ZenKB HTTP request (releasing rerank GPU work).
            signal: req.signal,
        });

        if (!response.ok) {
            const error = await response.text();
            console.error("Backend error:", error);
            return new NextResponse(error, { status: response.status });
        }

        if (!response.body) {
            return new NextResponse('Empty response body', { status: 500 });
        }

        const wantsSSE = req.headers.get('accept')?.includes('text/event-stream') ?? false;

        if (wantsSSE) {
            const reader = response.body.getReader();
            const stream = new ReadableStream<Uint8Array>({
                async start(controller) {
                    try {
                        while (true) {
                            const { done, value } = await reader.read();
                            if (done) {
                                controller.close();
                                return;
                            }
                            if (value) {
                                controller.enqueue(value);
                            }
                        }
                    } catch (error) {
                        if (isAbortError(error)) {
                            try {
                                controller.close();
                            } catch {
                                // The client already closed its side of the stream.
                            }
                        } else {
                            controller.error(error);
                        }
                    }
                },
                cancel() {
                    return reader.cancel();
                },
            });

            return new NextResponse(stream, {
                headers: {
                    'Content-Type': 'text/event-stream; charset=utf-8',
                    'Cache-Control': 'no-cache, no-transform',
                    'Connection': 'keep-alive',
                    'X-Accel-Buffering': 'no',
                },
            });
        }

        // Backwards-compatible `text/plain` branch for older clients.
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        const encoder = new TextEncoder();
        let buffer = '';

        const stream = new ReadableStream<Uint8Array>({
            async start(controller) {
                const flushBuffer = (text: string) => {
                    const blocks = text.split("\n\n");
                    const remainder = blocks.pop() ?? "";
                    for (const block of blocks) {
                        const lines = block.split("\n");
                        for (const line of lines) {
                            const trimmed = line.trim();
                            if (!trimmed.startsWith("data:")) {
                                continue;
                            }
                            const payload = trimmed.slice(5).trim();
                            if (!payload) {
                                continue;
                            }
                            if (payload === "[DONE]") {
                                void reader.cancel().catch(() => undefined);
                                controller.close();
                                return { done: true, remainder: "" };
                            }
                            try {
                                const parsed = JSON.parse(payload);
                                if (parsed.type === "text-delta" && parsed.delta) {
                                    controller.enqueue(encoder.encode(parsed.delta));
                                } else if (parsed.type === "error" && parsed.errorText) {
                                    controller.enqueue(
                                        encoder.encode(`\n[Error] ${parsed.errorText}\n`),
                                    );
                                }
                            } catch (error) {
                                console.error("Failed to parse SSE payload", error);
                            }
                        }
                    }
                    return { done: false, remainder };
                };

                try {
                    while (true) {
                        const { done, value } = await reader.read();
                        if (done) {
                            break;
                        }
                        buffer += decoder.decode(value, { stream: true });
                        const result = flushBuffer(buffer);
                        buffer = result.remainder;
                        if (result.done) {
                            return;
                        }
                    }

                    if (buffer.trim()) {
                        flushBuffer(buffer);
                    }
                    controller.close();
                } catch (error) {
                    if (isAbortError(error)) {
                        try {
                            controller.close();
                        } catch {
                            // The client already closed its side of the stream.
                        }
                    } else {
                        controller.error(error);
                    }
                }
            },
            cancel() {
                return reader.cancel();
            },
        });

        return new NextResponse(stream, {
            headers: {
                'Content-Type': 'text/plain; charset=utf-8',
                'Cache-Control': 'no-cache',
            },
        });

    } catch (error) {
        if (isAbortError(error)) {
            return new NextResponse(null, { status: 499 });
        }
        console.error('Proxy error:', error);
        return new NextResponse('Internal Server Error', { status: 500 });
    }
}

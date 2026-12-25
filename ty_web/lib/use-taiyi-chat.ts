"use client";

import { apiFetch as fetch } from "./api/client";
import * as React from "react";

import {
    getAuthToken,
    type ZenKBCitationEntry,
    type ZenKBMetrics,
} from "./api";

export interface ThinkingStep {
    id: string;
    title: string;
    status: "pending" | "in_progress" | "completed";
    items: string[];
    summary?: string;
}

export interface TaiyiChatMessage {
    id: string;
    role: "user" | "assistant" | "system";
    content: string;
    createdAt: Date;
    citations?: Record<string, ZenKBCitationEntry>;
    zenkbMetrics?: ZenKBMetrics[];
    thinkingSteps?: ThinkingStep[];
    warnings?: string[];
}

export interface RawHistoryMessage {
    id?: number | string;
    role?: string;
    content?: unknown;
    created_at?: string;
    createdAt?: string;
}

export interface SendMessageOptions {
    query: string;
    searchSpaceId: number;
    chatId: number;
    mentionedDocumentIds?: number[];
    /** v0.4.0 book studio: bind this turn to a book/chapter (writing mode). */
    bookId?: number;
    chapterId?: number;
}

interface RawSseEvent {
    type?: string;
    delta?: string;
    errorText?: string;
    data?: unknown;
}

interface RawThinkingStepData {
    id?: unknown;
    title?: unknown;
    status?: unknown;
    items?: unknown;
}

interface RawSubagentStatusData {
    name?: unknown;
    status?: unknown;
    summary?: unknown;
    call_id?: unknown;
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === "object" && value !== null && !Array.isArray(value);
}

function generateId(): string {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
        return crypto.randomUUID();
    }
    return `msg-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

function isAbortError(error: unknown): boolean {
    return (
        typeof error === "object" &&
        error !== null &&
        "name" in error &&
        (error as { name?: unknown }).name === "AbortError"
    );
}

function textFromContentBlocks(blocks: unknown[]): string {
    let text = "";
    for (const block of blocks) {
        if (typeof block === "string") {
            text += block;
            continue;
        }
        if (isRecord(block) && block.type === "text" && typeof block.text === "string") {
            text += block.text;
        }
    }
    return text;
}

function parseCreatedAt(raw: RawHistoryMessage): Date {
    const value = raw.created_at ?? raw.createdAt;
    if (!value) {
        return new Date();
    }
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? new Date() : parsed;
}

/**
 * Decode a persisted NewChatMessage into the UI model.
 *
 * Supports plain-string content, M3 rich JSONB content
 * (`{ text, citations, zenkb_metrics }`), and legacy content-block arrays.
 */
export function parseHistoryMessage(raw: RawHistoryMessage): TaiyiChatMessage {
    const content = raw.content;
    let text = "";
    let citations: Record<string, ZenKBCitationEntry> | undefined;
    let zenkbMetrics: ZenKBMetrics[] | undefined;

    if (typeof content === "string") {
        text = content;
    } else if (Array.isArray(content)) {
        text = textFromContentBlocks(content);
    } else if (isRecord(content)) {
        if (typeof content.text === "string") {
            text = content.text;
        } else if (typeof content.content === "string") {
            text = content.content;
        }
        if (isRecord(content.citations)) {
            citations = content.citations as Record<string, ZenKBCitationEntry>;
        }
        if (Array.isArray(content.zenkb_metrics)) {
            zenkbMetrics = content.zenkb_metrics.filter(isRecord) as ZenKBMetrics[];
        }
    } else if (content !== null && content !== undefined) {
        text = String(content);
    }

    const role: TaiyiChatMessage["role"] =
        raw.role === "user" || raw.role === "system" || raw.role === "assistant"
            ? raw.role
            : "assistant";

    return {
        id: raw.id !== undefined && raw.id !== null ? String(raw.id) : generateId(),
        role,
        content: text,
        createdAt: parseCreatedAt(raw),
        citations,
        zenkbMetrics,
    };
}

function upsertThinkingStep(
    message: TaiyiChatMessage,
    rawData: unknown,
): TaiyiChatMessage {
    if (!isRecord(rawData)) {
        return message;
    }
    const data = rawData as RawThinkingStepData;
    if (typeof data.id !== "string" || !data.id) {
        return message;
    }
    const existingSteps = message.thinkingSteps ?? [];
    const existing = existingSteps.find((step) => step.id === data.id);
    const rawStatus = data.status;
    const status: ThinkingStep["status"] =
        rawStatus === "pending" ||
        rawStatus === "in_progress" ||
        rawStatus === "completed"
            ? rawStatus
            : existing?.status ?? "in_progress";
    const items = Array.isArray(data.items)
        ? data.items.filter((item): item is string => typeof item === "string")
        : existing?.items ?? [];
    const nextStep: ThinkingStep = {
        id: data.id,
        title:
            typeof data.title === "string"
                ? data.title
                : existing?.title ?? "处理中",
        status,
        items,
    };
    const thinkingSteps = existing
        ? existingSteps.map((step) => (step.id === data.id ? nextStep : step))
        : [...existingSteps, nextStep];
    return { ...message, thinkingSteps };
}

function upsertSubagentStatus(
    message: TaiyiChatMessage,
    rawData: unknown,
): TaiyiChatMessage {
    if (!isRecord(rawData)) {
        return message;
    }
    const data = rawData as RawSubagentStatusData;
    const name = typeof data.name === "string" ? data.name.trim() : "";
    if (!name) {
        return message;
    }

    const callId =
        typeof data.call_id === "string" ? data.call_id.trim() : "";
    const id = callId ? `subagent-${name}-${callId}` : `subagent-${name}`;
    const existingSteps = message.thinkingSteps ?? [];
    const existing = existingSteps.find((step) => step.id === id);
    const rawStatus = data.status;
    const status: ThinkingStep["status"] =
        rawStatus === "completed"
            ? "completed"
            : rawStatus === "running" || rawStatus === "in_progress"
              ? "in_progress"
              : existing?.status ?? "in_progress";
    const rawSummary =
        typeof data.summary === "string" ? data.summary.trim() : "";
    const summary = rawSummary || existing?.summary;
    const nextStep: ThinkingStep = {
        id,
        title: `深度资料调研 (${name})`,
        status,
        items: existing?.items ?? [],
        ...(summary ? { summary } : {}),
    };
    const thinkingSteps = existing
        ? existingSteps.map((step) => (step.id === id ? nextStep : step))
        : [...existingSteps, nextStep];
    return { ...message, thinkingSteps };
}

function applySseEvent(
    message: TaiyiChatMessage,
    event: RawSseEvent,
): TaiyiChatMessage {
    switch (event.type) {
        case "text-delta":
            return typeof event.delta === "string" && event.delta
                ? { ...message, content: message.content + event.delta }
                : message;
        case "data-thinking-step":
            return upsertThinkingStep(message, event.data);
        case "data-subagent-status":
            return upsertSubagentStatus(message, event.data);
        case "data-zenkb-metrics":
            if (isRecord(event.data)) {
                return {
                    ...message,
                    zenkbMetrics: [
                        ...(message.zenkbMetrics ?? []),
                        event.data as ZenKBMetrics,
                    ],
                };
            }
            return message;
        case "data-citation-map": {
            if (
                isRecord(event.data) &&
                isRecord(event.data.entries)
            ) {
                return {
                    ...message,
                    citations: {
                        ...(message.citations ?? {}),
                        ...(event.data.entries as Record<string, ZenKBCitationEntry>),
                    },
                };
            }
            return message;
        }
        case "data-terminal-info": {
            if (
                isRecord(event.data) &&
                event.data.type === "warning" &&
                typeof event.data.text === "string"
            ) {
                return {
                    ...message,
                    warnings: [...(message.warnings ?? []), event.data.text],
                };
            }
            return message;
        }
        default:
            return message;
    }
}

function parseSseFrame(frame: string): "[DONE]" | RawSseEvent | null {
    const dataLines = frame
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trimStart());
    if (dataLines.length === 0) {
        return null;
    }
    const payload = dataLines.join("\n").trim();
    if (!payload) {
        return null;
    }
    if (payload === "[DONE]") {
        return "[DONE]";
    }
    try {
        const parsed: unknown = JSON.parse(payload);
        if (isRecord(parsed)) {
            return parsed as RawSseEvent;
        }
    } catch {
        // Ignore malformed frames from upstream; the stream can continue.
    }
    return null;
}

export function useTaiyiChat() {
    const [messages, setMessages] = React.useState<TaiyiChatMessage[]>([]);
    const [input, setInput] = React.useState("");
    const [isLoading, setIsLoading] = React.useState(false);
    const [error, setError] = React.useState<string | null>(null);
    const abortControllerRef = React.useRef<AbortController | null>(null);

    const stop = React.useCallback(() => {
        abortControllerRef.current?.abort();
        abortControllerRef.current = null;
        setIsLoading(false);
    }, []);

    React.useEffect(() => {
        return () => {
            abortControllerRef.current?.abort();
        };
    }, []);

    const handleInputChange = React.useCallback(
        (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
            setInput(event.target.value);
        },
        [],
    );

    const sendMessage = React.useCallback(async (options: SendMessageOptions) => {
        const query = options.query.trim();
        if (!query || abortControllerRef.current) {
            return;
        }

        const userMessage: TaiyiChatMessage = {
            id: generateId(),
            role: "user",
            content: query,
            createdAt: new Date(),
        };
        const assistantId = generateId();
        const assistantMessage: TaiyiChatMessage = {
            id: assistantId,
            role: "assistant",
            content: "",
            createdAt: new Date(),
            thinkingSteps: [],
            citations: {},
            zenkbMetrics: [],
            warnings: [],
        };
        setMessages((prev) => [...prev, userMessage, assistantMessage]);
        setInput("");
        setError(null);
        setIsLoading(true);

        const controller = new AbortController();
        abortControllerRef.current = controller;

        try {
            const token = getAuthToken();
            const response = await fetch("/api/chat", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    Accept: "text/event-stream",
                    ...(token ? { Authorization: `Bearer ${token}` } : {}),
                },
                body: JSON.stringify({
                    messages: [{ role: "user", content: query }],
                    search_space_id: options.searchSpaceId,
                    chat_id: options.chatId,
                    mentioned_document_ids:
                        options.mentionedDocumentIds &&
                        options.mentionedDocumentIds.length > 0
                            ? options.mentionedDocumentIds
                            : undefined,
                    book_id: options.bookId,
                    chapter_id: options.chapterId,
                }),
                signal: controller.signal,
            });

            if (!response.ok) {
                const detail = await response.text().catch(() => "");
                throw new Error(detail || `请求失败 (${response.status})`);
            }
            if (!response.body) {
                throw new Error("响应体为空");
            }

            const reader = response.body.getReader();
            const decoder = new TextDecoder();
            let buffer = "";
            let finished = false;

            const handleFrame = (rawFrame: string): boolean => {
                const parsed = parseSseFrame(rawFrame);
                if (parsed === null || parsed === "[DONE]") {
                    return parsed === "[DONE]";
                }
                if (parsed.type === "error") {
                    setError(
                        typeof parsed.errorText === "string"
                            ? parsed.errorText
                            : "服务端返回错误",
                    );
                    return false;
                }
                setMessages((prev) =>
                    prev.map((message) =>
                        message.id === assistantId
                            ? applySseEvent(message, parsed)
                            : message,
                    ),
                );
                return false;
            };

            while (!finished) {
                const { done, value } = await reader.read();
                if (done) {
                    break;
                }
                buffer += decoder
                    .decode(value, { stream: true })
                    .replace(/\r\n/g, "\n");
                let boundary = buffer.indexOf("\n\n");
                while (boundary !== -1) {
                    const frame = buffer.slice(0, boundary);
                    buffer = buffer.slice(boundary + 2);
                    if (handleFrame(frame)) {
                        finished = true;
                        break;
                    }
                    boundary = buffer.indexOf("\n\n");
                }
            }

            if (!finished) {
                buffer += decoder.decode().replace(/\r\n/g, "\n");
                if (buffer.trim()) {
                    handleFrame(buffer.trim());
                }
            } else {
                void reader.cancel().catch(() => undefined);
            }
        } catch (err) {
            if (!isAbortError(err)) {
                const message = err instanceof Error ? err.message : "发送消息失败";
                setError(message);
            }
        } finally {
            if (abortControllerRef.current === controller) {
                abortControllerRef.current = null;
                setIsLoading(false);
            }
        }
    }, []);

    return {
        messages,
        setMessages,
        input,
        setInput,
        handleInputChange,
        isLoading,
        error,
        sendMessage,
        stop,
    };
}

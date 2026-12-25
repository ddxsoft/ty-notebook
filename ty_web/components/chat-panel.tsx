"use client"

import * as React from "react"
import {
    AlertTriangle,
    BookPlus,
    Bot,
    Check,
    ChevronDown,
    ChevronRight,
    Circle,
    Loader2,
    Send,
    Sparkles,
    Square,
    User,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { MarkdownViewer } from "@/components/markdown-viewer"
import { CitationDrawer } from "@/components/citation-drawer"
import { SendChatToBookModal } from "@/components/books/send-chat-to-book-modal"
import { ZenKBSpaceSettings } from "@/components/zenkb-space-settings"
import {
    createChatThread,
    getThreadHistory,
    getThreads,
    type ThreadListItem,
    type ZenKBCitationEntry,
    type ZenKBMetrics,
} from "@/lib/api"
import {
    parseHistoryMessage,
    useTaiyiChat,
    type TaiyiChatMessage,
    type ThinkingStep,
} from "@/lib/use-taiyi-chat"

interface ChatPanelProps {
    searchSpaceId: number | null
    selectedDocumentIds: number[]
}

function formatMilliseconds(value: number | null | undefined): string | null {
    if (typeof value !== "number" || !Number.isFinite(value)) {
        return null
    }
    return `${Math.round(value)} ms`
}

function ZenKBMetricsCapsules({ metrics }: { metrics: ZenKBMetrics[] }) {
    if (metrics.length === 0) {
        return null
    }

    return (
        <div className="mb-3 flex flex-wrap items-center gap-2">
            {metrics.map((metric, index) => {
                const degraded = metric.status === "degraded"
                const chips: Array<{ key: string; label: string; amber?: boolean }> = []

                if (typeof metric.hits === "number") {
                    chips.push({ key: "hits", label: `命中 ${metric.hits} 条` })
                }
                if (degraded) {
                    chips.push({ key: "degraded", label: "已降级 RRF", amber: true })
                } else if (metric.reranker_model) {
                    chips.push({
                        key: "reranker",
                        label: `重排 ${metric.reranker_model}`,
                    })
                } else if (metric.ranking_method) {
                    chips.push({
                        key: "ranking",
                        label: `排序 ${metric.ranking_method.toUpperCase()}`,
                    })
                }

                const rerankMs = formatMilliseconds(
                    metric.stage_timings_ms?.rerank_ms,
                )
                if (rerankMs) {
                    chips.push({ key: "rerank-ms", label: `重排 ${rerankMs}` })
                }
                const duration = formatMilliseconds(metric.duration_ms)
                if (duration) {
                    chips.push({ key: "duration", label: `总耗时 ${duration}` })
                }

                return (
                    <div
                        key={`${metric.request_id ?? "metrics"}-${index}`}
                        className={cn(
                            "flex flex-wrap items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] font-medium",
                            degraded
                                ? "border-amber-400/70 bg-amber-50 text-amber-800"
                                : "border-primary/20 bg-primary/5 text-primary",
                        )}
                    >
                        <span className="text-[10px] font-semibold uppercase tracking-[0.16em]">
                            ZenKB
                        </span>
                        {chips.map((chip) => (
                            <span
                                key={chip.key}
                                className={cn(
                                    "rounded-full px-1.5 py-0.5",
                                    chip.amber
                                        ? "bg-amber-200/70 text-amber-900"
                                        : "bg-background/70",
                                )}
                            >
                                {chip.label}
                            </span>
                        ))}
                    </div>
                )
            })}
        </div>
    )
}

function ThinkingStepsPanel({ steps }: { steps: ThinkingStep[] }) {
    const [expanded, setExpanded] = React.useState(true)

    if (steps.length === 0) {
        return null
    }

    return (
        <div className="mb-3 rounded-2xl border border-border/60 bg-muted/30">
            <button
                type="button"
                onClick={() => setExpanded((value) => !value)}
                aria-expanded={expanded}
                className="flex w-full items-center justify-between gap-3 px-3 py-2 text-left"
            >
                <span className="text-xs font-semibold text-muted-foreground">
                    检索与思考过程
                    <span className="ml-1 text-muted-foreground/70">
                        ({steps.length})
                    </span>
                </span>
                {expanded ? (
                    <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
                ) : (
                    <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
                )}
            </button>
            {expanded && (
                <div className="space-y-2 border-t border-border/50 px-3 py-2">
                    {steps.map((step) => {
                        const isSubagent = step.id.startsWith("subagent-")
                        const subagentBadge =
                            step.status === "completed"
                                ? "调研完成"
                                : step.status === "in_progress"
                                  ? "调研中"
                                  : "待调研"
                        return (
                            <div key={step.id} className="text-xs">
                                <div className="flex items-center gap-2 font-medium text-foreground/90">
                                    {step.status === "completed" ? (
                                        <Check className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
                                    ) : step.status === "in_progress" ? (
                                        <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-primary" />
                                    ) : (
                                        <Circle className="h-3 w-3 shrink-0 text-muted-foreground" />
                                    )}
                                    <span className="min-w-0 flex-1 break-words">
                                        {step.title}
                                    </span>
                                    {isSubagent && (
                                        <span
                                            className={cn(
                                                "inline-flex shrink-0 items-center rounded-full border px-1.5 py-0.5 text-[10px] font-semibold",
                                                step.status === "completed"
                                                    ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-700"
                                                    : step.status === "in_progress"
                                                      ? "border-primary/25 bg-primary/10 text-primary"
                                                      : "border-border bg-background text-muted-foreground",
                                            )}
                                        >
                                            {subagentBadge}
                                        </span>
                                    )}
                                </div>
                                {isSubagent && step.summary && (
                                    <p className="mt-1 break-words pl-5 text-[11px] leading-relaxed text-muted-foreground">
                                        {step.summary}
                                    </p>
                                )}
                                {step.items.length > 0 && (
                                    <ul className="mt-1 space-y-0.5 pl-5 text-[11px] text-muted-foreground">
                                        {step.items.map((item, index) => (
                                            <li
                                                key={`${step.id}-item-${index}`}
                                                className="list-disc break-words"
                                            >
                                                {item}
                                            </li>
                                        ))}
                                    </ul>
                                )}
                            </div>
                        )
                    })}
                </div>
            )}
        </div>
    )
}

function AssistantExtras({ message }: { message: TaiyiChatMessage }) {
    const warnings = message.warnings ?? []
    return (
        <>
            <ThinkingStepsPanel steps={message.thinkingSteps ?? []} />
            <ZenKBMetricsCapsules metrics={message.zenkbMetrics ?? []} />
            {warnings.length > 0 && (
                <div className="mb-3 space-y-1">
                    {warnings.map((warning, index) => (
                        <div
                            key={`warning-${index}`}
                            className="flex items-start gap-2 rounded-xl border border-amber-400/60 bg-amber-50 px-3 py-2 text-xs text-amber-800"
                        >
                            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                            <span className="break-words">{warning}</span>
                        </div>
                    ))}
                </div>
            )}
        </>
    )
}

export function ChatPanel({ searchSpaceId, selectedDocumentIds }: ChatPanelProps) {
    const [threadId, setThreadId] = React.useState<number | null>(null)
    const threadIdRef = React.useRef<number | null>(null)
    const [threads, setThreads] = React.useState<ThreadListItem[]>([])
    const [threadsLoading, setThreadsLoading] = React.useState(false)
    const threadPromiseRef = React.useRef<Promise<number> | null>(null)

    React.useEffect(() => {
        threadIdRef.current = threadId
    }, [threadId])

    const {
        messages,
        setMessages,
        input,
        setInput,
        handleInputChange,
        isLoading,
        error,
        sendMessage,
        stop,
    } = useTaiyiChat()
    const [activeCitationId, setActiveCitationId] = React.useState<string | null>(
        null,
    )
    const [activeCitation, setActiveCitation] =
        React.useState<ZenKBCitationEntry | null>(null)
    const [chatToBookMessage, setChatToBookMessage] =
        React.useState<TaiyiChatMessage | null>(null)

    const closeCitation = React.useCallback(() => {
        setActiveCitationId(null)
        setActiveCitation(null)
    }, [])

    const handleCitationClick = React.useCallback(
        (message: TaiyiChatMessage, citationId: string) => {
            setActiveCitationId(citationId)
            setActiveCitation(message.citations?.[citationId] ?? null)
        },
        [],
    )

    const loadThread = React.useCallback(
        async (targetThreadId: number) => {
            stop()
            closeCitation()
            try {
                const history = await getThreadHistory(targetThreadId)
                setThreadId(targetThreadId)
                setMessages(history.messages.map(parseHistoryMessage))
                setInput("")
            } catch (error) {
                console.error("Failed to load thread history", error)
            }
        },
        [closeCitation, setInput, setMessages, stop],
    )

    const refreshThreads = React.useCallback(
        async (autoLoad: boolean = false) => {
            if (!searchSpaceId) return
            setThreadsLoading(true)
            try {
                const result = await getThreads(searchSpaceId)
                const list = [...result.threads, ...result.archived_threads]
                setThreads(list)
                if (autoLoad && !threadIdRef.current && list.length > 0) {
                    await loadThread(list[0].id)
                }
            } catch (error) {
                console.error("Failed to load threads", error)
            } finally {
                setThreadsLoading(false)
            }
        },
        [loadThread, searchSpaceId],
    )

    React.useEffect(() => {
        stop()
        closeCitation()
        setThreadId(null)
        setMessages([])
        setInput("")
    }, [closeCitation, searchSpaceId, setInput, setMessages, stop])

    React.useEffect(() => {
        if (!searchSpaceId) return
        void refreshThreads(true)
    }, [refreshThreads, searchSpaceId])

    const ensureThreadId = React.useCallback(async () => {
        if (threadId) {
            return threadId
        }
        if (threadPromiseRef.current) {
            return threadPromiseRef.current
        }

        threadPromiseRef.current = (async () => {
            if (!searchSpaceId) {
                throw new Error("Search space not ready")
            }
            const thread = await createChatThread(searchSpaceId)
            setThreadId(thread.id)
            await refreshThreads(false)
            return thread.id
        })()

        try {
            return await threadPromiseRef.current
        } finally {
            threadPromiseRef.current = null
        }
    }, [refreshThreads, searchSpaceId, threadId])

    const handleNewThread = async () => {
        if (!searchSpaceId) return
        stop()
        closeCitation()
        try {
            const thread = await createChatThread(searchSpaceId, "New Chat")
            setThreadId(thread.id)
            setMessages([])
            setInput("")
            await refreshThreads(false)
        } catch (error) {
            console.error("Failed to create chat thread", error)
            alert("创建对话失败")
        }
    }

    const handleSelectThread = async (value: string) => {
        if (value === "new") {
            await handleNewThread()
            return
        }
        const id = Number(value)
        if (Number.isNaN(id)) return
        await loadThread(id)
    }

    const handleSubmitWithThread = async (
        event: React.FormEvent<HTMLFormElement>,
    ) => {
        event.preventDefault()
        const query = input.trim()
        if (!query || isLoading || !searchSpaceId) {
            return
        }
        try {
            const id = await ensureThreadId()
            await sendMessage({
                query,
                searchSpaceId,
                chatId: id,
                mentionedDocumentIds:
                    selectedDocumentIds.length > 0
                        ? selectedDocumentIds
                        : undefined,
            })
            void refreshThreads(false)
        } catch (error) {
            console.error("Failed to create chat thread", error)
            alert("创建对话失败")
        }
    }

    const scrollRef = React.useRef<HTMLDivElement>(null)
    React.useEffect(() => {
        if (scrollRef.current) {
            scrollRef.current.scrollTop = scrollRef.current.scrollHeight
        }
    }, [messages, isLoading])

    return (
        <div className="flex h-full animate-[lift-in_0.5s_ease] flex-col overflow-hidden rounded-3xl border border-border/70 bg-background/70 shadow-[0_20px_50px_rgba(22,20,18,0.08)]">
            <div className="shrink-0 border-b border-border/70 px-4 py-2.5">
                <div className="flex min-w-0 flex-nowrap items-center justify-between gap-2">
                    <h2 className="shrink-0 whitespace-nowrap font-display text-base text-foreground">
                        对话分析
                    </h2>
                    <div className="flex min-w-0 items-center justify-end gap-2">
                        <div className="shrink-0">
                            <ZenKBSpaceSettings searchSpaceId={searchSpaceId} />
                        </div>
                        <select
                            className="h-8 min-w-0 max-w-[160px] truncate rounded-full border border-border/70 bg-background/70 px-3 text-xs font-semibold text-foreground sm:max-w-[220px]"
                            value={threadId ?? "new"}
                            onChange={(event) => handleSelectThread(event.target.value)}
                            disabled={!searchSpaceId || threadsLoading}
                        >
                            <option value="new">新对话</option>
                            {threads.map((thread) => (
                                <option key={thread.id} value={thread.id}>
                                    {thread.title}
                                </option>
                            ))}
                        </select>
                        <Button
                            variant="outline"
                            className="h-8 shrink-0 whitespace-nowrap rounded-full px-3 text-xs"
                            onClick={handleNewThread}
                            disabled={!searchSpaceId}
                        >
                            新对话
                        </Button>
                    </div>
                </div>
            </div>

            {messages.length === 0 && (
                <div className="flex flex-1 flex-col items-center justify-center gap-2 p-5 text-center text-muted-foreground">
                    <div className="rounded-full bg-primary/10 p-3 text-primary">
                        <Sparkles className="h-6 w-6" />
                    </div>
                    <h3 className="font-display text-xl text-foreground">
                        深入你的资料
                    </h3>
                    <p className="max-w-md text-xs">
                        选择左侧资料并在下方提出问题，系统会优先使用已选资料回答。
                    </p>
                </div>
            )}

            {messages.length > 0 && (
                <div className="flex-1 overflow-y-auto px-6 py-6" ref={scrollRef}>
                    <div className="w-full space-y-6">
                        {messages.map((message) => {
                            const isPendingAssistant =
                                message.role === "assistant" &&
                                !message.content &&
                                (message.thinkingSteps?.length ?? 0) === 0 &&
                                (message.zenkbMetrics?.length ?? 0) === 0 &&
                                (message.warnings?.length ?? 0) === 0
                            if (isPendingAssistant) {
                                return null
                            }

                            return (
                                <div
                                    key={message.id}
                                    className={cn(
                                        "flex gap-4",
                                        message.role === "user"
                                            ? "justify-end"
                                            : "justify-start",
                                    )}
                                >
                                    {message.role !== "user" && (
                                        <div className="mt-1 flex h-10 w-10 shrink-0 select-none items-center justify-center rounded-2xl bg-muted/70 shadow-inner">
                                            <Bot className="h-4 w-4" />
                                        </div>
                                    )}

                                    <div
                                        className={cn(
                                            "relative rounded-3xl shadow-sm",
                                            message.role === "user"
                                                ? "max-w-[82%] bg-primary px-4 py-2 text-[13px] leading-5 text-white"
                                                : "min-w-0 flex-1 bg-card px-5 py-4 text-sm leading-relaxed text-card-foreground",
                                        )}
                                    >
                                        {message.role === "assistant" && (
                                            <AssistantExtras message={message} />
                                        )}
                                        <MarkdownViewer
                                            content={message.content}
                                            citations={message.citations}
                                            onCitationClick={(citationId) =>
                                                handleCitationClick(
                                                    message,
                                                    citationId,
                                                )
                                            }
                                            className={cn(
                                                "break-words",
                                                message.role === "user"
                                                    ? "text-white"
                                                    : "text-card-foreground",
                                            )}
                                        />
                                        {message.role === "assistant" &&
                                            Boolean(message.content?.trim()) &&
                                            !isLoading &&
                                            searchSpaceId && (
                                                <div className="mt-2.5 flex items-center justify-end border-t border-border/40 pt-2">
                                                    <button
                                                        type="button"
                                                        onClick={() =>
                                                            setChatToBookMessage(
                                                                message,
                                                            )
                                                        }
                                                        className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-medium text-muted-foreground transition hover:bg-primary/10 hover:text-primary"
                                                    >
                                                        <BookPlus className="h-3.5 w-3.5" />
                                                        转入书稿
                                                    </button>
                                                </div>
                                            )}
                                    </div>

                                    {message.role === "user" && (
                                        <div className="mt-1 flex h-10 w-10 shrink-0 select-none items-center justify-center rounded-2xl bg-primary text-primary-foreground shadow-inner">
                                            <User className="h-4 w-4" />
                                        </div>
                                    )}
                                </div>
                            )
                        })}
                        {isLoading && (
                            <div className="flex gap-4">
                                <div className="mt-1 flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-muted/70 shadow-inner">
                                    <Bot className="h-4 w-4" />
                                </div>
                                <div className="flex items-center gap-1 rounded-3xl bg-card px-5 py-4 shadow-sm">
                                    <span className="h-2 w-2 animate-bounce rounded-full bg-muted-foreground/50 [animation-delay:-0.3s]"></span>
                                    <span className="h-2 w-2 animate-bounce rounded-full bg-muted-foreground/50 [animation-delay:-0.15s]"></span>
                                    <span className="h-2 w-2 animate-bounce rounded-full bg-muted-foreground/50"></span>
                                </div>
                            </div>
                        )}
                    </div>
                </div>
            )}

            <div className="border-t border-border/70 bg-background/80 px-6 py-4 backdrop-blur-md">
                {error && (
                    <div className="mb-2 flex items-start gap-2 rounded-2xl border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs text-destructive">
                        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                        <span className="break-words">{error}</span>
                    </div>
                )}
                <form
                    onSubmit={handleSubmitWithThread}
                    className="relative flex items-center gap-2 rounded-2xl border border-border/70 bg-background/80 px-3 py-2 shadow-inner focus-within:ring-2 focus-within:ring-ring"
                >
                    <input
                        className="flex-1 bg-transparent px-2 py-2 text-sm text-foreground outline-none placeholder:text-muted-foreground"
                        placeholder="就资料提出问题..."
                        value={input}
                        onChange={handleInputChange}
                    />
                    {isLoading ? (
                        <Button
                            type="button"
                            size="icon"
                            onClick={stop}
                            className="h-9 w-9 rounded-full"
                            aria-label="停止生成"
                            title="停止生成"
                        >
                            <Square className="h-3.5 w-3.5" fill="currentColor" />
                            <span className="sr-only">停止生成</span>
                        </Button>
                    ) : (
                        <Button
                            type="submit"
                            size="icon"
                            disabled={!input.trim()}
                            className="h-9 w-9 rounded-full"
                        >
                            <Send className="h-4 w-4" />
                            <span className="sr-only">发送</span>
                        </Button>
                    )}
                </form>
                <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                    <span>已选择 {selectedDocumentIds.length} 份资料</span>
                </div>
            </div>

            <CitationDrawer
                citationId={activeCitationId}
                searchSpaceId={searchSpaceId}
                citation={activeCitation}
                onClose={closeCitation}
            />

            <SendChatToBookModal
                open={chatToBookMessage !== null}
                searchSpaceId={searchSpaceId}
                messageId={chatToBookMessage?.id ?? ""}
                content={chatToBookMessage?.content ?? ""}
                citations={chatToBookMessage?.citations}
                onClose={() => setChatToBookMessage(null)}
            />
        </div>
    )
}

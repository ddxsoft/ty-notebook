"use client"

import * as React from "react"
import { Bot, Loader2, Send, Sparkles, User } from "lucide-react"
import { useChat } from "ai/react"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { MarkdownViewer } from "@/components/markdown-viewer"
import {
    createChatThread,
    getAuthToken,
    getThreadHistory,
    getThreads,
    type ThreadListItem,
} from "@/lib/api"

interface ChatPanelProps {
    searchSpaceId: number | null
    selectedDocumentIds: number[]
}

type HistoryMessage = {
    id?: number | string
    role: string
    content: unknown
    created_at?: string
}

const SUGGESTIONS = [
    "总结资料中的关键观点",
    "整理一份行动清单",
    "提取关键数字与日期",
    "用三段话解释核心概念",
    "生成一封邮件草稿",
]

const mapHistoryMessage = (message: HistoryMessage) => {
    const content =
        typeof message.content === "string"
            ? message.content
            : JSON.stringify(message.content, null, 2)
    return {
        id: String(message.id ?? crypto.randomUUID()),
        role: message.role,
        content,
        createdAt: message.created_at ? new Date(message.created_at) : new Date(),
    }
}

export function ChatPanel({ searchSpaceId, selectedDocumentIds }: ChatPanelProps) {
    const [authToken, setAuthToken] = React.useState<string | null>(null)
    const [threadId, setThreadId] = React.useState<number | null>(null)
    const [threads, setThreads] = React.useState<ThreadListItem[]>([])
    const [threadsLoading, setThreadsLoading] = React.useState(false)
    const threadPromiseRef = React.useRef<Promise<number> | null>(null)

    React.useEffect(() => {
        setAuthToken(getAuthToken())
    }, [])

    const loadThread = React.useCallback(
        async (targetThreadId: number) => {
            try {
                const history = await getThreadHistory(targetThreadId)
                setThreadId(targetThreadId)
                setMessages(history.messages.map(mapHistoryMessage))
            } catch (error) {
                console.error("Failed to load thread history", error)
            }
        },
        [setMessages],
    )

    const refreshThreads = React.useCallback(
        async (autoLoad: boolean = false) => {
            if (!searchSpaceId) return
            setThreadsLoading(true)
            try {
                const result = await getThreads(searchSpaceId)
                const list = [...result.threads, ...result.archived_threads]
                setThreads(list)
                if (autoLoad && !threadId && list.length > 0) {
                    await loadThread(list[0].id)
                }
            } catch (error) {
                console.error("Failed to load threads", error)
            } finally {
                setThreadsLoading(false)
            }
        },
        [loadThread, searchSpaceId, threadId],
    )


    const {
        messages,
        input,
        handleInputChange,
        handleSubmit,
        isLoading,
        setInput,
        setMessages,
    } = useChat({
        api: "/api/chat",
        streamProtocol: "text",
        headers: authToken ? { Authorization: `Bearer ${authToken}` } : undefined,
        body: {
            search_space_id: searchSpaceId ?? 1,
            mentioned_document_ids:
                selectedDocumentIds.length > 0 ? selectedDocumentIds : undefined,
        },
    })

    React.useEffect(() => {
        setThreadId(null)
        setMessages([])
    }, [searchSpaceId, setMessages])

    React.useEffect(() => {
        if (!searchSpaceId) return
        refreshThreads(true)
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
        if (!input.trim()) {
            return
        }
        try {
            const id = await ensureThreadId()
            handleSubmit(undefined, {
                body: {
                    search_space_id: searchSpaceId ?? 1,
                    chat_id: id,
                    mentioned_document_ids:
                        selectedDocumentIds.length > 0
                            ? selectedDocumentIds
                            : undefined,
                },
            })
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
    }, [messages])

    return (
        <div className="flex h-full animate-[lift-in_0.5s_ease] flex-col overflow-hidden rounded-3xl border border-border/70 bg-background/70 shadow-[0_20px_50px_rgba(22,20,18,0.08)]">
            <div className="border-b border-border/70 px-6 py-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                        <p className="text-xs font-semibold uppercase tracking-[0.2em] text-muted-foreground">
                            Chat Studio
                        </p>
                        <h2 className="font-display text-lg text-foreground">对话分析</h2>
                    </div>
                    <div className="flex items-center gap-2">
                        <select
                            className="rounded-full border border-border/70 bg-background/70 px-3 py-1 text-xs font-semibold text-foreground"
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
                            className="h-9 rounded-full"
                            onClick={handleNewThread}
                            disabled={!searchSpaceId}
                        >
                            新对话
                        </Button>
                    </div>
                </div>
                <div className="mt-4 flex flex-wrap gap-2">
                    {SUGGESTIONS.map((item) => (
                        <button
                            key={item}
                            type="button"
                            className="rounded-full border border-border/70 bg-background/60 px-3 py-1 text-xs text-muted-foreground transition hover:text-foreground"
                            onClick={() => setInput(item)}
                        >
                            {item}
                        </button>
                    ))}
                </div>
                <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    <span className="rounded-full bg-primary/10 px-3 py-1 text-primary">
                        已选资料 {selectedDocumentIds.length}
                    </span>
                    <span>
                        {searchSpaceId ? "已连接" : "等待知识库加载"}
                    </span>
                </div>
            </div>

            {messages.length === 0 && (
                <div className="flex flex-1 flex-col items-center justify-center gap-3 p-8 text-center text-muted-foreground">
                    <div className="rounded-full bg-primary/10 p-4 text-primary">
                        <Sparkles className="h-8 w-8" />
                    </div>
                    <h3 className="font-display text-2xl text-foreground">
                        深入你的资料
                    </h3>
                    <p className="max-w-md text-sm">
                        选择左侧资料并在下方提出问题，系统会优先使用已选资料回答。
                    </p>
                </div>
            )}

            {messages.length > 0 && (
                <div className="flex-1 overflow-y-auto p-6" ref={scrollRef}>
                    <div className="mx-auto max-w-4xl space-y-6">
                        {messages.map((m) => (
                            <div
                                key={m.id}
                                className={cn(
                                    "flex gap-4",
                                    m.role === "user" ? "justify-end" : "justify-start"
                                )}
                            >
                                {m.role !== "user" && (
                                    <div className="mt-1 flex h-10 w-10 shrink-0 select-none items-center justify-center rounded-2xl bg-muted/70 shadow-inner">
                                        <Bot className="h-4 w-4" />
                                    </div>
                                )}

                                <div
                                    className={cn(
                                        "relative max-w-[82%] rounded-3xl px-5 py-4 text-sm leading-relaxed shadow-sm",
                                        m.role === "user"
                                            ? "bg-primary text-primary-foreground"
                                            : "bg-card text-card-foreground"
                                    )}
                                >
                                    <MarkdownViewer content={m.content} className="break-words" />
                                </div>

                                {m.role === "user" && (
                                    <div className="mt-1 flex h-10 w-10 shrink-0 select-none items-center justify-center rounded-2xl bg-primary text-primary-foreground shadow-inner">
                                        <User className="h-4 w-4" />
                                    </div>
                                )}
                            </div>
                        ))}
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
                    <Button
                        type="submit"
                        size="icon"
                        disabled={isLoading || !input.trim()}
                        className="h-9 w-9 rounded-full"
                    >
                        {isLoading ? (
                            <Loader2 className="h-4 w-4 animate-spin" />
                        ) : (
                            <Send className="h-4 w-4" />
                        )}
                        <span className="sr-only">发送</span>
                    </Button>
                </form>
                <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                    <span>已选择 {selectedDocumentIds.length} 份资料</span>
                    <span>建议对重要信息进行复核。</span>
                </div>
            </div>
        </div>
    )
}

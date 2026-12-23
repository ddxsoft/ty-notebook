"use client"

import * as React from "react"
import {
    AlertTriangle,
    Loader2,
    Plus,
    Send,
    Sparkles,
    Square,
    X,
} from "lucide-react"
import { MarkdownViewer } from "@/components/markdown-viewer"
import {
    createChatThread,
    getThreadHistory,
    getThreads,
    type ReaderItem,
    type ZenKBCitationEntry,
} from "@/lib/api"
import {
    parseHistoryMessage,
    useTaiyiChat,
    type TaiyiChatMessage,
} from "@/lib/use-taiyi-chat"
import { cn } from "@/lib/utils"
import { errorMessage, type CompanionPendingAsk } from "./types"

type CompanionThreadOption = {
    id: number
    title: string
    archived?: boolean
}

const AI_QUICK_PROMPTS = [
    "解释这段核心观点",
    "拆解长难句结构",
    "结合知识库延伸",
] as const

function CompanionMessage({
    message,
    onCitationClick,
}: {
    message: TaiyiChatMessage
    onCitationClick: (citationId: string) => void
}) {
    const isUser = message.role === "user"
    return (
        <div
            className={cn("flex", isUser ? "justify-end" : "justify-start")}
        >
            <div
                className={cn(
                    "max-w-[92%] rounded-2xl px-3 py-2.5 text-sm leading-6 shadow-sm",
                    isUser
                        ? "rounded-br-md bg-primary text-primary-foreground"
                        : "rounded-bl-md border border-border/70 bg-background/85 text-foreground",
                    message.role === "system" &&
                        "border-border bg-muted/60 text-muted-foreground",
                )}
            >
                {isUser ? (
                    <p className="whitespace-pre-wrap break-words">
                        {message.content}
                    </p>
                ) : message.content ? (
                    <MarkdownViewer
                        content={message.content}
                        citations={message.citations}
                        onCitationClick={onCitationClick}
                        className="text-sm"
                    />
                ) : (
                    <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                        <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
                        正在思考…
                    </span>
                )}
            </div>
        </div>
    )
}

export interface CompanionAiTabProps {
    open: boolean
    active: boolean
    searchSpaceId: number
    item: ReaderItem
    pendingAsk: CompanionPendingAsk | null
    onPendingAskConsumed: () => void
    onSelectCitation: (
        citationId: string,
        entry: ZenKBCitationEntry | null,
    ) => void
}

export function CompanionAiTab({
    open,
    active,
    searchSpaceId,
    item,
    pendingAsk,
    onPendingAskConsumed,
    onSelectCitation,
}: CompanionAiTabProps) {
    const companionTitle = `伴读 · ${item.title}`
    const {
        messages,
        setMessages,
        input,
        setInput,
        handleInputChange,
        isLoading,
        error: chatError,
        sendMessage,
        stop,
    } = useTaiyiChat()

    const [threads, setThreads] = React.useState<CompanionThreadOption[]>([])
    const [threadsLoading, setThreadsLoading] = React.useState(false)
    const [threadError, setThreadError] = React.useState<string | null>(null)
    const [threadReloadToken, setThreadReloadToken] = React.useState(0)
    const [selectedThreadId, setSelectedThreadId] = React.useState<
        number | null
    >(null)
    const [creatingThread, setCreatingThread] = React.useState(false)
    const [askContext, setAskContext] =
        React.useState<CompanionPendingAsk | null>(null)
    const selectedThreadRef = React.useRef<number | null>(null)
    const creatingThreadRef = React.useRef(false)
    const messagesEndRef = React.useRef<HTMLDivElement | null>(null)

    React.useEffect(() => {
        selectedThreadRef.current = selectedThreadId
    }, [selectedThreadId])

    React.useEffect(() => {
        if (!open) {
            stop()
        }
    }, [open, stop])

    React.useEffect(() => {
        if (!pendingAsk) return
        setAskContext(pendingAsk)
        onPendingAskConsumed()
    }, [onPendingAskConsumed, pendingAsk])

    React.useEffect(() => {
        if (!open || !searchSpaceId) return
        let cancelled = false
        stop()
        setMessages([])
        setInput("")
        setThreads([])
        setSelectedThreadId(null)
        selectedThreadRef.current = null
        setThreadError(null)
        setThreadsLoading(true)
        const load = async () => {
            try {
                const result = await getThreads(searchSpaceId)
                if (cancelled) return
                const companions = [
                    ...result.threads,
                    ...result.archived_threads,
                ].filter((thread) => thread.title === companionTitle)
                setThreads(companions)
                if (companions.length === 0) return
                const first = companions[0]
                try {
                    const history = await getThreadHistory(first.id)
                    if (cancelled) return
                    setSelectedThreadId(first.id)
                    selectedThreadRef.current = first.id
                    setMessages(history.messages.map(parseHistoryMessage))
                } catch (historyError: unknown) {
                    if (!cancelled) {
                        setThreadError(
                            errorMessage(
                                historyError,
                                "加载伴读对话记录失败。",
                            ),
                        )
                    }
                }
            } catch (loadError: unknown) {
                if (!cancelled) {
                    setThreadError(
                        errorMessage(loadError, "加载伴读对话列表失败。"),
                    )
                }
            } finally {
                if (!cancelled) setThreadsLoading(false)
            }
        }
        void load()
        return () => {
            cancelled = true
        }
    }, [
        companionTitle,
        open,
        searchSpaceId,
        setInput,
        setMessages,
        stop,
        threadReloadToken,
    ])

    const loadThread = React.useCallback(
        async (threadId: number) => {
            stop()
            setThreadError(null)
            try {
                const history = await getThreadHistory(threadId)
                setSelectedThreadId(threadId)
                selectedThreadRef.current = threadId
                setMessages(history.messages.map(parseHistoryMessage))
                setInput("")
            } catch (loadError: unknown) {
                setThreadError(
                    errorMessage(loadError, "加载伴读对话记录失败。"),
                )
            }
        },
        [setInput, setMessages, stop],
    )

    const createCompanionThread = React.useCallback(async () => {
        if (creatingThreadRef.current) return null
        creatingThreadRef.current = true
        setCreatingThread(true)
        setThreadError(null)
        try {
            const created = await createChatThread(
                searchSpaceId,
                companionTitle,
            )
            const option: CompanionThreadOption = {
                id: created.id,
                title: created.title,
                archived: created.archived,
            }
            stop()
            setThreads((previous) => [
                option,
                ...previous.filter((thread) => thread.id !== option.id),
            ])
            setSelectedThreadId(created.id)
            selectedThreadRef.current = created.id
            setMessages([])
            setInput("")
            return created.id
        } catch (createError: unknown) {
            setThreadError(
                errorMessage(createError, "新建伴读对话失败。"),
            )
            return null
        } finally {
            creatingThreadRef.current = false
            setCreatingThread(false)
        }
    }, [companionTitle, searchSpaceId, setInput, setMessages, stop])

    React.useEffect(() => {
        if (!open || !active) return
        messagesEndRef.current?.scrollIntoView({ block: "end" })
    }, [active, messages, open])

    const sendStructuredMessage = React.useCallback(
        async (promptText: string) => {
            const question = promptText.trim()
            if (!question || isLoading || creatingThreadRef.current) return
            let threadId = selectedThreadRef.current
            if (threadId === null) {
                threadId = await createCompanionThread()
                if (threadId === null) return
            }
            const context = askContext
            let query = question
            if (context) {
                const parts = [
                    "请结合以下阅读段落回答问题。",
                    `【原文】\n${context.block.source_text}`,
                    context.translation?.translated_text
                        ? `【译文】\n${context.translation.translated_text}`
                        : null,
                    `【出处】《${item.title}》· ${context.chapterTitle}${
                        context.locationLabel
                            ? `（${context.locationLabel}）`
                            : ""
                    }`,
                    `【问题】\n${question}`,
                ].filter((part): part is string => Boolean(part))
                query = parts.join("\n\n")
            }
            setAskContext(null)
            setInput("")
            void sendMessage({
                query,
                searchSpaceId,
                chatId: threadId,
            })
        },
        [
            askContext,
            createCompanionThread,
            isLoading,
            item.title,
            searchSpaceId,
            sendMessage,
            setInput,
        ],
    )

    if (!active) return null

    return (
        <div className="flex min-h-0 flex-1 flex-col">
            <div className="flex items-center gap-2 px-4 pt-3">
                <select
                    aria-label="选择伴读对话"
                    value={selectedThreadId ?? ""}
                    onChange={(event) => {
                        const nextId = Number(event.target.value)
                        if (Number.isInteger(nextId) && nextId > 0) {
                            void loadThread(nextId)
                        }
                    }}
                    disabled={threadsLoading || creatingThread || isLoading}
                    className="h-8 min-w-0 flex-1 rounded-full border border-border/70 bg-background/70 px-3 text-[11px] font-medium text-foreground outline-none focus:ring-2 focus:ring-primary/20 disabled:opacity-60"
                >
                    {selectedThreadId === null && (
                        <option value="">
                            {threads.length === 0
                                ? "尚未创建伴读对话"
                                : "选择伴读对话"}
                        </option>
                    )}
                    {threads.map((thread) => (
                        <option key={thread.id} value={thread.id}>
                            {thread.title}
                            {threads.length > 1 ? ` · #${thread.id}` : ""}
                        </option>
                    ))}
                </select>
                <button
                    type="button"
                    onClick={() => void createCompanionThread()}
                    disabled={creatingThread || isLoading}
                    title="新建伴读对话"
                    className="inline-flex h-8 shrink-0 items-center gap-1 rounded-full border border-border/70 bg-background/70 px-2.5 text-[11px] font-semibold text-muted-foreground transition hover:text-foreground disabled:opacity-50"
                >
                    {creatingThread ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                        <Plus className="h-3.5 w-3.5" />
                    )}
                    新建
                </button>
            </div>

            {threadError && (
                <div className="mx-4 mt-3 flex items-start gap-2 rounded-2xl border border-destructive/30 bg-destructive/5 px-3 py-2 text-[11px] text-destructive">
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <span className="min-w-0 flex-1 break-words">
                        {threadError}
                    </span>
                    <button
                        type="button"
                        onClick={() =>
                            setThreadReloadToken((value) => value + 1)
                        }
                        className="shrink-0 font-semibold underline"
                    >
                        重试
                    </button>
                </div>
            )}

            <div
                className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-4"
                aria-live="polite"
            >
                {threadsLoading ? (
                    <div className="flex items-center justify-center gap-2 py-8 text-xs text-muted-foreground">
                        <Loader2 className="h-4 w-4 animate-spin text-primary" />
                        正在寻找伴读对话…
                    </div>
                ) : messages.length === 0 ? (
                    <div className="flex flex-col items-center rounded-2xl border border-dashed border-border/70 bg-background/45 px-4 py-8 text-center">
                        <Sparkles className="h-6 w-6 text-primary/70" />
                        <p className="mt-3 text-sm font-semibold text-foreground">
                            {companionTitle}
                        </p>
                        <p className="mt-1 text-[11px] leading-5 text-muted-foreground">
                            在正文任一段落点击「问 AI」，即可带着原文、译文与章节出处来追问。
                        </p>
                    </div>
                ) : (
                    messages.map((message) => (
                        <CompanionMessage
                            key={message.id}
                            message={message}
                            onCitationClick={(citationId) =>
                                onSelectCitation(
                                    citationId,
                                    message.citations?.[citationId] ?? null,
                                )
                            }
                        />
                    ))
                )}
                <div ref={messagesEndRef} />
            </div>

            {chatError && (
                <div className="mx-4 mb-2 rounded-2xl border border-destructive/30 bg-destructive/5 px-3 py-2 text-[11px] text-destructive">
                    {chatError}
                </div>
            )}

            <div className="border-t border-border/70 bg-background/35 px-4 py-3">
                {askContext && (
                    <div className="relative mb-3 rounded-2xl border border-primary/25 bg-primary/[0.045] p-3 pr-8 text-[11px]">
                        <button
                            type="button"
                            onClick={() => setAskContext(null)}
                            aria-label="移除引用预览"
                            title="移除引用"
                            className="absolute right-2 top-2 inline-flex h-5 w-5 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted hover:text-foreground"
                        >
                            <X className="h-3 w-3" />
                        </button>
                        <p className="font-semibold text-primary">
                            引用段落 · {askContext.chapterTitle}
                            {askContext.locationLabel
                                ? `（${askContext.locationLabel}）`
                                : ""}
                        </p>
                        <p className="mt-1 line-clamp-4 whitespace-pre-wrap leading-5 text-foreground/90">
                            {askContext.block.source_text}
                        </p>
                        {askContext.translation?.translated_text && (
                            <p className="mt-1.5 line-clamp-4 whitespace-pre-wrap border-t border-primary/15 pt-1.5 leading-5 text-muted-foreground">
                                {askContext.translation.translated_text}
                            </p>
                        )}
                    </div>
                )}

                <div className="mb-2 flex flex-wrap gap-1.5">
                    {AI_QUICK_PROMPTS.map((prompt) => (
                        <button
                            key={prompt}
                            type="button"
                            onClick={() => void sendStructuredMessage(prompt)}
                            disabled={isLoading || creatingThread}
                            className="rounded-full border border-border/70 bg-background/70 px-2.5 py-1 text-[10px] font-medium text-muted-foreground transition hover:border-primary/30 hover:text-primary disabled:opacity-50"
                        >
                            {prompt}
                        </button>
                    ))}
                </div>

                <form
                    onSubmit={(event) => {
                        event.preventDefault()
                        void sendStructuredMessage(input)
                    }}
                >
                    <textarea
                        value={input}
                        onChange={handleInputChange}
                        onKeyDown={(event) => {
                            if (event.key === "Enter" && !event.shiftKey) {
                                event.preventDefault()
                                void sendStructuredMessage(input)
                            }
                        }}
                        rows={3}
                        placeholder="追问伴读，或写下你的问题…"
                        aria-label="向 AI 伴读提问"
                        disabled={isLoading || creatingThread}
                        className="min-h-[76px] w-full resize-none rounded-2xl border border-border/70 bg-background/80 px-3 py-2 text-sm leading-6 text-foreground outline-none transition focus:border-primary/40 focus:ring-2 focus:ring-primary/10 disabled:opacity-60"
                    />
                    <div className="mt-2 flex items-center justify-end gap-2">
                        {isLoading && (
                            <button
                                type="button"
                                onClick={stop}
                                className="inline-flex h-8 items-center gap-1.5 rounded-full border border-destructive/30 bg-background px-3 text-[11px] font-semibold text-destructive transition hover:bg-destructive/10"
                            >
                                <Square className="h-3 w-3 fill-current" />
                                停止生成
                            </button>
                        )}
                        <button
                            type="submit"
                            disabled={
                                !input.trim() || isLoading || creatingThread
                            }
                            className="inline-flex h-8 items-center gap-1.5 rounded-full bg-primary px-3.5 text-[11px] font-semibold text-primary-foreground shadow-sm transition hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50"
                        >
                            {creatingThread ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                                <Send className="h-3.5 w-3.5" />
                            )}
                            发送
                        </button>
                    </div>
                </form>
            </div>
        </div>
    )
}

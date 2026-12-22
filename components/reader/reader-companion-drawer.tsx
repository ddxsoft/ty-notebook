"use client"

import * as React from "react"
import {
    AlertTriangle,
    Check,
    Loader2,
    NotebookPen,
    Plus,
    RefreshCw,
    Save,
    Send,
    Sparkles,
    Square,
    Trash2,
    X,
} from "lucide-react"
import { CitationDrawer } from "@/components/citation-drawer"
import { MarkdownViewer } from "@/components/markdown-viewer"
import {
    cancelTranslationJob,
    createChatThread,
    createGlossaryTerm,
    createNote,
    deleteGlossaryTerm,
    getEditorContent,
    getGlossaryTerms,
    getNotes,
    getThreadHistory,
    getThreads,
    getTranslationJobs,
    saveEditorContent,
    type BlockNoteBlock,
    type BlockTranslationRead,
    type Document,
    type GlossaryTermRead,
    type ReaderBlockRead,
    type ReaderItem,
    type TranslationJobRead,
    type ZenKBCitationEntry,
} from "@/lib/api"
import {
    parseHistoryMessage,
    useTaiyiChat,
    type TaiyiChatMessage,
} from "@/lib/use-taiyi-chat"
import { cn } from "@/lib/utils"

export type CompanionTab = "ai" | "notes" | "terms"
export type GlossaryScope = "book" | "global"

export interface CompanionPendingAsk {
    requestId: number
    block: ReaderBlockRead
    translation?: BlockTranslationRead
    chapterTitle: string
    locationLabel: string | null
}

export interface CompanionPendingExcerpt {
    requestId: number
    block: ReaderBlockRead
    translation?: BlockTranslationRead
    chapterTitle: string
    locationLabel: string | null
}

interface ReaderCompanionDrawerProps {
    open: boolean
    onClose: () => void
    searchSpaceId: number
    item: ReaderItem
    activeTab: CompanionTab
    onTabChange: (tab: CompanionTab) => void
    pendingAsk: CompanionPendingAsk | null
    pendingExcerpt: CompanionPendingExcerpt | null
    onPendingAskConsumed: () => void
    onPendingExcerptConsumed: () => void
}

type CompanionThreadOption = {
    id: number
    title: string
    archived?: boolean
}

type ScopeFilter = GlossaryScope

const AI_QUICK_PROMPTS = [
    "解释这段核心观点",
    "拆解长难句结构",
    "结合知识库延伸",
] as const

const TABS: Array<{ id: CompanionTab; label: string }> = [
    { id: "ai", label: "AI 伴读" },
    { id: "notes", label: "阅读笔记" },
    { id: "terms", label: "术语与任务" },
]

function buildNoteBlock(text: string): BlockNoteBlock {
    return {
        type: "paragraph",
        content: text
            ? [
                  {
                      type: "text",
                      text,
                      styles: {},
                  },
              ]
            : [],
        children: [],
    }
}

function blocknoteToText(blocks: BlockNoteBlock[] | null | undefined): string {
    if (!blocks || !Array.isArray(blocks)) return ""
    const lines: string[] = []

    const flattenBlock = (block: BlockNoteBlock): string => {
        const parts: string[] = []
        const content = Array.isArray(block?.content) ? block.content : []
        content.forEach((item) => {
            if (typeof item === "string") {
                parts.push(item)
            } else if (item && typeof item.text === "string") {
                parts.push(item.text)
            }
        })
        const line = parts.join("").trim()
        const childLines: string[] = []
        const children = Array.isArray(block?.children)
            ? block.children
            : []
        children.forEach((child) => {
            const childText = flattenBlock(child)
            if (childText) childLines.push(childText)
        })
        if (childLines.length > 0) {
            return line ? [line, ...childLines].join("\n") : childLines.join("\n")
        }
        return line
    }

    blocks.forEach((block) => {
        const line = flattenBlock(block)
        if (line) lines.push(line)
    })
    return lines.join("\n")
}

function textToNoteBlocknote(title: string, body: string): BlockNoteBlock[] {
    const blocks: BlockNoteBlock[] = []
    const safeTitle = title.trim()
    if (safeTitle) {
        blocks.push(buildNoteBlock(safeTitle))
    }
    const paragraphs = body
        .split(/\n{2,}/)
        .map((part) => part.trim())
        .filter(Boolean)
    if (paragraphs.length === 0 && blocks.length === 0) {
        blocks.push(buildNoteBlock(""))
    } else {
        paragraphs.forEach((paragraph) => {
            blocks.push(buildNoteBlock(paragraph))
        })
    }
    return blocks
}

function quoteLines(text: string): string[] {
    return text
        .trim()
        .split(/\r?\n/)
        .map((line) => (line.trim() ? `> ${line}` : ">"))
}

function formatExcerptMarkdown(
    excerpt: CompanionPendingExcerpt,
    bookTitle: string,
): string {
    const lines = [...quoteLines(excerpt.block.source_text)]
    const translated = excerpt.translation?.translated_text?.trim()
    if (translated) {
        lines.push(">", ...quoteLines(translated))
    }
    const location = excerpt.locationLabel
        ? `（${excerpt.locationLabel}）`
        : ""
    lines.push(
        `> —— 摘自《${bookTitle}》· ${excerpt.chapterTitle}${location}`,
    )
    return lines.join("\n")
}

function errorMessage(error: unknown, fallback: string): string {
    return error instanceof Error && error.message ? error.message : fallback
}

function formatTimestamp(value?: string | null): string | null {
    if (!value) return null
    const parsed = new Date(value)
    return Number.isNaN(parsed.getTime()) ? null : parsed.toLocaleString()
}

function jobStatusMeta(status: string): {
    label: string
    className: string
} {
    switch (status) {
        case "queued":
            return {
                label: "排队中",
                className: "border-amber-500/30 bg-amber-50 text-amber-800",
            }
        case "running":
            return {
                label: "翻译中",
                className: "border-primary/30 bg-primary/10 text-primary",
            }
        case "paused":
            return {
                label: "已暂停",
                className: "border-border bg-muted/60 text-muted-foreground",
            }
        case "completed":
            return {
                label: "已完成",
                className: "border-emerald-500/30 bg-emerald-50 text-emerald-700",
            }
        case "failed":
            return {
                label: "失败",
                className: "border-destructive/30 bg-destructive/5 text-destructive",
            }
        case "cancelled":
            return {
                label: "已取消",
                className: "border-border bg-muted/50 text-muted-foreground",
            }
        default:
            return {
                label: status,
                className: "border-border bg-muted/50 text-muted-foreground",
            }
    }
}

function isActiveJob(job: TranslationJobRead): boolean {
    return (
        job.status === "queued" ||
        job.status === "running" ||
        job.status === "paused"
    )
}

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
            className={cn(
                "flex",
                isUser ? "justify-end" : "justify-start",
            )}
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

export function ReaderCompanionDrawer({
    open,
    onClose,
    searchSpaceId,
    item,
    activeTab,
    onTabChange,
    pendingAsk,
    pendingExcerpt,
    onPendingAskConsumed,
    onPendingExcerptConsumed,
}: ReaderCompanionDrawerProps) {
    const companionTitle = `伴读 · ${item.title}`
    const readingNoteTitle = `阅读笔记 · ${item.title}`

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
    const [activeCitationId, setActiveCitationId] = React.useState<
        string | null
    >(null)
    const [activeCitation, setActiveCitation] =
        React.useState<ZenKBCitationEntry | null>(null)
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
        setActiveCitationId(null)
        setActiveCitation(null)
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
            setActiveCitationId(null)
            setActiveCitation(null)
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
            setActiveCitationId(null)
            setActiveCitation(null)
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
        if (!open) return
        messagesEndRef.current?.scrollIntoView({ block: "end" })
    }, [messages, open])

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

    // ------------------------------------------------------------------
    // Reading notes (shared with the home NotesPanel persistence APIs)
    // ------------------------------------------------------------------
    const [notes, setNotes] = React.useState<Document[]>([])
    const [notesLoading, setNotesLoading] = React.useState(false)
    const [notesReady, setNotesReady] = React.useState(false)
    const [notesReloadToken, setNotesReloadToken] = React.useState(0)
    const [activeNoteId, setActiveNoteId] = React.useState<number | null>(null)
    const [noteTitle, setNoteTitle] = React.useState("")
    const [noteBody, setNoteBody] = React.useState("")
    const [editorLoading, setEditorLoading] = React.useState(false)
    const [noteSaving, setNoteSaving] = React.useState(false)
    const [creatingNote, setCreatingNote] = React.useState(false)
    const [excerptSaving, setExcerptSaving] = React.useState(false)
    const [noteError, setNoteError] = React.useState<string | null>(null)
    const [lastSavedAt, setLastSavedAt] = React.useState<string | null>(null)
    const [toast, setToast] = React.useState<string | null>(null)
    const editorSequenceRef = React.useRef(0)
    const toastTimerRef = React.useRef<number | null>(null)
    const excerptBusyRef = React.useRef(false)
    const handledExcerptIdsRef = React.useRef<Set<number>>(new Set())
    const notesReadyRef = React.useRef(false)

    React.useEffect(() => {
        handledExcerptIdsRef.current.clear()
        excerptBusyRef.current = false
    }, [item.id])

    const showToast = React.useCallback((message: string) => {
        setToast(message)
        if (toastTimerRef.current !== null) {
            window.clearTimeout(toastTimerRef.current)
        }
        toastTimerRef.current = window.setTimeout(() => {
            setToast(null)
            toastTimerRef.current = null
        }, 3600)
    }, [])

    React.useEffect(() => {
        return () => {
            if (toastTimerRef.current !== null) {
                window.clearTimeout(toastTimerRef.current)
            }
        }
    }, [])

    const applyEditorContent = React.useCallback(
        (
            content: Awaited<ReturnType<typeof getEditorContent>>,
            fallbackTitle: string,
        ) => {
            const rawText = blocknoteToText(content.blocknote_document)
            const normalizedTitle = content.title?.trim() ?? ""
            const lines = rawText.split("\n")
            const bodyLines =
                normalizedTitle && lines[0]?.trim() === normalizedTitle
                    ? lines.slice(1)
                    : lines
            setNoteTitle(normalizedTitle || fallbackTitle)
            setNoteBody(bodyLines.join("\n").trimStart())
            setLastSavedAt(content.updated_at)
        },
        [],
    )

    React.useEffect(() => {
        if (!open) return
        let cancelled = false
        const sequence = ++editorSequenceRef.current
        notesReadyRef.current = false
        setNotesLoading(true)
        setNotesReady(false)
        setNoteError(null)
        const load = async () => {
            try {
                const items = await getNotes(searchSpaceId)
                if (cancelled || sequence !== editorSequenceRef.current) {
                    return
                }
                setNotes(items)
                const matched = items.find(
                    (note) => note.title === readingNoteTitle,
                )
                if (!matched) {
                    setActiveNoteId(null)
                    setNoteTitle("")
                    setNoteBody("")
                    setLastSavedAt(null)
                    setEditorLoading(false)
                    return
                }
                setActiveNoteId(matched.id)
                setEditorLoading(true)
                try {
                    const content = await getEditorContent(
                        searchSpaceId,
                        matched.id,
                    )
                    if (cancelled || sequence !== editorSequenceRef.current) {
                        return
                    }
                    applyEditorContent(content, matched.title)
                } catch (editorError: unknown) {
                    if (!cancelled) {
                        setNoteError(
                            errorMessage(
                                editorError,
                                "读取阅读笔记内容失败。",
                            ),
                        )
                    }
                } finally {
                    if (!cancelled) setEditorLoading(false)
                }
            } catch (loadError: unknown) {
                if (!cancelled) {
                    setNoteError(
                        errorMessage(loadError, "读取阅读笔记列表失败。"),
                    )
                }
            } finally {
                if (!cancelled && sequence === editorSequenceRef.current) {
                    notesReadyRef.current = true
                    setNotesLoading(false)
                    setNotesReady(true)
                }
            }
        }
        void load()
        return () => {
            cancelled = true
        }
    }, [
        applyEditorContent,
        notesReloadToken,
        open,
        readingNoteTitle,
        searchSpaceId,
    ])

    const openNote = React.useCallback(
        async (noteId: number) => {
            const sequence = ++editorSequenceRef.current
            setActiveNoteId(noteId)
            setEditorLoading(true)
            setNoteError(null)
            try {
                const content = await getEditorContent(searchSpaceId, noteId)
                if (sequence !== editorSequenceRef.current) return
                const fallback =
                    notes.find((note) => note.id === noteId)?.title ??
                    "阅读笔记"
                applyEditorContent(content, fallback)
            } catch (openError: unknown) {
                if (sequence === editorSequenceRef.current) {
                    setNoteError(
                        errorMessage(openError, "读取阅读笔记内容失败。"),
                    )
                }
            } finally {
                if (sequence === editorSequenceRef.current) {
                    setEditorLoading(false)
                }
            }
        },
        [applyEditorContent, notes, searchSpaceId],
    )

    const handleCreateNote = React.useCallback(async () => {
        if (creatingNote) return
        setCreatingNote(true)
        setNoteError(null)
        try {
            const created = await createNote(searchSpaceId, readingNoteTitle)
            editorSequenceRef.current += 1
            setNotes((previous) => [
                created,
                ...previous.filter((note) => note.id !== created.id),
            ])
            setActiveNoteId(created.id)
            setNoteTitle(created.title || readingNoteTitle)
            setNoteBody("")
            setLastSavedAt(created.updated_at ?? created.created_at ?? null)
            setEditorLoading(false)
        } catch (createError: unknown) {
            setNoteError(
                errorMessage(createError, "新建阅读笔记失败。"),
            )
        } finally {
            setCreatingNote(false)
        }
    }, [creatingNote, readingNoteTitle, searchSpaceId])

    const handleSaveNote = React.useCallback(async () => {
        if (!activeNoteId || noteSaving) return
        setNoteSaving(true)
        setNoteError(null)
        try {
            const title = noteTitle.trim() || readingNoteTitle
            const result = await saveEditorContent(
                searchSpaceId,
                activeNoteId,
                textToNoteBlocknote(title, noteBody),
            )
            setNoteTitle(title)
            setLastSavedAt(result.updated_at)
            setNotes((previous) =>
                previous.map((note) =>
                    note.id === activeNoteId
                        ? { ...note, title, updated_at: result.updated_at }
                        : note,
                ),
            )
            showToast("笔记已保存")
        } catch (saveError: unknown) {
            setNoteError(
                errorMessage(saveError, "保存阅读笔记失败，请重试。"),
            )
        } finally {
            setNoteSaving(false)
        }
    }, [
        activeNoteId,
        noteBody,
        noteSaving,
        noteTitle,
        readingNoteTitle,
        searchSpaceId,
        showToast,
    ])

    React.useEffect(() => {
        if (
            !open ||
            !pendingExcerpt ||
            notesLoading ||
            !notesReady ||
            !notesReadyRef.current ||
            editorLoading
        ) {
            return
        }
        const requestId = pendingExcerpt.requestId
        if (
            excerptBusyRef.current ||
            handledExcerptIdsRef.current.has(requestId)
        ) {
            return
        }
        handledExcerptIdsRef.current.add(requestId)
        excerptBusyRef.current = true
        const excerpt = pendingExcerpt
        const appendExcerpt = async () => {
            setExcerptSaving(true)
            setNoteError(null)
            try {
                let targetId = activeNoteId
                let targetTitle = noteTitle.trim() || readingNoteTitle
                let baseBody = noteBody
                if (targetId === null) {
                    const created = await createNote(
                        searchSpaceId,
                        readingNoteTitle,
                    )
                    targetId = created.id
                    targetTitle = created.title || readingNoteTitle
                    baseBody = ""
                    setNotes((previous) => [
                        created,
                        ...previous.filter((note) => note.id !== created.id),
                    ])
                    setActiveNoteId(created.id)
                    setNoteTitle(targetTitle)
                    setNoteBody("")
                    setLastSavedAt(
                        created.updated_at ?? created.created_at ?? null,
                    )
                }
                const excerptBlock = formatExcerptMarkdown(
                    excerpt,
                    item.title,
                )
                const nextBody = baseBody.trimEnd()
                    ? `${baseBody.trimEnd()}\n\n${excerptBlock}`
                    : excerptBlock
                const result = await saveEditorContent(
                    searchSpaceId,
                    targetId,
                    textToNoteBlocknote(targetTitle, nextBody),
                )
                setNoteBody(nextBody)
                setNoteTitle(targetTitle)
                setLastSavedAt(result.updated_at)
                setNotes((previous) =>
                    previous.map((note) =>
                        note.id === targetId
                            ? {
                                  ...note,
                                  title: targetTitle,
                                  updated_at: result.updated_at,
                              }
                            : note,
                    ),
                )
                showToast("已摘录并保存至笔记")
            } catch (appendError: unknown) {
                setNoteError(
                    errorMessage(
                        appendError,
                        "摘录并保存到笔记失败，请重试。",
                    ),
                )
            } finally {
                excerptBusyRef.current = false
                setExcerptSaving(false)
                onPendingExcerptConsumed()
            }
        }
        void appendExcerpt()
    }, [
        activeNoteId,
        editorLoading,
        item.title,
        noteBody,
        noteTitle,
        notesLoading,
        notesReady,
        onPendingExcerptConsumed,
        open,
        pendingExcerpt,
        readingNoteTitle,
        searchSpaceId,
        showToast,
    ])

    // ------------------------------------------------------------------
    // Glossary and background translation jobs
    // ------------------------------------------------------------------
    const [scopeFilter, setScopeFilter] =
        React.useState<ScopeFilter>("book")
    const [allTerms, setAllTerms] = React.useState<GlossaryTermRead[]>([])
    const [termsLoading, setTermsLoading] = React.useState(false)
    const [termsError, setTermsError] = React.useState<string | null>(null)
    const [termSource, setTermSource] = React.useState("")
    const [termTarget, setTermTarget] = React.useState("")
    const [termNotes, setTermNotes] = React.useState("")
    const [savingTerm, setSavingTerm] = React.useState(false)
    const [deletingTermId, setDeletingTermId] = React.useState<number | null>(
        null,
    )
    const [jobs, setJobs] = React.useState<TranslationJobRead[]>([])
    const [jobsLoading, setJobsLoading] = React.useState(false)
    const [jobsError, setJobsError] = React.useState<string | null>(null)
    const [cancellingJobId, setCancellingJobId] = React.useState<number | null>(
        null,
    )

    const loadTerms = React.useCallback(async () => {
        setTermsLoading(true)
        setTermsError(null)
        try {
            setAllTerms(await getGlossaryTerms(searchSpaceId))
        } catch (loadError: unknown) {
            setTermsError(
                errorMessage(loadError, "读取术语表失败。"),
            )
        } finally {
            setTermsLoading(false)
        }
    }, [searchSpaceId])

    const loadJobs = React.useCallback(async () => {
        setJobsLoading(true)
        setJobsError(null)
        try {
            setJobs(await getTranslationJobs(item.id))
        } catch (loadError: unknown) {
            setJobsError(
                errorMessage(loadError, "读取后台预翻译任务失败。"),
            )
        } finally {
            setJobsLoading(false)
        }
    }, [item.id])

    React.useEffect(() => {
        if (!open || activeTab !== "terms") return
        void loadTerms()
        void loadJobs()
    }, [activeTab, loadJobs, loadTerms, open])

    const visibleTerms = allTerms.filter((term) =>
        scopeFilter === "book"
            ? term.reader_item_id === item.id
            : term.reader_item_id === null ||
              term.reader_item_id === undefined,
    )
    const activeJobs = jobs.filter(isActiveJob)
    const recentJobs = jobs.filter((job) => !isActiveJob(job))
    const hasActiveJobs = activeJobs.length > 0

    React.useEffect(() => {
        if (!open || activeTab !== "terms" || !hasActiveJobs) return
        const timer = window.setInterval(() => {
            if (
                typeof document === "undefined" ||
                document.visibilityState === "visible"
            ) {
                void loadJobs()
            }
        }, 3000)
        return () => window.clearInterval(timer)
    }, [activeTab, hasActiveJobs, loadJobs, open])

    const handleCreateTerm = async (
        event: React.FormEvent<HTMLFormElement>,
    ) => {
        event.preventDefault()
        const source = termSource.trim()
        const target = termTarget.trim()
        if (!source || !target || savingTerm) return
        setSavingTerm(true)
        setTermsError(null)
        try {
            const created = await createGlossaryTerm({
                search_space_id: searchSpaceId,
                reader_item_id: scopeFilter === "book" ? item.id : null,
                source_term: source,
                target_term: target,
                notes: termNotes.trim() || null,
            })
            setAllTerms((previous) => [...previous, created])
            setTermSource("")
            setTermTarget("")
            setTermNotes("")
            showToast("术语已添加")
        } catch (createError: unknown) {
            setTermsError(
                errorMessage(createError, "新增术语失败，请检查是否重复。"),
            )
        } finally {
            setSavingTerm(false)
        }
    }

    const handleDeleteTerm = async (termId: number) => {
        if (deletingTermId !== null) return
        setDeletingTermId(termId)
        setTermsError(null)
        try {
            await deleteGlossaryTerm(termId)
            setAllTerms((previous) =>
                previous.filter((term) => term.id !== termId),
            )
        } catch (deleteError: unknown) {
            setTermsError(
                errorMessage(deleteError, "删除术语失败，请重试。"),
            )
        } finally {
            setDeletingTermId(null)
        }
    }

    const handleCancelJob = async (job: TranslationJobRead) => {
        if (job.id === null || job.id === undefined || cancellingJobId !== null) {
            return
        }
        const jobId = job.id
        setCancellingJobId(jobId)
        setJobsError(null)
        try {
            const updated = await cancelTranslationJob(jobId)
            setJobs((previous) =>
                previous.map((candidate) =>
                    candidate.id === jobId ? updated : candidate,
                ),
            )
        } catch (cancelError: unknown) {
            setJobsError(
                errorMessage(cancelError, "取消预翻译任务失败，请重试。"),
            )
        } finally {
            setCancellingJobId(null)
        }
    }

    const selectTab = (tab: CompanionTab) => {
        if (tab !== "ai") {
            setActiveCitationId(null)
            setActiveCitation(null)
        }
        onTabChange(tab)
    }

    const handleCitationClick = React.useCallback(
        (message: TaiyiChatMessage, citationId: string) => {
            setActiveCitationId(citationId)
            setActiveCitation(message.citations?.[citationId] ?? null)
        },
        [],
    )

    const closeCitation = React.useCallback(() => {
        setActiveCitationId(null)
        setActiveCitation(null)
    }, [])

    const renderJobCard = (job: TranslationJobRead, active: boolean) => {
        const status = jobStatusMeta(job.status)
        const total = Math.max(0, job.total_blocks)
        const percent =
            total > 0
                ? Math.min(
                      100,
                      Math.round((job.completed_blocks / total) * 100),
                  )
                : job.status === "completed"
                  ? 100
                  : 0
        return (
            <div
                key={job.id ?? `${job.status}-${job.created_at ?? ""}`}
                className="rounded-2xl border border-border/70 bg-background/65 p-3"
            >
                <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                            <span
                                className={cn(
                                    "rounded-full border px-2 py-0.5 text-[10px] font-semibold",
                                    status.className,
                                )}
                            >
                                {status.label}
                            </span>
                            <span className="truncate text-[11px] font-semibold text-foreground">
                                {job.target_lang} · {job.style}
                            </span>
                        </div>
                        <p className="mt-1 text-[10px] text-muted-foreground">
                            {job.chapter_id === null ||
                            job.chapter_id === undefined
                                ? "整书预翻译"
                                : `章节 #${job.chapter_id}`}
                            {formatTimestamp(job.updated_at)
                                ? ` · ${formatTimestamp(job.updated_at)}`
                                : ""}
                        </p>
                    </div>
                    {active && job.id !== null && job.id !== undefined && (
                        <button
                            type="button"
                            onClick={() => void handleCancelJob(job)}
                            disabled={cancellingJobId !== null}
                            className="shrink-0 rounded-full border border-destructive/25 px-2 py-1 text-[10px] font-semibold text-destructive transition hover:bg-destructive/10 disabled:opacity-50"
                        >
                            {cancellingJobId === job.id ? "取消中…" : "取消任务"}
                        </button>
                    )}
                </div>
                <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted">
                    <div
                        className={cn(
                            "h-full rounded-full transition-all",
                            job.status === "failed"
                                ? "bg-destructive"
                                : job.status === "completed"
                                  ? "bg-emerald-500"
                                  : "bg-primary",
                        )}
                        style={{ width: `${percent}%` }}
                    />
                </div>
                <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-muted-foreground">
                    <span>完成 {job.completed_blocks}</span>
                    <span>跳过 {job.skipped_blocks}</span>
                    <span>失败 {job.failed_blocks}</span>
                    <span>共 {job.total_blocks}</span>
                </div>
                {job.error_message && (
                    <p className="mt-1.5 line-clamp-2 text-[10px] leading-4 text-destructive">
                        {job.error_message}
                    </p>
                )}
            </div>
        )
    }

    return (
        <>
            <button
                type="button"
                aria-label="关闭伴读遮罩"
                className={cn(
                    "fixed inset-0 z-30 bg-black/30 backdrop-blur-[1px] xl:hidden",
                    open ? "block" : "hidden",
                )}
                onClick={onClose}
            />
            <aside
                role="complementary"
                aria-label="阅读伴读"
                className={cn(
                    "fixed inset-y-0 right-0 z-40 w-[360px] max-w-[100vw] shrink-0 flex-col border-l border-border/70 bg-card/95 shadow-2xl backdrop-blur xl:relative xl:inset-auto xl:z-auto xl:h-full xl:shadow-none",
                    open ? "flex" : "hidden",
                )}
            >
                <div className="flex items-center justify-between gap-3 border-b border-border/70 px-4 py-3">
                    <div>
                        <p className="text-[10px] font-semibold uppercase tracking-[0.2em] text-muted-foreground">
                            Companion
                        </p>
                        <h2 className="font-display text-base text-foreground">
                            阅读伴读
                        </h2>
                    </div>
                    <button
                        type="button"
                        onClick={onClose}
                        aria-label="关闭伴读"
                        title="关闭伴读"
                        className="inline-flex h-8 w-8 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted hover:text-foreground"
                    >
                        <X className="h-4 w-4" />
                    </button>
                </div>

                <div className="px-4 pt-3">
                    <div className="flex rounded-full border border-border/70 bg-background/60 p-1">
                        {TABS.map((tab) => (
                            <button
                                key={tab.id}
                                type="button"
                                onClick={() => selectTab(tab.id)}
                                aria-pressed={activeTab === tab.id}
                                className={cn(
                                    "inline-flex min-w-0 flex-1 items-center justify-center whitespace-nowrap rounded-full px-2 py-1.5 text-[11px] font-semibold transition",
                                    activeTab === tab.id
                                        ? "bg-primary text-primary-foreground shadow-sm"
                                        : "text-muted-foreground hover:text-foreground",
                                )}
                            >
                                {tab.label}
                            </button>
                        ))}
                    </div>
                </div>

                {activeTab === "ai" && (
                    <div className="flex min-h-0 flex-1 flex-col">
                        <div className="flex items-center gap-2 px-4 pt-3">
                            <select
                                aria-label="选择伴读对话"
                                value={selectedThreadId ?? ""}
                                onChange={(event) => {
                                    const nextId = Number(event.target.value)
                                    if (
                                        Number.isInteger(nextId) &&
                                        nextId > 0
                                    ) {
                                        void loadThread(nextId)
                                    }
                                }}
                                disabled={
                                    threadsLoading || creatingThread || isLoading
                                }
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
                                        {threads.length > 1
                                            ? ` · #${thread.id}`
                                            : ""}
                                    </option>
                                ))}
                            </select>
                            <button
                                type="button"
                                onClick={() =>
                                    void createCompanionThread()
                                }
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
                                        setThreadReloadToken(
                                            (value) => value + 1,
                                        )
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
                                            handleCitationClick(
                                                message,
                                                citationId,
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
                                        onClick={() =>
                                            void sendStructuredMessage(prompt)
                                        }
                                        disabled={
                                            isLoading || creatingThread
                                        }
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
                                        if (
                                            event.key === "Enter" &&
                                            !event.shiftKey
                                        ) {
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
                                            !input.trim() ||
                                            isLoading ||
                                            creatingThread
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
                )}

                {activeTab === "notes" && (
                    <div className="flex min-h-0 flex-1 flex-col">
                        <div className="flex items-center gap-2 px-4 pt-3">
                            <select
                                aria-label="选择阅读笔记"
                                value={activeNoteId ?? ""}
                                onChange={(event) => {
                                    const nextId = Number(event.target.value)
                                    if (
                                        Number.isInteger(nextId) &&
                                        nextId > 0
                                    ) {
                                        void openNote(nextId)
                                    }
                                }}
                                disabled={
                                    notesLoading ||
                                    editorLoading ||
                                    creatingNote ||
                                    noteSaving
                                }
                                className="h-8 min-w-0 flex-1 rounded-full border border-border/70 bg-background/70 px-3 text-[11px] font-medium text-foreground outline-none focus:ring-2 focus:ring-primary/20 disabled:opacity-60"
                            >
                                {activeNoteId === null && (
                                    <option value="">
                                        {notes.length === 0
                                            ? "暂无阅读笔记"
                                            : "选择阅读笔记"}
                                    </option>
                                )}
                                {notes.map((note) => (
                                    <option key={note.id} value={note.id}>
                                        {note.title}
                                    </option>
                                ))}
                            </select>
                            <button
                                type="button"
                                onClick={() => void handleCreateNote()}
                                disabled={creatingNote || noteSaving}
                                title={`新建 ${readingNoteTitle}`}
                                className="inline-flex h-8 shrink-0 items-center gap-1 rounded-full border border-border/70 bg-background/70 px-2.5 text-[11px] font-semibold text-muted-foreground transition hover:text-foreground disabled:opacity-50"
                            >
                                {creatingNote ? (
                                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                    <Plus className="h-3.5 w-3.5" />
                                )}
                                新建
                            </button>
                        </div>

                        {(toast || excerptSaving) && (
                            <div className="mx-4 mt-3 flex items-center gap-1.5 rounded-2xl border border-emerald-500/25 bg-emerald-50/80 px-3 py-2 text-[11px] font-semibold text-emerald-800">
                                {excerptSaving ? (
                                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                    <Check className="h-3.5 w-3.5" />
                                )}
                                {excerptSaving
                                    ? "正在摘录并保存至笔记…"
                                    : toast}
                            </div>
                        )}

                        {noteError && (
                            <div className="mx-4 mt-3 flex items-start gap-2 rounded-2xl border border-destructive/30 bg-destructive/5 px-3 py-2 text-[11px] text-destructive">
                                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                                <span className="min-w-0 flex-1 break-words">
                                    {noteError}
                                </span>
                                <button
                                    type="button"
                                    onClick={() =>
                                        setNotesReloadToken(
                                            (value) => value + 1,
                                        )
                                    }
                                    className="shrink-0 font-semibold underline"
                                >
                                    重试
                                </button>
                            </div>
                        )}

                        <div className="flex min-h-0 flex-1 flex-col px-4 py-3">
                            {notesLoading || editorLoading ? (
                                <div className="flex flex-1 items-center justify-center gap-2 text-xs text-muted-foreground">
                                    <Loader2 className="h-4 w-4 animate-spin text-primary" />
                                    {notesLoading
                                        ? "正在读取阅读笔记…"
                                        : "正在打开笔记内容…"}
                                </div>
                            ) : activeNoteId === null ? (
                                <div className="flex flex-1 flex-col items-center justify-center rounded-2xl border border-dashed border-border/70 bg-background/45 px-4 py-8 text-center">
                                    <NotebookPen className="h-6 w-6 text-primary/70" />
                                    <p className="mt-3 text-sm font-semibold text-foreground">
                                        还没有这篇书的阅读笔记
                                    </p>
                                    <p className="mt-1 text-[11px] leading-5 text-muted-foreground">
                                        点击「新建」创建《{readingNoteTitle}》，或在正文段落点击「摘录到笔记」自动创建并保存。
                                    </p>
                                    <button
                                        type="button"
                                        onClick={() => void handleCreateNote()}
                                        disabled={creatingNote}
                                        className="mt-4 inline-flex h-8 items-center gap-1.5 rounded-full bg-primary px-3 text-[11px] font-semibold text-primary-foreground disabled:opacity-50"
                                    >
                                        <Plus className="h-3.5 w-3.5" />
                                        新建阅读笔记
                                    </button>
                                </div>
                            ) : (
                                <div className="flex min-h-0 flex-1 flex-col">
                                    <label className="text-[11px] font-semibold text-muted-foreground">
                                        标题
                                        <input
                                            value={noteTitle}
                                            onChange={(event) =>
                                                setNoteTitle(event.target.value)
                                            }
                                            className="mt-1.5 w-full rounded-2xl border border-border/70 bg-background/70 px-3 py-2 text-sm font-semibold text-foreground outline-none focus:ring-2 focus:ring-primary/20"
                                        />
                                    </label>
                                    <label className="mt-3 flex min-h-0 flex-1 flex-col text-[11px] font-semibold text-muted-foreground">
                                        正文
                                        <textarea
                                            value={noteBody}
                                            onChange={(event) =>
                                                setNoteBody(event.target.value)
                                            }
                                            placeholder="记录你的想法、要点或总结…"
                                            className="mt-1.5 min-h-[220px] w-full flex-1 resize-y rounded-2xl border border-border/70 bg-background/70 px-3 py-2 text-sm leading-6 text-foreground outline-none focus:ring-2 focus:ring-primary/20"
                                        />
                                    </label>
                                    <div className="mt-3 flex items-center justify-between gap-3">
                                        <p className="text-[10px] text-muted-foreground">
                                            {lastSavedAt
                                                ? `上次保存 ${formatTimestamp(lastSavedAt) ?? lastSavedAt}`
                                                : "尚未保存"}
                                        </p>
                                        <button
                                            type="button"
                                            onClick={() => void handleSaveNote()}
                                            disabled={noteSaving || excerptSaving}
                                            className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full bg-primary px-3.5 text-[11px] font-semibold text-primary-foreground shadow-sm transition hover:bg-primary/90 disabled:opacity-50"
                                        >
                                            {noteSaving ? (
                                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                            ) : (
                                                <Save className="h-3.5 w-3.5" />
                                            )}
                                            {noteSaving ? "保存中…" : "保存笔记"}
                                        </button>
                                    </div>
                                </div>
                            )}
                        </div>
                    </div>
                )}

                {activeTab === "terms" && (
                    <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 py-4">
                        <section className="space-y-3">
                            <div className="flex items-center justify-between gap-2">
                                <div>
                                    <h3 className="text-xs font-semibold text-foreground">
                                        术语表管理
                                    </h3>
                                    <p className="mt-0.5 text-[10px] text-muted-foreground">
                                        新增术语将在后续翻译与单段重译中自动生效
                                    </p>
                                </div>
                                <div className="flex shrink-0 rounded-full border border-border/70 bg-background/60 p-0.5">
                                    {(
                                        [
                                            ["book", "本书专属"],
                                            ["global", "空间全局"],
                                        ] as const
                                    ).map(([value, label]) => (
                                        <button
                                            key={value}
                                            type="button"
                                            onClick={() =>
                                                setScopeFilter(value)
                                            }
                                            aria-pressed={
                                                scopeFilter === value
                                            }
                                            className={cn(
                                                "rounded-full px-2 py-1 text-[10px] font-semibold transition",
                                                scopeFilter === value
                                                    ? "bg-primary text-primary-foreground"
                                                    : "text-muted-foreground hover:text-foreground",
                                            )}
                                        >
                                            {label}
                                        </button>
                                    ))}
                                </div>
                            </div>

                            <form
                                onSubmit={(event) => void handleCreateTerm(event)}
                                className="space-y-2 rounded-2xl border border-border/70 bg-background/55 p-3"
                            >
                                <div className="grid grid-cols-2 gap-2">
                                    <input
                                        value={termSource}
                                        onChange={(event) =>
                                            setTermSource(event.target.value)
                                        }
                                        placeholder="原文术语"
                                        aria-label="原文术语"
                                        maxLength={500}
                                        className="h-8 min-w-0 rounded-xl border border-border/70 bg-background/80 px-2.5 text-xs text-foreground outline-none focus:ring-2 focus:ring-primary/20"
                                    />
                                    <input
                                        value={termTarget}
                                        onChange={(event) =>
                                            setTermTarget(event.target.value)
                                        }
                                        placeholder="目标译名"
                                        aria-label="目标译名"
                                        maxLength={500}
                                        className="h-8 min-w-0 rounded-xl border border-border/70 bg-background/80 px-2.5 text-xs text-foreground outline-none focus:ring-2 focus:ring-primary/20"
                                    />
                                </div>
                                <input
                                    value={termNotes}
                                    onChange={(event) =>
                                        setTermNotes(event.target.value)
                                    }
                                    placeholder="备注（可选）"
                                    aria-label="术语备注"
                                    maxLength={4000}
                                    className="h-8 w-full rounded-xl border border-border/70 bg-background/80 px-2.5 text-xs text-foreground outline-none focus:ring-2 focus:ring-primary/20"
                                />
                                <button
                                    type="submit"
                                    disabled={
                                        savingTerm ||
                                        !termSource.trim() ||
                                        !termTarget.trim()
                                    }
                                    className="inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-full bg-primary text-[11px] font-semibold text-primary-foreground shadow-sm transition hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50"
                                >
                                    {savingTerm ? (
                                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                    ) : (
                                        <Plus className="h-3.5 w-3.5" />
                                    )}
                                    {scopeFilter === "book"
                                        ? "添加到本书专属术语"
                                        : "添加到空间全局术语"}
                                </button>
                            </form>

                            {termsError && (
                                <div className="flex items-start gap-2 rounded-xl border border-destructive/30 bg-destructive/5 px-3 py-2 text-[11px] text-destructive">
                                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                                    <span className="min-w-0 flex-1 break-words">
                                        {termsError}
                                    </span>
                                </div>
                            )}

                            {termsLoading ? (
                                <div className="flex items-center justify-center gap-2 py-3 text-[11px] text-muted-foreground">
                                    <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
                                    正在读取术语表…
                                </div>
                            ) : visibleTerms.length === 0 ? (
                                <div className="rounded-2xl border border-dashed border-border/70 bg-background/40 px-3 py-4 text-center text-[11px] text-muted-foreground">
                                    {scopeFilter === "book"
                                        ? "还没有本书专属术语。"
                                        : "还没有空间全局术语。"}
                                </div>
                            ) : (
                                <div className="space-y-2">
                                    {visibleTerms.map((term) => (
                                        <div
                                            key={term.id}
                                            className="flex items-start gap-2 rounded-2xl border border-border/65 bg-background/60 px-3 py-2.5"
                                        >
                                            <div className="min-w-0 flex-1 text-xs">
                                                <p className="break-words font-semibold text-foreground">
                                                    {term.source_term}
                                                    <span className="mx-1 text-primary">
                                                        →
                                                    </span>
                                                    {term.target_term}
                                                </p>
                                                {term.notes && (
                                                    <p className="mt-1 break-words text-[10px] leading-4 text-muted-foreground">
                                                        {term.notes}
                                                    </p>
                                                )}
                                            </div>
                                            <button
                                                type="button"
                                                onClick={() =>
                                                    void handleDeleteTerm(
                                                        term.id,
                                                    )
                                                }
                                                disabled={
                                                    deletingTermId !== null
                                                }
                                                aria-label={`删除术语 ${term.source_term}`}
                                                title="删除术语"
                                                className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-muted-foreground/70 transition hover:bg-destructive/10 hover:text-destructive disabled:opacity-50"
                                            >
                                                {deletingTermId === term.id ? (
                                                    <Loader2 className="h-3 w-3 animate-spin" />
                                                ) : (
                                                    <Trash2 className="h-3.5 w-3.5" />
                                                )}
                                            </button>
                                        </div>
                                    ))}
                                </div>
                            )}
                        </section>

                        <section className="space-y-3 border-t border-border/60 pt-4">
                            <div className="flex items-center justify-between gap-2">
                                <div>
                                    <h3 className="text-xs font-semibold text-foreground">
                                        后台预翻译任务
                                    </h3>
                                    <p className="mt-0.5 text-[10px] text-muted-foreground">
                                        活跃任务每 3 秒自动刷新
                                    </p>
                                </div>
                                <button
                                    type="button"
                                    onClick={() => void loadJobs()}
                                    disabled={jobsLoading}
                                    aria-label="刷新预翻译任务"
                                    title="刷新预翻译任务"
                                    className="inline-flex h-7 w-7 items-center justify-center rounded-full border border-border/70 text-muted-foreground transition hover:text-foreground disabled:opacity-50"
                                >
                                    <RefreshCw
                                        className={cn(
                                            "h-3.5 w-3.5",
                                            jobsLoading && "animate-spin",
                                        )}
                                    />
                                </button>
                            </div>

                            {jobsError && (
                                <div className="flex items-start gap-2 rounded-xl border border-destructive/30 bg-destructive/5 px-3 py-2 text-[11px] text-destructive">
                                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                                    <span className="min-w-0 flex-1 break-words">
                                        {jobsError}
                                    </span>
                                </div>
                            )}

                            {jobsLoading && jobs.length === 0 ? (
                                <div className="flex items-center justify-center gap-2 py-3 text-[11px] text-muted-foreground">
                                    <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
                                    正在读取预翻译任务…
                                </div>
                            ) : jobs.length === 0 ? (
                                <div className="rounded-2xl border border-dashed border-border/70 bg-background/40 px-3 py-4 text-center text-[11px] text-muted-foreground">
                                    暂无预翻译任务。可在翻译设置中创建整书或章节任务。
                                </div>
                            ) : (
                                <div className="space-y-3">
                                    {activeJobs.length > 0 && (
                                        <div className="space-y-2">
                                            <p className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                                                活跃任务
                                            </p>
                                            {activeJobs.map((job) =>
                                                renderJobCard(job, true),
                                            )}
                                        </div>
                                    )}
                                    {recentJobs.length > 0 && (
                                        <div className="space-y-2">
                                            <p className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                                                最近任务
                                            </p>
                                            {recentJobs.map((job) =>
                                                renderJobCard(job, false),
                                            )}
                                        </div>
                                    )}
                                </div>
                            )}
                        </section>
                    </div>
                )}
            </aside>

            <CitationDrawer
                citationId={activeCitationId}
                searchSpaceId={searchSpaceId}
                citation={activeCitation}
                onClose={closeCitation}
            />
        </>
    )
}

"use client"

import * as React from "react"
import {
    AlertTriangle,
    Check,
    Loader2,
    NotebookPen,
    Plus,
    Save,
} from "lucide-react"
import {
    createNote,
    getEditorContent,
    getNotes,
    saveEditorContent,
    type BlockNoteBlock,
    type Document,
    type ReaderItem,
} from "@/lib/api"
import {
    blocknoteToText,
    buildNoteBlock,
    errorMessage,
    formatExcerptMarkdown,
    formatTimestamp,
    textToNoteBlocknote,
    type CompanionPendingExcerpt,
} from "./types"

export interface CompanionNotesTabProps {
    open: boolean
    active: boolean
    searchSpaceId: number
    item: ReaderItem
    pendingExcerpt: CompanionPendingExcerpt | null
    onPendingExcerptConsumed: () => void
}

export function CompanionNotesTab({
    open,
    active,
    searchSpaceId,
    item,
    pendingExcerpt,
    onPendingExcerptConsumed,
}: CompanionNotesTabProps) {
    const readingNoteTitle = `阅读笔记 · ${item.title}`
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
    const noteBlocksRef = React.useRef<BlockNoteBlock[]>([])
    const noteBodyDirtyRef = React.useRef(false)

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
            const rawBlocks = Array.isArray(content.blocknote_document)
                ? content.blocknote_document
                : []
            noteBlocksRef.current = rawBlocks
            noteBodyDirtyRef.current = false
            const rawText = blocknoteToText(rawBlocks)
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
                    noteBlocksRef.current = []
                    noteBodyDirtyRef.current = false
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
            const createdTitle = created.title || readingNoteTitle
            noteBlocksRef.current = [buildNoteBlock(createdTitle)]
            noteBodyDirtyRef.current = false
            setNotes((previous) => [
                created,
                ...previous.filter((note) => note.id !== created.id),
            ])
            setActiveNoteId(created.id)
            setNoteTitle(createdTitle)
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
            let blocksToSave: BlockNoteBlock[]
            if (!noteBodyDirtyRef.current && noteBlocksRef.current.length > 0) {
                const existing = [...noteBlocksRef.current]
                existing[0] = buildNoteBlock(title)
                blocksToSave = existing
            } else {
                blocksToSave = textToNoteBlocknote(title, noteBody)
            }
            const result = await saveEditorContent(
                searchSpaceId,
                activeNoteId,
                blocksToSave,
            )
            noteBlocksRef.current = blocksToSave
            noteBodyDirtyRef.current = false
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
                const bookNote = notes.find(
                    (note) => note.title === readingNoteTitle,
                )
                let targetId: number | null = bookNote?.id ?? null
                let targetTitle = bookNote?.title || readingNoteTitle
                let baseBlocks: BlockNoteBlock[] = []
                let baseBody = ""

                if (targetId !== null && targetId === activeNoteId) {
                    targetTitle = noteTitle.trim() || targetTitle
                    if (noteBodyDirtyRef.current) {
                        baseBlocks = textToNoteBlocknote(targetTitle, noteBody)
                    } else {
                        baseBlocks = [...noteBlocksRef.current]
                    }
                    baseBody = noteBody
                } else if (targetId !== null) {
                    const content = await getEditorContent(
                        searchSpaceId,
                        targetId,
                    )
                    baseBlocks = Array.isArray(content.blocknote_document)
                        ? [...content.blocknote_document]
                        : []
                    const rawText = blocknoteToText(baseBlocks)
                    const normalizedTitle =
                        content.title?.trim() || targetTitle
                    const lines = rawText.split("\n")
                    const bodyLines =
                        normalizedTitle && lines[0]?.trim() === normalizedTitle
                            ? lines.slice(1)
                            : lines
                    targetTitle = normalizedTitle
                    baseBody = bodyLines.join("\n").trimStart()
                    setActiveNoteId(targetId)
                } else {
                    const created = await createNote(
                        searchSpaceId,
                        readingNoteTitle,
                    )
                    targetId = created.id
                    targetTitle = created.title || readingNoteTitle
                    baseBlocks = [buildNoteBlock(targetTitle)]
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

                const nonEmptyBlocks = baseBlocks.filter((block, idx) => {
                    if (idx === 0) return true
                    return (
                        (Array.isArray(block.content) &&
                            block.content.length > 0) ||
                        (Array.isArray(block.children) &&
                            block.children.length > 0)
                    )
                })
                const normalizedBaseBlocks =
                    nonEmptyBlocks.length === 0 ||
                    !blocknoteToText([nonEmptyBlocks[0]]).trim()
                        ? [
                              buildNoteBlock(targetTitle),
                              ...nonEmptyBlocks.slice(1),
                          ]
                        : nonEmptyBlocks

                const excerptBlock = formatExcerptMarkdown(
                    excerpt,
                    item.title,
                )
                const nextBlocks: BlockNoteBlock[] = [
                    ...normalizedBaseBlocks,
                    buildNoteBlock(excerptBlock),
                ]
                const nextBody = baseBody.trimEnd()
                    ? `${baseBody.trimEnd()}\n\n${excerptBlock}`
                    : excerptBlock
                const result = await saveEditorContent(
                    searchSpaceId,
                    targetId,
                    nextBlocks,
                )
                noteBlocksRef.current = nextBlocks
                noteBodyDirtyRef.current = false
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
        notes,
        notesLoading,
        notesReady,
        onPendingExcerptConsumed,
        open,
        pendingExcerpt,
        readingNoteTitle,
        searchSpaceId,
        showToast,
    ])

    if (!active) return null

    return (
        <div className="flex min-h-0 flex-1 flex-col">
            <div className="flex items-center gap-2 px-4 pt-3">
                <select
                    aria-label="选择阅读笔记"
                    value={activeNoteId ?? ""}
                    onChange={(event) => {
                        const nextId = Number(event.target.value)
                        if (Number.isInteger(nextId) && nextId > 0) {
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
                    {excerptSaving ? "正在摘录并保存至笔记…" : toast}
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
                            setNotesReloadToken((value) => value + 1)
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
                            点击「新建」创建《{readingNoteTitle}
                            》，或在正文段落点击「摘录到笔记」自动创建并保存。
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
                                onChange={(event) => {
                                    noteBodyDirtyRef.current = true
                                    setNoteBody(event.target.value)
                                }}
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
    )
}

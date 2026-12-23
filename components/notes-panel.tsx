"use client"

import * as React from "react"
import { ArrowLeft, BookPlus, FileText, Loader2, NotebookPen, Plus, Save, Trash2 } from "lucide-react"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { SendToBookModal } from "@/components/books/send-to-book-modal"
import {
    createNote,
    deleteNote,
    getEditorContent,
    getNotes,
    saveEditorContent,
    type Document,
} from "@/lib/api"

interface NotesPanelProps {
    searchSpaceId: number | null
}

type BlockNoteContentItem =
    | string
    | {
          type?: string
          text?: string
          styles?: Record<string, unknown>
      }

type BlockNoteBlock = {
    type?: string
    content?: BlockNoteContentItem[]
    children?: BlockNoteBlock[]
}

const buildBlock = (text: string): BlockNoteBlock => ({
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
})

const blocknoteToText = (blocks: BlockNoteBlock[] | undefined | null): string => {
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
        const children = Array.isArray(block?.children) ? block.children : []
        children.forEach((child) => {
            const childText = flattenBlock(child)
            if (childText) childLines.push(childText)
        })

        if (childLines.length > 0) {
            if (line) {
                return [line, ...childLines].join("\n")
            }
            return childLines.join("\n")
        }
        return line
    }

    blocks.forEach((block) => {
        const line = flattenBlock(block)
        if (line) lines.push(line)
    })

    return lines.join("\n")
}

const textToBlocknote = (title: string, body: string): BlockNoteBlock[] => {
    const blocks: BlockNoteBlock[] = []
    const safeTitle = title.trim()
    if (safeTitle) {
        blocks.push(buildBlock(safeTitle))
    }

    const paragraphs = body
        .split(/\n{2,}/)
        .map((part) => part.trim())
        .filter(Boolean)

    if (paragraphs.length === 0 && blocks.length === 0) {
        blocks.push(buildBlock(""))
    } else {
        paragraphs.forEach((paragraph) => {
            blocks.push(buildBlock(paragraph))
        })
    }

    return blocks
}

export function NotesPanel({ searchSpaceId }: NotesPanelProps) {
    const [notes, setNotes] = React.useState<Document[]>([])
    const [loading, setLoading] = React.useState(true)
    const [activeNoteId, setActiveNoteId] = React.useState<number | null>(null)
    const [isDraftingNew, setIsDraftingNew] = React.useState(false)
    const [noteTitle, setNoteTitle] = React.useState("")
    const [noteBody, setNoteBody] = React.useState("")
    const [editorLoading, setEditorLoading] = React.useState(false)
    const [saving, setSaving] = React.useState(false)
    const [lastSavedAt, setLastSavedAt] = React.useState<string | null>(null)
    const [sendToBookOpen, setSendToBookOpen] = React.useState(false)

    const fetchNotes = React.useCallback(async () => {
        if (!searchSpaceId) return
        setLoading(true)
        try {
            const items = await getNotes(searchSpaceId)
            setNotes(items)
        } catch (error) {
            console.error("Failed to load notes", error)
        } finally {
            setLoading(false)
        }
    }, [searchSpaceId])

    React.useEffect(() => {
        if (!searchSpaceId) return
        fetchNotes()
    }, [fetchNotes, searchSpaceId])

    React.useEffect(() => {
        setActiveNoteId(null)
        setIsDraftingNew(false)
        setNoteTitle("")
        setNoteBody("")
        setLastSavedAt(null)
    }, [searchSpaceId])

    const activeNoteIdRef = React.useRef(activeNoteId)
    activeNoteIdRef.current = activeNoteId

    React.useEffect(() => {
        const handleDocumentsUpdated = (event: Event) => {
            const detail = (
                event as CustomEvent<{
                    searchSpaceId?: number
                    deletedDocumentId?: number
                    source?: string
                }>
            ).detail
            if (
                !searchSpaceId ||
                detail?.searchSpaceId !== searchSpaceId ||
                detail?.source === "notes"
            ) {
                return
            }
            if (
                typeof detail.deletedDocumentId === "number" &&
                activeNoteIdRef.current === detail.deletedDocumentId
            ) {
                setActiveNoteId(null)
                setNoteBody("")
                setNoteTitle("")
                setLastSavedAt(null)
            }
            void fetchNotes()
        }
        window.addEventListener("ty:documents-updated", handleDocumentsUpdated)
        return () => {
            window.removeEventListener(
                "ty:documents-updated",
                handleDocumentsUpdated,
            )
        }
    }, [fetchNotes, searchSpaceId])

    const openNote = async (noteId: number) => {
        if (!searchSpaceId) return
        setIsDraftingNew(false)
        setActiveNoteId(noteId)
        setEditorLoading(true)
        try {
            const content = await getEditorContent(searchSpaceId, noteId)
            const rawText = blocknoteToText(content.blocknote_document)
            const normalizedTitle = content.title?.trim() ?? ""
            const lines = rawText.split("\n")
            const bodyLines =
                normalizedTitle && lines[0]?.trim() === normalizedTitle
                    ? lines.slice(1)
                    : lines

            setNoteTitle(normalizedTitle || "未命名笔记")
            setNoteBody(bodyLines.join("\n").trimStart())
            setLastSavedAt(content.updated_at)
        } catch (error) {
            console.error("Failed to open note", error)
        } finally {
            setEditorLoading(false)
        }
    }

    const handleCreateNote = () => {
        if (!searchSpaceId) return
        setIsDraftingNew(true)
        setActiveNoteId(null)
        setNoteTitle("")
        setNoteBody("")
        setLastSavedAt(null)
    }

    const handleExitNewNote = () => {
        setIsDraftingNew(false)
        setNoteTitle("")
        setNoteBody("")
        setLastSavedAt(null)
    }

    const handleSave = async () => {
        if (!searchSpaceId || (!activeNoteId && !isDraftingNew)) return
        try {
            setSaving(true)
            let targetNoteId = activeNoteId
            const resolvedTitle =
                noteTitle.trim() || `未命名笔记 ${new Date().toLocaleDateString()}`
            if (!targetNoteId) {
                const created = await createNote(searchSpaceId, resolvedTitle)
                targetNoteId = created.id
            }
            const blocknote = textToBlocknote(resolvedTitle, noteBody)
            const result = await saveEditorContent(
                searchSpaceId,
                targetNoteId,
                blocknote,
            )
            setActiveNoteId(targetNoteId)
            setNoteTitle(resolvedTitle)
            setIsDraftingNew(false)
            setLastSavedAt(result.updated_at)
            await fetchNotes()
            window.dispatchEvent(
                new CustomEvent("ty:documents-updated", {
                    detail: { searchSpaceId, source: "notes" },
                }),
            )
        } catch (error) {
            console.error("Failed to save note", error)
            alert("保存失败")
        } finally {
            setSaving(false)
        }
    }

    const handleDelete = async (noteId: number) => {
        if (!searchSpaceId) return
        const target = notes.find((note) => note.id === noteId)
        const confirmed = window.confirm(
            `确定删除“${target?.title ?? "该笔记"}”吗？此操作无法撤销。`
        )
        if (!confirmed) return

        try {
            await deleteNote(searchSpaceId, noteId)
            setNotes((prev) => prev.filter((note) => note.id !== noteId))
            if (activeNoteId === noteId) {
                setActiveNoteId(null)
                setNoteBody("")
                setNoteTitle("")
                setLastSavedAt(null)
            }
            window.dispatchEvent(
                new CustomEvent("ty:documents-updated", {
                    detail: {
                        searchSpaceId,
                        deletedDocumentId: noteId,
                        source: "notes",
                    },
                }),
            )
        } catch (error) {
            console.error("Failed to delete note", error)
            alert("删除失败")
        }
    }

    return (
        <div className="flex h-full w-full animate-[lift-in_0.55s_ease] flex-col rounded-3xl border border-border/70 bg-card/60 shadow-[0_16px_40px_rgba(22,20,18,0.08)]">
            <div className="flex items-start justify-between gap-3 border-b border-border/70 px-4 py-3">
                <div>
                    <p className="text-xs font-semibold uppercase tracking-[0.2em] text-muted-foreground">
                        Notes
                    </p>
                    <h2 className="font-display text-base text-foreground">笔记</h2>
                </div>
                <div className="flex items-center gap-2">
                    {(activeNoteId || isDraftingNew) && searchSpaceId ? (
                        <Button
                            variant="outline"
                            className="h-8 gap-1.5 rounded-full border-border/70 text-xs"
                            aria-label="转入书稿素材"
                            onClick={() => setSendToBookOpen(true)}
                        >
                            <BookPlus className="h-3.5 w-3.5" />
                            转入书稿
                        </Button>
                    ) : null}
                    {isDraftingNew ? (
                        <Button
                            variant="outline"
                            className="h-8 rounded-full border-border/70 text-xs"
                            onClick={handleExitNewNote}
                            disabled={saving}
                        >
                            <ArrowLeft className="mr-1.5 h-3.5 w-3.5" />
                            返回列表
                        </Button>
                    ) : (
                        <Button
                            variant="outline"
                            className="h-8 rounded-full border-border/70 text-xs"
                            onClick={handleCreateNote}
                            disabled={!searchSpaceId}
                        >
                            <Plus className="mr-2 h-3.5 w-3.5" />
                            新建
                        </Button>
                    )}
                </div>
            </div>

            {!isDraftingNew && (
            <div className="flex max-h-[38%] flex-col gap-3 overflow-y-auto border-b border-border/70 px-4 py-4">
                {loading ? (
                    <div className="flex items-center justify-center py-6">
                        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
                    </div>
                ) : notes.length === 0 ? (
                    <div className="rounded-2xl border border-dashed border-border/70 bg-background/60 p-3 text-xs text-muted-foreground">
                        暂无笔记。点击右上角新建一个。
                    </div>
                ) : (
                    notes.map((note) => {
                        const isActive = note.id === activeNoteId
                        return (
                            <div
                                key={note.id}
                                role="button"
                                tabIndex={0}
                                onClick={() => openNote(note.id)}
                                onKeyDown={(event) => {
                                    if (event.key === "Enter" || event.key === " ") {
                                        event.preventDefault()
                                        openNote(note.id)
                                    }
                                }}
                                className={cn(
                                    "flex cursor-pointer items-start gap-3 rounded-2xl border border-transparent bg-background/70 px-4 py-3 text-left transition hover:border-border/70 focus:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                                    isActive && "border-primary/40 bg-primary/10"
                                )}
                            >
                                <span className="flex h-9 w-9 items-center justify-center rounded-2xl border border-border/70 bg-background/80">
                                    <NotebookPen className="h-4 w-4" />
                                </span>
                                <div className="min-w-0 flex-1">
                                    <p className="truncate text-sm font-semibold text-foreground">
                                        {note.title}
                                    </p>
                                    <p className="mt-1 text-xs text-muted-foreground">
                                        {note.updated_at
                                            ? new Date(note.updated_at).toLocaleDateString()
                                            : new Date(note.created_at).toLocaleDateString()}
                                    </p>
                                </div>
                                <button
                                    type="button"
                                    className="rounded-full p-2 text-muted-foreground hover:bg-muted/60"
                                    onClick={(event) => {
                                        event.stopPropagation()
                                        handleDelete(note.id)
                                    }}
                                >
                                    <Trash2 className="h-4 w-4" />
                                </button>
                            </div>
                        )
                    })
                )}
            </div>
            )}

            <div className="flex min-h-0 flex-1 flex-col px-5 py-4">
                {!activeNoteId && !isDraftingNew ? (
                    <div className="flex h-full flex-col items-center justify-center gap-2 text-xs text-muted-foreground">
                        <FileText className="h-6 w-6" />
                        选择一条笔记开始编辑。
                    </div>
                ) : editorLoading ? (
                    <div className="flex h-full items-center justify-center">
                        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
                    </div>
                ) : (
                    <>
                        <div className="flex min-h-0 flex-1 flex-col gap-3">
                            <div className="shrink-0">
                                <label className="text-xs text-muted-foreground">标题</label>
                                <input
                                    className="mt-2 w-full rounded-2xl border border-border/70 bg-background/70 px-3 py-2 text-sm font-semibold text-foreground outline-none focus:ring-2 focus:ring-ring"
                                    value={noteTitle}
                                    onChange={(event) => setNoteTitle(event.target.value)}
                                    placeholder="输入笔记标题..."
                                />
                            </div>
                            <div className="flex min-h-0 flex-1 flex-col">
                                <label className="text-xs text-muted-foreground">正文</label>
                                <textarea
                                    className="mt-2 min-h-[160px] w-full flex-1 resize-none rounded-2xl border border-border/70 bg-background/70 px-3 py-2 text-sm text-foreground outline-none focus:ring-2 focus:ring-ring"
                                    value={noteBody}
                                    onChange={(event) => setNoteBody(event.target.value)}
                                    placeholder="记录你的想法、要点或总结..."
                                />
                            </div>
                        </div>
                        <div className="mt-4 flex shrink-0 items-center justify-between gap-3">
                            <p className="text-xs text-muted-foreground">
                                {lastSavedAt
                                    ? `上次保存 ${new Date(lastSavedAt).toLocaleString()}`
                                    : "尚未保存"}
                            </p>
                            <Button
                                className="gap-2 rounded-full"
                                onClick={handleSave}
                                disabled={saving}
                            >
                                {saving ? (
                                    <Loader2 className="h-4 w-4 animate-spin" />
                                ) : (
                                    <Save className="h-4 w-4" />
                                )}
                                保存笔记
                            </Button>
                        </div>
                    </>
                )}
            </div>

            {searchSpaceId ? (
                <SendToBookModal
                    open={sendToBookOpen}
                    searchSpaceId={searchSpaceId}
                    initialSource={{
                        source_type: "local_note",
                        source_ref_id: activeNoteId
                            ? String(activeNoteId)
                            : null,
                        citation_key: null,
                        title: noteTitle.trim() || "未命名笔记",
                        excerpt: noteBody.trim(),
                        locator: null,
                        author_note: "来自阅读笔记",
                    }}
                    onClose={() => setSendToBookOpen(false)}
                />
            ) : null}
        </div>
    )
}

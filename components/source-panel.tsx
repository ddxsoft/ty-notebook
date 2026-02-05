"use client"

import * as React from "react"
import {
    Check,
    FileText,
    Loader2,
    MoreHorizontal,
    Plus,
    Search,
    Trash2,
    Eye,
    X,
} from "lucide-react"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import {
    deleteDocument,
    getDocument,
    getDocuments,
    uploadFile,
    type Document,
} from "@/lib/api"

interface SourcePanelProps {
    searchSpaceId: number | null
    selectedDocumentIds: number[]
    onSelectedDocumentIdsChange: (ids: number[]) => void
    query: string
    onQueryChange: (value: string) => void
}

const FILTERS = [
    { key: "ALL", label: "全部" },
    { key: "FILE", label: "文件" },
    { key: "NOTE", label: "笔记" },
] as const

type FilterKey = (typeof FILTERS)[number]["key"]

export function SourcePanel({
    searchSpaceId,
    selectedDocumentIds,
    onSelectedDocumentIdsChange,
    query,
    onQueryChange,
}: SourcePanelProps) {
    const [documents, setDocuments] = React.useState<Document[]>([])
    const [loading, setLoading] = React.useState(true)
    const [uploading, setUploading] = React.useState(false)
    const [filter, setFilter] = React.useState<FilterKey>("ALL")
    const [detailOpen, setDetailOpen] = React.useState(false)
    const [detailLoading, setDetailLoading] = React.useState(false)
    const [detailError, setDetailError] = React.useState<string | null>(null)
    const [detailDocument, setDetailDocument] = React.useState<Document | null>(null)
    const [deletingId, setDeletingId] = React.useState<number | null>(null)
    const [actionOpenId, setActionOpenId] = React.useState<number | null>(null)

    const fetchDocs = React.useCallback(async () => {
        if (!searchSpaceId) return
        setLoading(true)
        try {
            const docs = await getDocuments(searchSpaceId, {
                query,
                documentTypes: filter === "ALL" ? undefined : [filter],
                pageSize: 200,
            })
            setDocuments(docs)
        } catch (error) {
            console.error("Failed to fetch documents", error)
        } finally {
            setLoading(false)
        }
    }, [filter, query, searchSpaceId])

    React.useEffect(() => {
        if (!searchSpaceId) return
        const timer = window.setTimeout(() => {
            fetchDocs()
        }, 220)
        return () => window.clearTimeout(timer)
    }, [fetchDocs, searchSpaceId])

    React.useEffect(() => {
        if (actionOpenId === null) return

        const handlePointerDown = (event: MouseEvent) => {
            const target = event.target as HTMLElement | null
            if (!target) {
                setActionOpenId(null)
                return
            }
            const withinMenu = target.closest(`[data-action-menu="${actionOpenId}"]`)
            const withinTrigger = target.closest(
                `[data-action-trigger="${actionOpenId}"]`
            )
            if (!withinMenu && !withinTrigger) {
                setActionOpenId(null)
            }
        }

        document.addEventListener("pointerdown", handlePointerDown)
        return () => {
            document.removeEventListener("pointerdown", handlePointerDown)
        }
    }, [actionOpenId])

    const handleFileUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
        const file = event.target.files?.[0]
        if (!file || !searchSpaceId) return

        try {
            setUploading(true)
            await uploadFile(file, searchSpaceId)
            await fetchDocs()
        } catch (error) {
            console.error("Upload failed", error)
            alert("上传失败")
        } finally {
            setUploading(false)
        }
    }

    const toggleDocumentSelection = (docId: number) => {
        setActionOpenId(null)
        if (selectedDocumentIds.includes(docId)) {
            onSelectedDocumentIdsChange(selectedDocumentIds.filter((id) => id !== docId))
            return
        }
        onSelectedDocumentIdsChange([...selectedDocumentIds, docId])
    }

    const closeDetail = () => {
        setDetailOpen(false)
        setDetailDocument(null)
        setDetailError(null)
    }

    const openDetail = async (docId: number) => {
        setDetailOpen(true)
        setDetailLoading(true)
        setDetailError(null)
        setDetailDocument(null)
        setActionOpenId(null)
        try {
            const doc = await getDocument(docId)
            setDetailDocument(doc)
        } catch (error) {
            console.error("Failed to load document detail", error)
            setDetailError("加载失败，请稍后再试。")
        } finally {
            setDetailLoading(false)
        }
    }

    const handleDelete = async (docId: number) => {
        const target = documents.find((doc) => doc.id === docId)
        const confirmed = window.confirm(
            `确定删除“${target?.title ?? "该文档"}”吗？此操作无法撤销。`
        )
        if (!confirmed) return

        try {
            setDeletingId(docId)
            setActionOpenId(null)
            await deleteDocument(docId)
            setDocuments((prev) => prev.filter((doc) => doc.id !== docId))
            onSelectedDocumentIdsChange(
                selectedDocumentIds.filter((id) => id !== docId)
            )
            if (detailDocument?.id === docId) {
                closeDetail()
            }
        } catch (error) {
            console.error("Delete failed", error)
            alert("删除失败")
        } finally {
            setDeletingId(null)
        }
    }

    const handleDocumentKeyDown = (event: React.KeyboardEvent, docId: number) => {
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault()
            toggleDocumentSelection(docId)
        }
    }

    return (
        <div className="flex h-full w-full animate-[lift-in_0.45s_ease] flex-col rounded-3xl border border-border/70 bg-card/60 shadow-[0_16px_40px_rgba(22,20,18,0.08)]">
            <div className="flex items-start justify-between gap-3 border-b border-border/70 px-5 pb-4 pt-5">
                <div>
                    <p className="text-xs font-semibold uppercase tracking-[0.2em] text-muted-foreground">
                        Sources
                    </p>
                    <h2 className="font-display text-lg text-foreground">资料库</h2>
                </div>
                <span className="rounded-full border border-border/70 bg-background/70 px-3 py-1 text-xs text-muted-foreground">
                    {documents.length} 项
                </span>
            </div>

            <div className="px-5 pt-4">
                <div className="flex items-center gap-2 rounded-full border border-border/70 bg-background/70 px-3 py-2 text-sm text-muted-foreground shadow-inner">
                    <Search className="h-4 w-4" />
                    <input
                        className="h-6 flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground"
                        placeholder="搜索资料标题..."
                        value={query}
                        onChange={(event) => onQueryChange(event.target.value)}
                    />
                </div>
                <div className="mt-3 flex flex-wrap gap-2">
                    {FILTERS.map((item) => {
                        const active = filter === item.key
                        return (
                            <button
                                key={item.key}
                                type="button"
                                className={cn(
                                    "rounded-full border px-3 py-1 text-xs font-semibold uppercase tracking-wide transition",
                                    active
                                        ? "border-primary/40 bg-primary/15 text-primary"
                                        : "border-border/70 bg-background/60 text-muted-foreground hover:text-foreground"
                                )}
                                onClick={() => setFilter(item.key)}
                            >
                                {item.label}
                            </button>
                        )
                    })}
                </div>
            </div>

            <div className="flex-1 overflow-y-auto px-4 pb-4 pt-4">
                {!searchSpaceId ? (
                    <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
                        请选择或创建知识库
                    </div>
                ) : loading ? (
                    <div className="flex items-center justify-center py-8">
                        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
                    </div>
                ) : documents.length === 0 ? (
                    <div className="rounded-2xl border border-dashed border-border/70 bg-background/60 p-6 text-sm text-muted-foreground">
                        暂无资料。你可以上传文件或在右侧创建笔记。
                    </div>
                ) : (
                    <div className="space-y-3">
                        {documents.map((doc) => {
                            const isSelected = selectedDocumentIds.includes(doc.id)
                            const isDeleting = deletingId === doc.id
                            return (
                                <div
                                    key={doc.id}
                                    role="button"
                                    tabIndex={0}
                                    onClick={() => toggleDocumentSelection(doc.id)}
                                    onKeyDown={(event) => handleDocumentKeyDown(event, doc.id)}
                                    aria-pressed={isSelected}
                                    className={cn(
                                        "group flex w-full items-start gap-3 rounded-2xl border border-transparent bg-background/80 px-4 py-3 text-left text-card-foreground shadow-sm transition-all hover:-translate-y-0.5 hover:border-border/70 hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                                        isSelected && "border-primary/40 bg-primary/10"
                                    )}
                                >
                                    <div className={cn(
                                        "flex h-10 w-10 items-center justify-center rounded-2xl border border-border/70 bg-background/80",
                                        isSelected && "border-primary/40 bg-primary/15 text-primary"
                                    )}>
                                        <FileText className="h-4 w-4" />
                                    </div>
                                    <div className="min-w-0 flex-1">
                                        <p className="truncate text-sm font-semibold text-foreground">
                                            {doc.title}
                                        </p>
                                        <div className="mt-1 flex flex-wrap gap-2 text-xs text-muted-foreground">
                                            <span className="rounded-full bg-muted/60 px-2 py-0.5">
                                                {doc.document_type ?? "未知"}
                                            </span>
                                            <span>
                                                {new Date(doc.created_at).toLocaleDateString()}
                                            </span>
                                        </div>
                                    </div>
                                    <div className="flex items-center gap-2">
                                        {isSelected && (
                                            <span className="inline-flex h-7 w-7 items-center justify-center rounded-full bg-primary/20 text-primary">
                                                <Check className="h-4 w-4" />
                                            </span>
                                        )}
                                        <button
                                            type="button"
                                            className="relative rounded-full p-2 text-muted-foreground transition hover:bg-muted/60 hover:text-foreground"
                                            data-action-trigger={doc.id}
                                            onClick={(event) => {
                                                event.stopPropagation()
                                                setActionOpenId((prev) => (prev === doc.id ? null : doc.id))
                                            }}
                                            aria-label="文档操作"
                                        >
                                            <MoreHorizontal className="h-4 w-4" />
                                            {actionOpenId === doc.id && (
                                                <div
                                                    className="absolute right-0 top-full z-20 mt-2 w-36 rounded-2xl border border-border/70 bg-popover p-2 text-sm shadow-xl"
                                                    data-action-menu={doc.id}
                                                >
                                                    <button
                                                        type="button"
                                                        className="flex w-full items-center gap-2 rounded-xl px-2 py-1.5 text-left text-sm hover:bg-muted/60"
                                                        onClick={(event) => {
                                                            event.stopPropagation()
                                                            openDetail(doc.id)
                                                        }}
                                                    >
                                                        <Eye className="h-4 w-4" />
                                                        查看详情
                                                    </button>
                                                    <button
                                                        type="button"
                                                        className="flex w-full items-center gap-2 rounded-xl px-2 py-1.5 text-left text-sm text-destructive hover:bg-destructive/10"
                                                        onClick={(event) => {
                                                            event.stopPropagation()
                                                            handleDelete(doc.id)
                                                        }}
                                                        disabled={isDeleting}
                                                    >
                                                        {isDeleting ? (
                                                            <Loader2 className="h-4 w-4 animate-spin" />
                                                        ) : (
                                                            <Trash2 className="h-4 w-4" />
                                                        )}
                                                        删除
                                                    </button>
                                                </div>
                                            )}
                                        </button>
                                    </div>
                                </div>
                            )
                        })}
                    </div>
                )}
            </div>

            <div className="border-t border-border/70 p-4">
                <div className="relative">
                    <input
                        type="file"
                        className="absolute inset-0 cursor-pointer opacity-0"
                        onChange={handleFileUpload}
                        disabled={uploading || !searchSpaceId}
                    />
                    <Button
                        className="w-full gap-2 rounded-full"
                        disabled={uploading || !searchSpaceId}
                    >
                        {uploading ? (
                            <Loader2 className="h-4 w-4 animate-spin" />
                        ) : (
                            <Plus className="h-4 w-4" />
                        )}
                        上传资料
                    </Button>
                </div>
            </div>

            {detailOpen && (
                <div
                    className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
                    onClick={closeDetail}
                >
                    <div
                        className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-3xl border border-border/70 bg-background shadow-2xl"
                        onClick={(event) => event.stopPropagation()}
                    >
                        <div className="flex items-center justify-between border-b border-border/70 px-6 py-4">
                            <div>
                                <h3 className="font-display text-xl text-foreground">文档详情</h3>
                                <p className="text-xs text-muted-foreground">
                                    查看文档内容与元数据
                                </p>
                            </div>
                            <Button
                                type="button"
                                variant="ghost"
                                size="icon"
                                className="h-9 w-9 rounded-full"
                                onClick={closeDetail}
                            >
                                <X className="h-4 w-4" />
                                <span className="sr-only">关闭</span>
                            </Button>
                        </div>
                        <div className="flex-1 overflow-y-auto px-6 py-4">
                            {detailLoading ? (
                                <div className="flex items-center justify-center py-10">
                                    <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
                                </div>
                            ) : detailError ? (
                                <p className="text-sm text-destructive">{detailError}</p>
                            ) : detailDocument ? (
                                <div className="space-y-6 text-sm">
                                    <div className="grid gap-4 sm:grid-cols-2">
                                        <div>
                                            <p className="text-xs text-muted-foreground">标题</p>
                                            <p className="font-semibold text-foreground">{detailDocument.title}</p>
                                        </div>
                                        <div>
                                            <p className="text-xs text-muted-foreground">类型</p>
                                            <p className="font-semibold text-foreground">
                                                {detailDocument.document_type ?? "未知"}
                                            </p>
                                        </div>
                                        <div>
                                            <p className="text-xs text-muted-foreground">创建时间</p>
                                            <p className="font-semibold text-foreground">
                                                {new Date(detailDocument.created_at).toLocaleString()}
                                            </p>
                                        </div>
                                        <div>
                                            <p className="text-xs text-muted-foreground">更新时间</p>
                                            <p className="font-semibold text-foreground">
                                                {detailDocument.updated_at
                                                    ? new Date(detailDocument.updated_at).toLocaleString()
                                                    : "暂无"}
                                            </p>
                                        </div>
                                        <div>
                                            <p className="text-xs text-muted-foreground">搜索空间</p>
                                            <p className="font-semibold text-foreground">
                                                {detailDocument.search_space_id ?? "未知"}
                                            </p>
                                        </div>
                                    </div>
                                    <div>
                                        <p className="text-xs text-muted-foreground">元数据</p>
                                        <pre className="mt-2 max-h-40 overflow-auto rounded-2xl border border-border/70 bg-muted/60 p-3 text-xs text-foreground">
                                            {detailDocument.document_metadata
                                                ? JSON.stringify(detailDocument.document_metadata, null, 2)
                                                : "暂无"}
                                        </pre>
                                    </div>
                                    <div>
                                        <p className="text-xs text-muted-foreground">内容</p>
                                        {detailDocument.raw_content || detailDocument.content ? (
                                            <pre className="mt-3 max-h-[45vh] overflow-auto rounded-2xl border border-border/70 bg-card p-4 text-xs text-foreground whitespace-pre-wrap">
                                                {detailDocument.raw_content ?? detailDocument.content}
                                            </pre>
                                        ) : (
                                            <p className="mt-3 text-sm text-muted-foreground">
                                                暂无内容
                                            </p>
                                        )}
                                    </div>
                                </div>
                            ) : (
                                <p className="text-sm text-muted-foreground">
                                    暂无可展示的文档信息
                                </p>
                            )}
                        </div>
                        <div className="flex items-center justify-end gap-2 border-t border-border/70 px-6 py-3">
                            {detailDocument && (
                                <Button
                                    type="button"
                                    variant="destructive"
                                    className="h-9 rounded-full"
                                    onClick={() => handleDelete(detailDocument.id)}
                                    disabled={deletingId === detailDocument.id}
                                >
                                    {deletingId === detailDocument.id ? (
                                        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                                    ) : (
                                        <Trash2 className="mr-2 h-4 w-4" />
                                    )}
                                    删除文档
                                </Button>
                            )}
                            <Button
                                type="button"
                                variant="outline"
                                className="h-9 rounded-full"
                                onClick={closeDetail}
                            >
                                关闭
                            </Button>
                        </div>
                    </div>
                </div>
            )}
        </div>
    )
}

"use client"

import * as React from "react"
import Link from "next/link"
import {
    BookOpen,
    Check,
    Database,
    Eye,
    FileText,
    Loader2,
    MoreHorizontal,
    Plus,
    Search,
    Trash2,
    X,
} from "lucide-react"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import {
    deleteDocument,
    getDocument,
    getDocuments,
    getZenKBDocuments,
    uploadFile,
    type Document,
    type ZenKBDocumentItem,
    type ZenKBDocumentListResponse,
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
    { key: "FILE", label: "本地" },
    { key: "NOTE", label: "笔记" },
    { key: "ZENKB", label: "ZenKB" },
] as const

type FilterKey = (typeof FILTERS)[number]["key"]

const NON_RETRYABLE_ZENKB_REASONS = new Set([
    "disabled_globally",
    "disabled_for_space",
    "unsupported_contract",
])

function zenkbNoticeText(reason: string): string {
    if (reason === "disabled_globally" || reason === "disabled_for_space") {
        return "当前空间未启用 ZenKB，可在对话区上方点击「ZenKB」徽标配置绑定集合"
    }
    if (reason === "unsupported_contract") {
        return "当前 ZenKB 服务为 3.1 契约，暂不支持文档目录列表（升级至 3.2 后自动启用），对话检索不受影响"
    }
    if (reason === "client_not_ready") {
        return "ZenKB 服务尚未就绪，请稍后重试。"
    }
    if (reason === "no_authorized_collections") {
        return "当前 Token 未授权任何 ZenKB 集合，请检查 ZenKB 凭据配置。"
    }
    if (reason === "no_matching_collections") {
        return "当前空间绑定的集合不在 ZenKB 授权范围内，请调整空间集合绑定。"
    }
    return "ZenKB 资料暂不可用，请稍后重试。"
}

function formatShortDate(value?: string | null): string {
    if (!value) return ""
    const date = new Date(value)
    if (Number.isNaN(date.getTime())) return value
    return date.toLocaleDateString()
}

function ZenKBRetryCard({
    message,
    onRetry,
}: {
    message: string
    onRetry: () => void
}) {
    return (
        <div className="flex items-start gap-2 rounded-2xl border border-amber-500/30 bg-amber-50 px-3 py-2 text-xs leading-relaxed text-amber-800">
            <span className="min-w-0 flex-1 break-words">{message}</span>
            <button
                type="button"
                onClick={onRetry}
                className="shrink-0 rounded-full border border-amber-500/40 bg-background/70 px-2.5 py-1 font-semibold text-amber-900 transition hover:bg-background"
            >
                重试
            </button>
        </div>
    )
}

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

    const [zenkbResponse, setZenkbResponse] =
        React.useState<ZenKBDocumentListResponse | null>(null)
    const [zenkbItems, setZenkbItems] = React.useState<ZenKBDocumentItem[]>([])
    const [zenkbLoading, setZenkbLoading] = React.useState(true)
    const [zenkbLoadingMore, setZenkbLoadingMore] = React.useState(false)
    const [zenkbError, setZenkbError] = React.useState<string | null>(null)
    const [selectedCollectionId, setSelectedCollectionId] = React.useState<
        string | null
    >(null)
    const [zenkbDetail, setZenkbDetail] =
        React.useState<ZenKBDocumentItem | null>(null)
    const [localReloadToken, setLocalReloadToken] = React.useState(0)
    const [zenkbReloadToken, setZenkbReloadToken] = React.useState(0)
    const [pendingUploadName, setPendingUploadName] = React.useState<string | null>(null)
    const spaceRef = React.useRef(searchSpaceId)
    const selectedIdsRef = React.useRef(selectedDocumentIds)
    selectedIdsRef.current = selectedDocumentIds
    const onSelectedChangeRef = React.useRef(onSelectedDocumentIdsChange)
    onSelectedChangeRef.current = onSelectedDocumentIdsChange
    const detailDocumentRef = React.useRef(detailDocument)
    detailDocumentRef.current = detailDocument
    const uploadPollTimerRef = React.useRef<number | null>(null)
    const zenkbRequestVersionRef = React.useRef(0)

    const stopUploadPolling = React.useCallback(() => {
        if (uploadPollTimerRef.current !== null) {
            window.clearTimeout(uploadPollTimerRef.current)
            uploadPollTimerRef.current = null
        }
        setPendingUploadName(null)
    }, [])

    React.useEffect(() => {
        return () => {
            if (uploadPollTimerRef.current !== null) {
                window.clearTimeout(uploadPollTimerRef.current)
                uploadPollTimerRef.current = null
            }
        }
    }, [])

    React.useEffect(() => {
        spaceRef.current = searchSpaceId
    }, [searchSpaceId])

    React.useEffect(() => {
        stopUploadPolling()
        setDocuments([])
        setLoading(Boolean(searchSpaceId))
        setSelectedCollectionId(null)
        setZenkbDetail(null)
        setZenkbResponse(null)
        setZenkbItems([])
        setZenkbError(null)
        setZenkbLoading(Boolean(searchSpaceId))
        setZenkbLoadingMore(false)
    }, [searchSpaceId, stopUploadPolling])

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
                detail?.source === "sources"
            ) {
                return
            }
            if (typeof detail.deletedDocumentId === "number") {
                const deletedId = detail.deletedDocumentId
                setDocuments((prev) => prev.filter((doc) => doc.id !== deletedId))
                if (selectedIdsRef.current.includes(deletedId)) {
                    onSelectedChangeRef.current(
                        selectedIdsRef.current.filter((id) => id !== deletedId),
                    )
                }
                if (detailDocumentRef.current?.id === deletedId) {
                    setDetailOpen(false)
                    setDetailDocument(null)
                    setDetailError(null)
                }
            }
            setLocalReloadToken((value) => value + 1)
        }
        window.addEventListener("ty:documents-updated", handleDocumentsUpdated)
        return () => {
            window.removeEventListener(
                "ty:documents-updated",
                handleDocumentsUpdated,
            )
        }
    }, [searchSpaceId])

    React.useEffect(() => {
        const handleScopeUpdated = (event: Event) => {
            const detail = (
                event as CustomEvent<{ searchSpaceId?: number }>
            ).detail
            if (!searchSpaceId || detail?.searchSpaceId !== searchSpaceId) {
                return
            }
            setSelectedCollectionId(null)
            setZenkbDetail(null)
            setZenkbReloadToken((value) => value + 1)
        }
        window.addEventListener("ty:zenkb-scope-updated", handleScopeUpdated)
        return () => {
            window.removeEventListener(
                "ty:zenkb-scope-updated",
                handleScopeUpdated,
            )
        }
    }, [searchSpaceId])

    React.useEffect(() => {
        const version = ++zenkbRequestVersionRef.current
        if (!searchSpaceId) return
        let cancelled = false
        const isCurrent = () =>
            !cancelled && version === zenkbRequestVersionRef.current

        const timer = window.setTimeout(() => {
            if (filter !== "ZENKB") {
                setLoading(true)
                void getDocuments(searchSpaceId, {
                    query,
                    documentTypes:
                        filter === "ALL" ? undefined : [filter],
                    pageSize: 200,
                })
                    .then((docs) => {
                        if (!cancelled) {
                            setDocuments(docs)
                        }
                    })
                    .finally(() => {
                        if (!cancelled) {
                            setLoading(false)
                        }
                    })
            }

            if (filter === "ALL" || filter === "ZENKB") {
                setZenkbLoading(true)
                setZenkbError(null)
                void getZenKBDocuments(searchSpaceId, {
                    collectionId: selectedCollectionId,
                    query,
                    limit: 50,
                })
                    .then((response) => {
                        if (!isCurrent()) return
                        setZenkbResponse(response)
                        setZenkbItems(response.items ?? [])
                    })
                    .catch((error: unknown) => {
                        if (!isCurrent()) return
                        setZenkbResponse(null)
                        setZenkbItems([])
                        setZenkbError(
                            error instanceof Error
                                ? error.message
                                : "加载 ZenKB 资料失败",
                        )
                    })
                    .finally(() => {
                        if (isCurrent()) {
                            setZenkbLoading(false)
                        }
                    })
            }
        }, 220)

        return () => {
            cancelled = true
            window.clearTimeout(timer)
        }
    }, [
        filter,
        localReloadToken,
        query,
        searchSpaceId,
        selectedCollectionId,
        zenkbReloadToken,
    ])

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
        const inputEl = event.target
        const file = inputEl.files?.[0]
        if (!file || !searchSpaceId) return

        const targetSpaceId = searchSpaceId
        const previousIds = new Set(documents.map((doc) => doc.id))
        try {
            setUploading(true)
            stopUploadPolling()
            await uploadFile(file, targetSpaceId)
            setLocalReloadToken((value) => value + 1)
            setPendingUploadName(file.name)

            let attempts = 0
            const maxAttempts = 30
            const pollForUploadedDoc = async () => {
                if (spaceRef.current !== targetSpaceId) {
                    stopUploadPolling()
                    return
                }
                attempts += 1
                try {
                    const latestDocs = await getDocuments(targetSpaceId, {
                        pageSize: 200,
                    })
                    const appeared = latestDocs.some(
                        (doc) => !previousIds.has(doc.id) || doc.title === file.name,
                    )
                    if (appeared) {
                        setLocalReloadToken((value) => value + 1)
                        stopUploadPolling()
                        return
                    }
                } catch {
                    // Ignore transient polling errors and retry until timeout.
                }
                if (attempts < maxAttempts && spaceRef.current === targetSpaceId) {
                    uploadPollTimerRef.current = window.setTimeout(
                        () => void pollForUploadedDoc(),
                        2000,
                    )
                } else {
                    stopUploadPolling()
                }
            }
            uploadPollTimerRef.current = window.setTimeout(
                () => void pollForUploadedDoc(),
                1500,
            )
        } catch (error) {
            console.error("Upload failed", error)
            alert("上传失败")
        } finally {
            setUploading(false)
            inputEl.value = ""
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
            if (searchSpaceId) {
                window.dispatchEvent(
                    new CustomEvent("ty:documents-updated", {
                        detail: {
                            searchSpaceId,
                            deletedDocumentId: docId,
                            source: "sources",
                        },
                    }),
                )
            }
        } catch (error) {
            console.error("Delete failed", error)
            alert("删除失败")
        } finally {
            setDeletingId(null)
        }
    }

    const handleDocumentKeyDown = (event: React.KeyboardEvent, docId: number) => {
        if (event.target !== event.currentTarget) return
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault()
            toggleDocumentSelection(docId)
        }
    }

    const handleZenKBKeyDown = (
        event: React.KeyboardEvent,
        item: ZenKBDocumentItem,
    ) => {
        if (event.target !== event.currentTarget) return
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault()
            setActionOpenId(null)
            setZenkbDetail(item)
        }
    }

    const handleLoadMoreZenkb = async () => {
        if (
            !searchSpaceId ||
            !zenkbResponse?.next_cursor ||
            zenkbLoadingMore ||
            zenkbLoading
        ) {
            return
        }
        const version = zenkbRequestVersionRef.current
        setZenkbLoadingMore(true)
        setZenkbError(null)
        try {
            const next = await getZenKBDocuments(searchSpaceId, {
                collectionId: selectedCollectionId,
                query,
                cursor: zenkbResponse.next_cursor,
                limit: 50,
            })
            if (version !== zenkbRequestVersionRef.current) return
            setZenkbItems((previous) => {
                const seen = new Set(
                    previous.map((item) => item.document_id),
                )
                return [
                    ...previous,
                    ...(next.items ?? []).filter(
                        (item) => !seen.has(item.document_id),
                    ),
                ]
            })
            setZenkbResponse((previous) =>
                previous ? { ...next, items: previous.items } : next,
            )
        } catch (error) {
            if (version !== zenkbRequestVersionRef.current) return
            setZenkbError(
                error instanceof Error
                    ? error.message
                    : "加载更多 ZenKB 资料失败",
            )
        } finally {
            setZenkbLoadingMore(false)
        }
    }

    const showLocal = filter !== "ZENKB"
    const showZenkb = filter === "ALL" || filter === "ZENKB"
    const zenkbSupported = zenkbResponse?.supported === true
    const collections = zenkbResponse?.collections ?? []
    const normalizedCollectionId = selectedCollectionId?.toLowerCase() ?? null
    const visibleZenkbItems =
        showZenkb && zenkbSupported
            ? zenkbItems.filter(
                  (item) =>
                      !normalizedCollectionId ||
                      item.collection_id.toLowerCase() ===
                          normalizedCollectionId,
              )
            : []
    const visibleTotal =
        (showLocal ? documents.length : 0) + visibleZenkbItems.length

    return (
        <div className="flex h-full w-full animate-[lift-in_0.45s_ease] flex-col rounded-3xl border border-border/70 bg-card/60 shadow-[0_16px_40px_rgba(22,20,18,0.08)]">
            <div className="flex items-start justify-between gap-3 border-b border-border/70 px-4 py-3">
                <div>
                    <p className="text-xs font-semibold uppercase tracking-[0.2em] text-muted-foreground">
                        Sources
                    </p>
                    <h2 className="font-display text-base text-foreground">资料库</h2>
                </div>
                <div className="flex items-center gap-2">
                    <Link
                        href="/reader"
                        className="text-xs font-semibold text-primary underline-offset-2 hover:underline"
                    >
                        书库 ↗
                    </Link>
                    <span className="rounded-full border border-border/70 bg-background/70 px-3 py-1 text-xs text-muted-foreground">
                        {visibleTotal} 项
                    </span>
                </div>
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
                {filter === "ZENKB" &&
                    zenkbSupported &&
                    collections.length > 0 && (
                        <div className="mt-2 flex flex-wrap items-center gap-1.5">
                            <span className="px-0.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-muted-foreground">
                                集合
                            </span>
                            <button
                                type="button"
                                onClick={() => setSelectedCollectionId(null)}
                                aria-pressed={selectedCollectionId === null}
                                className={cn(
                                    "rounded-full border px-2.5 py-1 text-[11px] font-semibold transition",
                                    selectedCollectionId === null
                                        ? "border-primary/40 bg-primary/15 text-primary"
                                        : "border-border/70 bg-background/60 text-muted-foreground hover:text-foreground",
                                )}
                            >
                                全部集合
                            </button>
                            {collections.map((collection) => {
                                const active =
                                    selectedCollectionId === collection.id
                                return (
                                    <button
                                        key={collection.id}
                                        type="button"
                                        onClick={() =>
                                            setSelectedCollectionId(
                                                collection.id,
                                            )
                                        }
                                        aria-pressed={active}
                                        className={cn(
                                            "rounded-full border px-2.5 py-1 text-[11px] font-semibold transition",
                                            active
                                                ? "border-primary/40 bg-primary/15 text-primary"
                                                : "border-border/70 bg-background/60 text-muted-foreground hover:text-foreground",
                                        )}
                                    >
                                        {collection.title}
                                    </button>
                                )
                            })}
                        </div>
                    )}
            </div>

            <div className="flex-1 overflow-y-auto px-4 pb-4 pt-4">
                {!searchSpaceId ? (
                    <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
                        请选择或创建知识库
                    </div>
                ) : (
                    <div className="space-y-3">
                        {showLocal &&
                            (loading && documents.length === 0 ? (
                                <div className="flex items-center justify-center py-8">
                                    <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
                                </div>
                            ) : documents.length === 0 ? (
                                <div className="rounded-2xl border border-dashed border-border/70 bg-background/60 p-4 text-xs text-muted-foreground">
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
                                                    <Link
                                                        href={`/reader/open?source=local&doc_id=${doc.id}`}
                                                        onClick={(event) => {
                                                            event.stopPropagation()
                                                            setActionOpenId(null)
                                                        }}
                                                        className="inline-flex h-8 w-8 items-center justify-center rounded-full text-muted-foreground transition hover:bg-primary/15 hover:text-primary"
                                                        aria-label={`在书库中查看 ${doc.title}`}
                                                        title="在书库中查看"
                                                    >
                                                        <BookOpen className="h-4 w-4" />
                                                    </Link>
                                                    <div className="relative">
                                                        <button
                                                            type="button"
                                                            className="rounded-full p-2 text-muted-foreground transition hover:bg-muted/60 hover:text-foreground"
                                                            data-action-trigger={doc.id}
                                                            onClick={(event) => {
                                                                event.stopPropagation()
                                                                setActionOpenId((prev) => (prev === doc.id ? null : doc.id))
                                                            }}
                                                            aria-label="文档操作"
                                                        >
                                                            <MoreHorizontal className="h-4 w-4" />
                                                        </button>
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
                                                    </div>
                                                </div>
                                            </div>
                                        )
                                    })}
                                </div>
                            ))}

                        {showZenkb && (
                            <div className="space-y-3">
                                <div className="flex items-center justify-between gap-2 px-1">
                                    <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.16em] text-muted-foreground">
                                        <Database className="h-3.5 w-3.5 text-primary" />
                                        ZenKB 资料
                                        {zenkbSupported && (
                                            <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-semibold tracking-normal text-primary">
                                                {visibleZenkbItems.length}
                                            </span>
                                        )}
                                    </p>
                                    {zenkbLoading && (
                                        <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" />
                                    )}
                                </div>

                                {zenkbError && !zenkbResponse ? (
                                    <ZenKBRetryCard
                                        message={`ZenKB 资料加载失败：${zenkbError}`}
                                        onRetry={() =>
                                            setZenkbReloadToken(
                                                (value) => value + 1,
                                            )
                                        }
                                    />
                                ) : zenkbResponse &&
                                  !zenkbResponse.supported ? (
                                    NON_RETRYABLE_ZENKB_REASONS.has(
                                        zenkbResponse.reason,
                                    ) ? (
                                        filter === "ZENKB" ? (
                                            <div className="rounded-2xl border border-amber-500/30 bg-amber-50 px-3 py-2 text-xs leading-relaxed text-amber-800">
                                                {zenkbNoticeText(
                                                    zenkbResponse.reason,
                                                )}
                                            </div>
                                        ) : (
                                            <div className="rounded-2xl border border-dashed border-border/70 bg-background/60 px-3 py-2 text-[11px] text-muted-foreground">
                                                ZenKB 资料暂不可用，当前仅展示本地资料。
                                            </div>
                                        )
                                    ) : (
                                        <ZenKBRetryCard
                                            message={zenkbNoticeText(
                                                zenkbResponse.reason,
                                            )}
                                            onRetry={() =>
                                                setZenkbReloadToken(
                                                    (value) => value + 1,
                                                )
                                            }
                                        />
                                    )
                                ) : zenkbLoading &&
                                  visibleZenkbItems.length === 0 ? (
                                    <div className="flex items-center justify-center rounded-2xl border border-primary/20 bg-primary/5 py-6">
                                        <Loader2 className="h-5 w-5 animate-spin text-primary" />
                                    </div>
                                ) : zenkbResponse && zenkbResponse.supported ? (
                                    <>
                                        {zenkbError && (
                                            <ZenKBRetryCard
                                                message={`ZenKB 资料加载失败：${zenkbError}`}
                                                onRetry={() =>
                                                    setZenkbReloadToken(
                                                        (value) => value + 1,
                                                    )
                                                }
                                            />
                                        )}
                                        {zenkbLoading &&
                                            visibleZenkbItems.length > 0 && (
                                                <div className="flex items-center gap-1.5 px-1 text-[11px] text-muted-foreground">
                                                    <Loader2 className="h-3 w-3 animate-spin" />
                                                    正在更新 ZenKB 资料…
                                                </div>
                                            )}
                                        {visibleZenkbItems.length === 0 ? (
                                            <div className="rounded-2xl border border-dashed border-primary/25 bg-primary/5 p-4 text-xs text-muted-foreground">
                                                {selectedCollectionId
                                                    ? "该集合下暂无文档。"
                                                    : "当前空间暂无可用的 ZenKB 文档。"}
                                            </div>
                                        ) : (
                                            <div className="space-y-3">
                                                {visibleZenkbItems.map((item) => {
                                                    const isBook =
                                                        item.source_kind === "book"
                                                    const updatedLabel =
                                                        formatShortDate(
                                                            item.updated_at,
                                                        )
                                                    return (
                                                        <div
                                                            key={item.document_id}
                                                            role="button"
                                                            tabIndex={0}
                                                            onClick={() => {
                                                                setActionOpenId(null)
                                                                setZenkbDetail(item)
                                                            }}
                                                            onKeyDown={(event) =>
                                                                handleZenKBKeyDown(
                                                                    event,
                                                                    item,
                                                                )
                                                            }
                                                            className="group flex w-full cursor-pointer items-start gap-3 rounded-2xl border border-primary/25 bg-primary/10 px-4 py-3 text-left text-card-foreground shadow-sm transition-all hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                                                        >
                                                            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl border border-primary/30 bg-primary/15 text-primary">
                                                                {isBook ? (
                                                                    <BookOpen className="h-4 w-4" />
                                                                ) : (
                                                                    <Database className="h-4 w-4" />
                                                                )}
                                                            </div>
                                                            <div className="min-w-0 flex-1">
                                                                <p className="truncate text-sm font-semibold text-foreground">
                                                                    {item.title}
                                                                </p>
                                                                <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                                                                    <span className="rounded-full border border-primary/25 bg-background/70 px-2 py-0.5 font-semibold text-primary">
                                                                        ZenKB
                                                                    </span>
                                                                    {item.collection_title && (
                                                                        <span className="rounded-full bg-background/70 px-2 py-0.5">
                                                                            {item.collection_title}
                                                                        </span>
                                                                    )}
                                                                    {typeof item.page_count === "number" && (
                                                                        <span>
                                                                            {item.page_count} 页
                                                                        </span>
                                                                    )}
                                                                    {updatedLabel && (
                                                                        <span>{updatedLabel}</span>
                                                                    )}
                                                                </div>
                                                                {item.tags &&
                                                                    item.tags.length > 0 && (
                                                                        <div className="mt-1.5 flex flex-wrap gap-1">
                                                                            {item.tags
                                                                                .slice(0, 3)
                                                                                .map((tag) => (
                                                                                    <span
                                                                                        key={tag}
                                                                                        className="rounded-full border border-border/60 bg-background/50 px-2 py-0.5 text-[10px] text-muted-foreground"
                                                                                    >
                                                                                        #{tag}
                                                                                    </span>
                                                                                ))}
                                                                        </div>
                                                                    )}
                                                            </div>
                                                            <Link
                                                                href={`/reader/open?source=zenkb&doc_id=${encodeURIComponent(item.document_id)}${item.revision_id ? `&rev=${encodeURIComponent(item.revision_id)}` : ""}`}
                                                                onClick={(event) => {
                                                                    event.stopPropagation()
                                                                    setActionOpenId(null)
                                                                }}
                                                                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-primary transition hover:bg-primary/15"
                                                                aria-label={`在书库中查看 ${item.title}`}
                                                                title="在书库中查看"
                                                            >
                                                                <BookOpen className="h-4 w-4" />
                                                            </Link>
                                                        </div>
                                                    )
                                                })}
                                            </div>
                                        )}
                                        {zenkbResponse.next_cursor && (
                                            <button
                                                type="button"
                                                onClick={() =>
                                                    void handleLoadMoreZenkb()
                                                }
                                                disabled={
                                                    zenkbLoadingMore ||
                                                    zenkbLoading
                                                }
                                                className="flex w-full items-center justify-center gap-2 rounded-full border border-primary/30 bg-primary/10 px-3 py-2 text-xs font-semibold text-primary transition hover:bg-primary/15 disabled:cursor-not-allowed disabled:opacity-60"
                                            >
                                                {zenkbLoadingMore && (
                                                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                                )}
                                                {zenkbLoadingMore
                                                    ? "正在加载更多…"
                                                    : "加载更多 ZenKB 资料"}
                                            </button>
                                        )}
                                    </>
                                ) : (
                                    <div className="rounded-2xl border border-dashed border-border/70 bg-background/60 p-4 text-xs text-muted-foreground">
                                        当前空间暂无可用的 ZenKB 文档。
                                    </div>
                                )}
                            </div>
                        )}
                    </div>
                )}
            </div>

            <div className="border-t border-border/70 p-4">
                {pendingUploadName && (
                    <div className="mb-2 flex items-center gap-2 rounded-2xl border border-primary/25 bg-primary/5 px-3 py-1.5 text-[11px] text-primary">
                        <Loader2 className="h-3 w-3 shrink-0 animate-spin" />
                        <span className="truncate">
                            正在后台解析「{pendingUploadName}」，完成后自动刷新…
                        </span>
                    </div>
                )}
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

            {zenkbDetail && (
                <div
                    className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
                    onClick={() => setZenkbDetail(null)}
                >
                    <div
                        role="dialog"
                        aria-modal="true"
                        aria-label="ZenKB 资料元数据"
                        className="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-3xl border border-border/70 bg-background shadow-2xl"
                        onClick={(event) => event.stopPropagation()}
                    >
                        <div className="flex items-start justify-between gap-3 border-b border-border/70 px-5 py-3">
                            <div className="min-w-0">
                                <p className="text-[10px] font-semibold uppercase tracking-[0.2em] text-primary">
                                    ZenKB · 只读元数据
                                </p>
                                <h3 className="mt-0.5 break-words font-display text-lg text-foreground">
                                    {zenkbDetail.title}
                                </h3>
                                <p className="text-xs text-muted-foreground">
                                    只读预览不会影响本地资料的问答勾选
                                </p>
                            </div>
                            <Button
                                type="button"
                                variant="ghost"
                                size="icon"
                                className="h-8 w-8 shrink-0 rounded-full"
                                onClick={() => setZenkbDetail(null)}
                            >
                                <X className="h-4 w-4" />
                                <span className="sr-only">关闭</span>
                            </Button>
                        </div>
                        <div className="flex-1 overflow-y-auto px-6 py-4 text-sm">
                            <div className="grid gap-4 sm:grid-cols-2">
                                <div>
                                    <p className="text-xs text-muted-foreground">集合</p>
                                    <p className="font-semibold text-foreground">
                                        {zenkbDetail.collection_title ?? "未知集合"}
                                    </p>
                                </div>
                                <div>
                                    <p className="text-xs text-muted-foreground">类型</p>
                                    <p className="font-semibold text-foreground">
                                        {zenkbDetail.source_kind === "book"
                                            ? "书籍"
                                            : "文章"}
                                        {zenkbDetail.media_type
                                            ? ` · ${zenkbDetail.media_type}`
                                            : ""}
                                    </p>
                                </div>
                                <div>
                                    <p className="text-xs text-muted-foreground">页数 / 字数</p>
                                    <p className="font-semibold text-foreground">
                                        {typeof zenkbDetail.page_count === "number"
                                            ? `${zenkbDetail.page_count} 页`
                                            : "页数未知"}
                                        {" · "}
                                        {typeof zenkbDetail.char_count === "number"
                                            ? `${zenkbDetail.char_count} 字`
                                            : "字数未知"}
                                    </p>
                                </div>
                                <div>
                                    <p className="text-xs text-muted-foreground">更新日期</p>
                                    <p className="font-semibold text-foreground">
                                        {zenkbDetail.updated_at
                                            ? new Date(
                                                  zenkbDetail.updated_at,
                                              ).toLocaleString()
                                            : "暂无"}
                                    </p>
                                </div>
                            </div>
                            {zenkbDetail.tags &&
                                zenkbDetail.tags.length > 0 && (
                                    <div className="mt-4 flex flex-wrap gap-1.5">
                                        {zenkbDetail.tags.map((tag) => (
                                            <span
                                                key={tag}
                                                className="rounded-full bg-muted/60 px-2 py-0.5 text-[11px] text-muted-foreground"
                                            >
                                                #{tag}
                                            </span>
                                        ))}
                                    </div>
                                )}
                            <div className="mt-4 grid gap-2 rounded-2xl border border-border/70 bg-muted/30 p-3 text-xs text-muted-foreground">
                                <p className="break-all">
                                    document_id：
                                    <span className="text-foreground">
                                        {zenkbDetail.document_id}
                                    </span>
                                </p>
                                <p className="break-all">
                                    revision_id：
                                    <span className="text-foreground">
                                        {zenkbDetail.revision_id ?? "暂无"}
                                    </span>
                                </p>
                            </div>
                            <p className="mt-4 rounded-2xl border border-dashed border-primary/25 bg-primary/5 px-3 py-2 text-xs text-muted-foreground">
                                点击下方按钮进入沉浸式章节阅读器；首次打开会按需拆章并保存阅读进度，原 ZenKB 文档保持只读。
                            </p>
                        </div>
                        <div className="flex items-center justify-end gap-2 border-t border-border/70 px-6 py-3">
                            <Link
                                href={`/reader/open?source=zenkb&doc_id=${encodeURIComponent(zenkbDetail.document_id)}${zenkbDetail.revision_id ? `&rev=${encodeURIComponent(zenkbDetail.revision_id)}` : ""}`}
                                className="inline-flex h-9 items-center gap-2 rounded-full border border-border/70 bg-background px-4 text-sm font-medium text-foreground transition hover:bg-muted/60"
                                onClick={() => setZenkbDetail(null)}
                            >
                                <BookOpen className="h-4 w-4" />
                                在阅读器中打开
                            </Link>
                            <Button
                                type="button"
                                variant="outline"
                                className="h-9 rounded-full"
                                onClick={() => setZenkbDetail(null)}
                            >
                                关闭
                            </Button>
                        </div>
                    </div>
                </div>
            )}

            {detailOpen && (
                <div
                    className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
                    onClick={closeDetail}
                >
                    <div
                        className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-3xl border border-border/70 bg-background shadow-2xl"
                        onClick={(event) => event.stopPropagation()}
                    >
                        <div className="flex items-center justify-between border-b border-border/70 px-5 py-3">
                            <div>
                                <h3 className="font-display text-lg text-foreground">文档详情</h3>
                                <p className="text-xs text-muted-foreground">
                                    查看文档内容与元数据
                                </p>
                            </div>
                            <Button
                                type="button"
                                variant="ghost"
                                size="icon"
                                className="h-8 w-8 rounded-full"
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
                                <p className="text-xs text-muted-foreground">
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

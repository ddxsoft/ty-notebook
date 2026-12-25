"use client"

import * as React from "react"
import { useRouter } from "next/navigation"
import {
    AlertTriangle,
    ArrowRight,
    BookOpen,
    Clock,
    Database,
    FileText,
    Globe,
    Highlighter,
    Link2,
    Loader2,
    Plus,
    RefreshCw,
    Search,
    Trash2,
    Upload,
    X,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import {
    deleteReaderItem,
    getReaderItems,
    getZenKBDocuments,
    importReaderFile,
    importReaderUrl,
    type ReaderItem,
    type ReaderOpenResponse,
    type ZenKBDocumentItem,
    type ZenKBDocumentListResponse,
} from "@/lib/api"
import { cn } from "@/lib/utils"
import { SpaceAnnotationsPanel } from "./space-annotations-panel"

type SourceFilter = "all" | "local" | "zenkb"
type KindFilter = "all" | "book" | "article"

interface ReaderLibraryProps {
    searchSpaceId: number | null
}

interface ShelfEntry {
    key: string
    title: string
    author?: string | null
    kind: string
    format: string
    source: "local" | "zenkb"
    readerItemId?: number
    readerItem?: ReaderItem
    zenkb?: ZenKBDocumentItem
    progress: number | null
    chapterCount: number | null
    collectionId?: string | null
    collectionTitle?: string | null
    lastChapterTitle?: string | null
    lastReadAt?: string | null
    updatedAt?: string | null
}

const SOURCE_FILTERS: Array<{ key: SourceFilter; label: string }> = [
    { key: "all", label: "全部" },
    { key: "local", label: "本地书籍与文章" },
    { key: "zenkb", label: "ZenKB" },
]

const KIND_FILTERS: Array<{ key: KindFilter; label: string }> = [
    { key: "all", label: "全部" },
    { key: "book", label: "书籍" },
    { key: "article", label: "文章" },
]

const BOOK_EXTENSIONS = [".epub", ".pdf", ".md", ".markdown", ".txt"]
const COVER_STYLES = [
    "from-[#0e6b65] via-[#2a8d84] to-[#b6d9c8]",
    "from-[#8b5e3c] via-[#b9855e] to-[#efd6b5]",
    "from-[#3f5068] via-[#58708a] to-[#c7d3df]",
    "from-[#7b4f5b] via-[#a46f78] to-[#ecd0c9]",
    "from-[#425c44] via-[#6d8a62] to-[#d8dfbd]",
]

const NON_RETRYABLE_ZENKB_REASONS = new Set([
    "disabled_globally",
    "disabled_for_space",
    "unsupported_contract",
])

function clampPercent(value: number | null | undefined): number | null {
    if (typeof value !== "number" || Number.isNaN(value)) return null
    return Math.max(0, Math.min(100, value))
}

function formatTypeLabel(item: ReaderItem): string {
    if (item.source_type === "zenkb") return "ZenKB"
    if (item.source_type === "local_document") return "本地文档"
    if (item.source_type === "web_url" || item.format === "html") return "网页文章"
    switch (item.format.toLowerCase()) {
        case "epub":
            return "EPUB"
        case "pdf":
            return "PDF"
        case "markdown":
            return "Markdown"
        default:
            return item.format.toUpperCase()
    }
}

function zenkbReasonText(reason?: string | null): string {
    if (reason === "disabled_globally" || reason === "disabled_for_space") {
        return "当前空间未启用 ZenKB，可在对话区上方点击「ZenKB」徽标配置绑定集合。"
    }
    if (reason === "unsupported_contract") {
        return "当前 ZenKB 服务为旧版契约，暂不支持文档目录列表；升级至 3.2 后自动启用，本地阅读不受影响。"
    }
    if (reason === "client_not_ready") {
        return "ZenKB 服务尚未就绪，请稍后重试。本地书籍与文章不受影响。"
    }
    if (reason === "no_authorized_collections") {
        return "当前 Token 未授权任何 ZenKB 集合，请检查 ZenKB 凭据配置。"
    }
    if (reason === "no_matching_collections") {
        return "当前空间绑定的集合不在 ZenKB 授权范围内，请调整空间集合绑定。"
    }
    return "ZenKB 文档目录暂不可用，请稍后重试。本地阅读不受影响。"
}

function formatDate(value?: string | null): string {
    if (!value) return ""
    const date = new Date(value)
    if (Number.isNaN(date.getTime())) return ""
    return date.toLocaleDateString()
}

function stringMetadata(
    metadata: Record<string, unknown> | null | undefined,
    key: string,
): string | null {
    const value = metadata?.[key]
    return typeof value === "string" && value.trim() ? value : null
}

function entryFromReader(item: ReaderItem, zenkb?: ZenKBDocumentItem): ShelfEntry {
    const progress =
        clampPercent(item.reading_progress_percent) ??
        clampPercent(item.progress_percent) ??
        clampPercent(zenkb?.reading_progress_percent)
    return {
        key: `reader-${item.id}`,
        title: item.title,
        author: item.author,
        kind: item.kind,
        format: item.format,
        source: item.source_type === "zenkb" ? "zenkb" : "local",
        readerItemId: item.id,
        readerItem: item,
        zenkb,
        progress,
        chapterCount: item.total_chapters,
        collectionId:
            item.source_collection_id ??
            zenkb?.collection_id ??
            stringMetadata(item.item_metadata, "collection_id"),
        collectionTitle:
            zenkb?.collection_title ??
            stringMetadata(item.item_metadata, "collection_title"),
        lastChapterTitle: item.last_chapter_title,
        lastReadAt: item.last_read_at,
        updatedAt: item.updated_at ?? item.created_at,
    }
}

function buildShelfEntries(
    readerItems: ReaderItem[],
    zenkbItems: ZenKBDocumentItem[],
): ShelfEntry[] {
    const entries: ShelfEntry[] = []
    const materializedByDocId = new Map<string, ReaderItem>()
    const materializedById = new Map<number, ReaderItem>()
    for (const item of readerItems) {
        materializedById.set(item.id, item)
        if (item.source_type === "zenkb") {
            materializedByDocId.set(item.source_id, item)
        }
    }

    const coveredZenkbDocs = new Set<string>()
    for (const doc of zenkbItems) {
        const materialized =
            (doc.reader_item_id
                ? materializedById.get(doc.reader_item_id)
                : undefined) ?? materializedByDocId.get(doc.document_id)
        coveredZenkbDocs.add(doc.document_id)
        if (materialized) {
            entries.push(entryFromReader(materialized, doc))
            continue
        }
        entries.push({
            key: `zenkb-${doc.document_id}`,
            title: doc.title,
            kind: doc.source_kind === "book" ? "book" : "article",
            format: "zenkb_text",
            source: "zenkb",
            readerItemId: doc.reader_item_id ?? undefined,
            zenkb: doc,
            progress: clampPercent(doc.reading_progress_percent),
            chapterCount: null,
            collectionId: doc.collection_id,
            collectionTitle: doc.collection_title,
            updatedAt: doc.updated_at,
        })
    }

    for (const item of readerItems) {
        if (item.source_type === "zenkb") {
            if (coveredZenkbDocs.has(item.source_id)) continue
            entries.push(entryFromReader(item))
        } else {
            entries.push(entryFromReader(item))
        }
    }
    return entries
}

function ShelfCover({
    title,
    compact = false,
}: {
    title: string
    compact?: boolean
}) {
    let hash = 0
    for (let index = 0; index < title.length; index += 1) {
        hash = (hash * 31 + title.charCodeAt(index)) % 9973
    }
    const coverStyle = COVER_STYLES[hash % COVER_STYLES.length]
    return (
        <div
            aria-hidden="true"
            className={cn(
                "relative flex shrink-0 flex-col justify-between overflow-hidden rounded-2xl bg-gradient-to-br p-2.5 text-white shadow-[0_10px_24px_rgba(24,33,30,0.18)] ring-1 ring-black/5",
                coverStyle,
                compact ? "h-16 w-12" : "h-28 w-20",
            )}
        >
            <span className="absolute -right-4 -top-4 h-14 w-14 rounded-full bg-white/15" />
            <span className="absolute -bottom-5 -left-3 h-16 w-16 rounded-full bg-black/10" />
            <BookOpen className={cn("relative", compact ? "h-4 w-4" : "h-5 w-5")} />
            <span
                className={cn(
                    "relative line-clamp-3 font-display leading-tight text-white/95",
                    compact ? "text-[10px]" : "text-xs",
                )}
            >
                {title || "未命名"}
            </span>
        </div>
    )
}

export function LibraryPanel({ searchSpaceId }: ReaderLibraryProps) {
    const router = useRouter()
    const [activeSection, setActiveSection] = React.useState<
        "library" | "annotations"
    >("library")
    const [sourceFilter, setSourceFilter] = React.useState<SourceFilter>("all")
    const [kindFilter, setKindFilter] = React.useState<KindFilter>("all")
    const [selectedCollectionId, setSelectedCollectionId] = React.useState<
        string | null
    >(null)
    const [search, setSearch] = React.useState("")
    const [readerItems, setReaderItems] = React.useState<ReaderItem[]>([])
    const [readerLoading, setReaderLoading] = React.useState(true)
    const [readerError, setReaderError] = React.useState<string | null>(null)
    const [zenkbResponse, setZenkbResponse] =
        React.useState<ZenKBDocumentListResponse | null>(null)
    const [zenkbLoading, setZenkbLoading] = React.useState(true)
    const [zenkbError, setZenkbError] = React.useState<string | null>(null)
    const [reloadToken, setReloadToken] = React.useState(0)
    const [bookModalOpen, setBookModalOpen] = React.useState(false)
    const [urlModalOpen, setUrlModalOpen] = React.useState(false)
    const [deletingId, setDeletingId] = React.useState<number | null>(null)

    React.useEffect(() => {
        setSelectedCollectionId(null)
        setSearch("")
        setSourceFilter("all")
        setKindFilter("all")
        setReaderItems([])
        setZenkbResponse(null)
        setReaderError(null)
        setZenkbError(null)
    }, [searchSpaceId])

    React.useEffect(() => {
        if (!searchSpaceId) {
            setReaderItems([])
            setReaderLoading(false)
            return
        }
        let cancelled = false
        setReaderLoading(true)
        setReaderError(null)
        void getReaderItems(searchSpaceId, { limit: 500 })
            .then((response) => {
                if (!cancelled) setReaderItems(response.items ?? [])
            })
            .catch((error: unknown) => {
                if (!cancelled) {
                    setReaderItems([])
                    setReaderError(
                        error instanceof Error
                            ? error.message
                            : "加载书库失败",
                    )
                }
            })
            .finally(() => {
                if (!cancelled) setReaderLoading(false)
            })
        return () => {
            cancelled = true
        }
    }, [reloadToken, searchSpaceId])

    const trimmedSearch = search.trim()
    React.useEffect(() => {
        if (!searchSpaceId) {
            setZenkbResponse(null)
            setZenkbLoading(false)
            return
        }
        let cancelled = false
        setZenkbLoading(true)
        setZenkbError(null)
        const timer = window.setTimeout(() => {
            void getZenKBDocuments(searchSpaceId, {
                collectionId: selectedCollectionId,
                query: trimmedSearch || undefined,
                limit: 100,
            })
                .then((response) => {
                    if (!cancelled) {
                        setZenkbResponse(response)
                        setZenkbError(null)
                    }
                })
                .catch((error: unknown) => {
                    if (!cancelled) {
                        setZenkbError(
                            error instanceof Error
                                ? error.message
                                : "加载 ZenKB 文档失败",
                        )
                    }
                })
                .finally(() => {
                    if (!cancelled) setZenkbLoading(false)
                })
        }, 220)
        return () => {
            cancelled = true
            window.clearTimeout(timer)
        }
    }, [reloadToken, searchSpaceId, selectedCollectionId, trimmedSearch])

    const allEntries = React.useMemo(
        () =>
            buildShelfEntries(
                readerItems,
                zenkbResponse?.supported ? zenkbResponse.items ?? [] : [],
            ),
        [readerItems, zenkbResponse],
    )

    const continueEntries = React.useMemo(() => {
        return allEntries
            .filter(
                (entry) =>
                    Boolean(entry.readerItemId) &&
                    ((entry.progress ?? 0) > 0 || Boolean(entry.lastReadAt)),
            )
            .sort((left, right) => {
                const leftTime = left.lastReadAt
                    ? new Date(left.lastReadAt).getTime()
                    : 0
                const rightTime = right.lastReadAt
                    ? new Date(right.lastReadAt).getTime()
                    : 0
                return rightTime - leftTime
            })
            .slice(0, 4)
    }, [allEntries])

    const filteredEntries = React.useMemo(() => {
        const normalizedQuery = trimmedSearch.toLowerCase()
        const normalizedCollection = selectedCollectionId?.toLowerCase() ?? null
        return allEntries
            .filter((entry) => {
                if (sourceFilter !== "all" && entry.source !== sourceFilter) {
                    return false
                }
                if (kindFilter !== "all" && entry.kind !== kindFilter) {
                    return false
                }
                if (normalizedCollection) {
                    if (
                        entry.source !== "zenkb" ||
                        entry.collectionId?.toLowerCase() !==
                            normalizedCollection
                    ) {
                        return false
                    }
                }
                if (!normalizedQuery) return true
                return [entry.title, entry.author, entry.collectionTitle]
                    .filter(Boolean)
                    .some((value) =>
                        String(value).toLowerCase().includes(normalizedQuery),
                    )
            })
            .sort((left, right) => {
                const leftTime = left.updatedAt
                    ? new Date(left.updatedAt).getTime()
                    : 0
                const rightTime = right.updatedAt
                    ? new Date(right.updatedAt).getTime()
                    : 0
                return rightTime - leftTime
            })
    }, [allEntries, kindFilter, selectedCollectionId, sourceFilter, trimmedSearch])

    const books = filteredEntries.filter((entry) => entry.kind === "book")
    const articles = filteredEntries.filter((entry) => entry.kind !== "book")
    const collections = zenkbResponse?.collections ?? []
    const zenkbSupported = zenkbResponse?.supported === true
    const showZenkbNotice =
        sourceFilter !== "local" &&
        Boolean(zenkbResponse) &&
        !zenkbSupported
    const zenkbRetryable = Boolean(
        zenkbError ||
            (zenkbResponse &&
                !zenkbResponse.supported &&
                !NON_RETRYABLE_ZENKB_REASONS.has(zenkbResponse.reason)),
    )
    const busy = readerLoading || zenkbLoading
    const noVisibleEntries =
        !busy && !readerError && !zenkbError && filteredEntries.length === 0

    const openEntry = (entry: ShelfEntry) => {
        if (entry.readerItemId) {
            router.push(`/reader/${entry.readerItemId}`)
            return
        }
        if (entry.zenkb) {
            const params = new URLSearchParams({
                source: "zenkb",
                doc_id: entry.zenkb.document_id,
            })
            if (entry.zenkb.revision_id) {
                params.set("rev", entry.zenkb.revision_id)
            }
            router.push(`/reader/open?${params.toString()}`)
        }
    }

    const handleDelete = async (entry: ShelfEntry) => {
        if (!entry.readerItemId) return
        const confirmed = window.confirm(
            entry.source === "zenkb"
                ? `确定从书库移除《${entry.title}》吗？此操作不会删除原始 ZenKB 文档。`
                : `确定从书库移除《${entry.title}》吗？此操作不会删除资料库中的原始文档。`,
        )
        if (!confirmed) return
        setDeletingId(entry.readerItemId)
        try {
            await deleteReaderItem(entry.readerItemId)
            setReaderItems((previous) =>
                previous.filter((item) => item.id !== entry.readerItemId),
            )
            setReloadToken((value) => value + 1)
        } catch (error) {
            window.alert(
                error instanceof Error ? error.message : "移除书库项失败",
            )
        } finally {
            setDeletingId(null)
        }
    }

    const handleImported = (response: ReaderOpenResponse) => {
        setBookModalOpen(false)
        setUrlModalOpen(false)
        router.push(`/reader/${response.item_id}`)
    }

    return (
        <section className="flex h-full min-h-0 w-full flex-col gap-5 overflow-y-auto pb-8 pr-1">
            <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                    <p className="text-xs font-semibold uppercase tracking-[0.22em] text-primary/80">
                        Reader · Library
                    </p>
                    <h2 className="mt-1 font-display text-3xl tracking-tight text-foreground">
                        阅读书库
                    </h2>
                    <p className="mt-1 max-w-2xl text-sm leading-6 text-muted-foreground">
                        把 EPUB、学术 PDF、Markdown 与 ZenKB
                        资料收进同一张书桌。选一本，继续上次翻到的位置。
                    </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                    <div className="flex rounded-full border border-border/70 bg-card/70 p-0.5 text-xs">
                        <button
                            type="button"
                            onClick={() => setActiveSection("library")}
                            className={cn(
                                "inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 font-medium transition",
                                activeSection === "library"
                                    ? "bg-primary text-primary-foreground shadow-sm"
                                    : "text-muted-foreground hover:text-foreground",
                            )}
                        >
                            <BookOpen className="h-3.5 w-3.5" />
                            书库
                        </button>
                        <button
                            type="button"
                            onClick={() => setActiveSection("annotations")}
                            className={cn(
                                "inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 font-medium transition",
                                activeSection === "annotations"
                                    ? "bg-primary text-primary-foreground shadow-sm"
                                    : "text-muted-foreground hover:text-foreground",
                            )}
                        >
                            <Highlighter className="h-3.5 w-3.5" />
                            批注卡片
                        </button>
                    </div>
                    <Button
                        type="button"
                        className="gap-2 rounded-full shadow-sm"
                        onClick={() => setBookModalOpen(true)}
                        disabled={!searchSpaceId}
                    >
                        <Upload className="h-4 w-4" />
                        导入书籍
                    </Button>
                    <Button
                        type="button"
                        variant="outline"
                        className="gap-2 rounded-full bg-card/70"
                        onClick={() => setUrlModalOpen(true)}
                        disabled={!searchSpaceId}
                    >
                        <Link2 className="h-4 w-4" />
                        导入网页
                    </Button>
                    <Button
                        type="button"
                        variant="outline"
                        size="icon"
                        className="h-10 w-10 rounded-full bg-card/70"
                        onClick={() => setReloadToken((value) => value + 1)}
                        disabled={!searchSpaceId || busy}
                        aria-label="刷新书库"
                        title="刷新书库"
                    >
                        {busy ? (
                            <Loader2 className="h-4 w-4 animate-spin" />
                        ) : (
                            <RefreshCw className="h-4 w-4" />
                        )}
                    </Button>
                </div>
            </div>

            {!searchSpaceId ? (
                <div className="flex min-h-52 flex-1 items-center justify-center rounded-[2rem] border border-dashed border-border/70 bg-card/50 text-sm text-muted-foreground">
                    正在准备当前空间的书架，请稍候…
                </div>
            ) : activeSection === "annotations" ? (
                <SpaceAnnotationsPanel searchSpaceId={searchSpaceId} />
            ) : (
                <>
                    {continueEntries.length > 0 && (
                        <section className="space-y-3">
                            <div className="flex items-center gap-2">
                                <Clock className="h-4 w-4 text-primary" />
                                <h3 className="text-sm font-semibold tracking-wide text-foreground">
                                    继续阅读
                                </h3>
                                <span className="text-xs text-muted-foreground">
                                    从上次停留的段落接上
                                </span>
                            </div>
                            <div className="flex gap-3 overflow-x-auto pb-1">
                                {continueEntries.map((entry) => {
                                    const progress = entry.progress ?? 0
                                    return (
                                        <button
                                            key={`continue-${entry.key}`}
                                            type="button"
                                            onClick={() => openEntry(entry)}
                                            className="group flex min-w-[260px] flex-1 items-center gap-3 rounded-2xl border border-primary/20 bg-gradient-to-br from-card via-card/90 to-primary/[0.07] p-3.5 text-left shadow-sm transition-all hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                                        >
                                            <ShelfCover title={entry.title} compact />
                                            <div className="min-w-0 flex-1">
                                                <p className="truncate text-sm font-semibold text-foreground">
                                                    {entry.title}
                                                </p>
                                                <p className="mt-0.5 truncate text-xs text-muted-foreground">
                                                    {entry.lastChapterTitle
                                                        ? `上次读到 · ${entry.lastChapterTitle}`
                                                        : "继续上次的阅读进度"}
                                                </p>
                                                <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-primary/10">
                                                    <div
                                                        className="h-full rounded-full bg-primary transition-all"
                                                        style={{
                                                            width: `${Math.max(4, progress)}%`,
                                                        }}
                                                    />
                                                </div>
                                                <div className="mt-1.5 flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
                                                    <span>
                                                        {Math.round(progress)}%
                                                    </span>
                                                    <span className="inline-flex items-center gap-1 font-semibold text-primary">
                                                        继续阅读
                                                        <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
                                                    </span>
                                                </div>
                                            </div>
                                        </button>
                                    )
                                })}
                            </div>
                        </section>
                    )}

                    <div className="rounded-[1.75rem] border border-border/70 bg-card/65 p-4 shadow-[0_12px_32px_rgba(44,35,26,0.06)] backdrop-blur">
                        <div className="flex flex-wrap items-center justify-between gap-3">
                            <div className="flex flex-wrap items-center gap-2">
                                <div className="flex flex-wrap items-center gap-1.5 rounded-full border border-border/70 bg-background/60 p-1">
                                    {SOURCE_FILTERS.map((filter) => {
                                        const active = sourceFilter === filter.key
                                        return (
                                            <button
                                                key={filter.key}
                                                type="button"
                                                aria-pressed={active}
                                                onClick={() =>
                                                    setSourceFilter(filter.key)
                                                }
                                                className={cn(
                                                    "rounded-full px-3 py-1.5 text-xs font-semibold transition",
                                                    active
                                                        ? "bg-primary text-primary-foreground shadow-sm"
                                                        : "text-muted-foreground hover:text-foreground",
                                                )}
                                            >
                                                {filter.label}
                                            </button>
                                        )
                                    })}
                                </div>
                                <div className="flex flex-wrap items-center gap-1.5 rounded-full border border-border/70 bg-background/60 p-1">
                                    {KIND_FILTERS.map((filter) => {
                                        const active = kindFilter === filter.key
                                        return (
                                            <button
                                                key={filter.key}
                                                type="button"
                                                aria-pressed={active}
                                                onClick={() =>
                                                    setKindFilter(filter.key)
                                                }
                                                className={cn(
                                                    "rounded-full px-3 py-1.5 text-xs font-semibold transition",
                                                    active
                                                        ? "bg-accent text-accent-foreground shadow-sm"
                                                        : "text-muted-foreground hover:text-foreground",
                                                )}
                                            >
                                                {filter.label}
                                            </button>
                                        )
                                    })}
                                </div>
                                <span className="rounded-full border border-border/60 bg-background/50 px-3 py-1.5 text-[11px] font-medium text-muted-foreground">
                                    {filteredEntries.length} 项可见
                                </span>
                            </div>
                            <div className="flex items-center gap-2 rounded-full border border-border/70 bg-background/75 px-3.5 py-2 text-sm text-muted-foreground shadow-inner sm:min-w-[240px]">
                                <Search className="h-4 w-4 shrink-0" />
                                <input
                                    value={search}
                                    onChange={(event) =>
                                        setSearch(event.target.value)
                                    }
                                    placeholder="搜索书名、作者、集合…"
                                    aria-label="搜索书库"
                                    className="h-6 min-w-0 flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground"
                                />
                                {search && (
                                    <button
                                        type="button"
                                        onClick={() => setSearch("")}
                                        aria-label="清空搜索"
                                        className="rounded-full p-0.5 text-muted-foreground transition hover:bg-muted hover:text-foreground"
                                    >
                                        <X className="h-3.5 w-3.5" />
                                    </button>
                                )}
                            </div>
                        </div>

                        {sourceFilter !== "local" &&
                            zenkbSupported &&
                            collections.length > 0 && (
                                <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-border/50 pt-3">
                                    <span className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                                        <Database className="h-3.5 w-3.5 text-primary" />
                                        ZenKB 集合
                                    </span>
                                    <button
                                        type="button"
                                        onClick={() =>
                                            setSelectedCollectionId(null)
                                        }
                                        aria-pressed={
                                            selectedCollectionId === null
                                        }
                                        className={cn(
                                            "rounded-full border px-3 py-1 text-[11px] font-semibold transition",
                                            selectedCollectionId === null
                                                ? "border-primary/40 bg-primary/15 text-primary"
                                                : "border-border/70 bg-background/60 text-muted-foreground hover:text-foreground",
                                        )}
                                    >
                                        全部集合
                                    </button>
                                    {collections.map((collection) => {
                                        const active =
                                            selectedCollectionId?.toLowerCase() ===
                                            collection.id.toLowerCase()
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
                                                    "rounded-full border px-3 py-1 text-[11px] font-semibold transition",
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

                    {readerError && (
                        <div className="flex items-start gap-3 rounded-2xl border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">
                            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                            <span className="min-w-0 flex-1">
                                本地书库加载失败：{readerError}
                            </span>
                            <button
                                type="button"
                                className="shrink-0 rounded-full border border-destructive/30 px-3 py-1 text-xs font-semibold"
                                onClick={() =>
                                    setReloadToken((value) => value + 1)
                                }
                            >
                                重试
                            </button>
                        </div>
                    )}

                    {zenkbError && (
                        <div className="flex items-start gap-3 rounded-2xl border border-amber-500/30 bg-amber-50/80 px-4 py-3 text-sm text-amber-900">
                            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                            <span className="min-w-0 flex-1">
                                ZenKB 文档加载失败：{zenkbError}
                            </span>
                            <button
                                type="button"
                                className="shrink-0 rounded-full border border-amber-500/40 px-3 py-1 text-xs font-semibold"
                                onClick={() =>
                                    setReloadToken((value) => value + 1)
                                }
                            >
                                重试
                            </button>
                        </div>
                    )}

                    {showZenkbNotice && zenkbResponse && (
                        <div className="flex flex-wrap items-start gap-3 rounded-2xl border border-amber-500/30 bg-amber-50/80 px-4 py-3 text-sm text-amber-900">
                            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                            <span className="min-w-0 flex-1">
                                {zenkbReasonText(zenkbResponse.reason)}
                            </span>
                            {zenkbRetryable && (
                                <button
                                    type="button"
                                    className="rounded-full border border-amber-500/40 px-3 py-1 text-xs font-semibold"
                                    onClick={() =>
                                        setReloadToken((value) => value + 1)
                                    }
                                >
                                    重试
                                </button>
                            )}
                        </div>
                    )}

                    {busy && allEntries.length === 0 && (
                        <div className="flex items-center justify-center gap-2 rounded-[2rem] border border-dashed border-border/70 bg-card/50 py-14 text-sm text-muted-foreground">
                            <Loader2 className="h-5 w-5 animate-spin text-primary" />
                            正在整理书架…
                        </div>
                    )}

                    {noVisibleEntries && (
                        <div className="flex flex-col items-center justify-center rounded-[2rem] border border-dashed border-border/70 bg-card/55 px-6 py-14 text-center">
                            <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-primary/10 text-primary">
                                <BookOpen className="h-7 w-7" />
                            </div>
                            <h3 className="mt-4 font-display text-xl text-foreground">
                                {allEntries.length === 0
                                    ? "书架还是空的"
                                    : "没有符合当前筛选的书"}
                            </h3>
                            <p className="mt-1 max-w-md text-sm leading-6 text-muted-foreground">
                                导入一本 EPUB、学术 PDF、Markdown，或粘贴一篇公开网页文章，也可以从首页资料库点开 ZenKB 文档。
                            </p>
                            <div className="mt-4 flex flex-wrap justify-center gap-2">
                                <Button
                                    type="button"
                                    className="gap-2 rounded-full"
                                    onClick={() => setBookModalOpen(true)}
                                >
                                    <Plus className="h-4 w-4" />
                                    导入第一本
                                </Button>
                                {allEntries.length > 0 && (
                                    <Button
                                        type="button"
                                        variant="outline"
                                        className="rounded-full"
                                        onClick={() => {
                                            setSourceFilter("all")
                                            setKindFilter("all")
                                            setSelectedCollectionId(null)
                                            setSearch("")
                                        }}
                                    >
                                        清除筛选
                                    </Button>
                                )}
                            </div>
                        </div>
                    )}

                    {books.length > 0 && (
                        <section className="space-y-3">
                            <div className="flex items-center gap-2">
                                <BookOpen className="h-4 w-4 text-primary" />
                                <h3 className="text-sm font-semibold text-foreground">
                                    书籍
                                </h3>
                                <span className="rounded-full bg-muted/70 px-2 py-0.5 text-[11px] text-muted-foreground">
                                    {books.length}
                                </span>
                            </div>
                            <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">
                                {books.map((entry) => (
                                    <BookCard
                                        key={entry.key}
                                        entry={entry}
                                        deleting={deletingId === entry.readerItemId}
                                        onOpen={() => openEntry(entry)}
                                        onDelete={() => void handleDelete(entry)}
                                    />
                                ))}
                            </div>
                        </section>
                    )}

                    {articles.length > 0 && (
                        <section className="space-y-3">
                            <div className="flex items-center gap-2">
                                <FileText className="h-4 w-4 text-primary" />
                                <h3 className="text-sm font-semibold text-foreground">
                                    文章与长文
                                </h3>
                                <span className="rounded-full bg-muted/70 px-2 py-0.5 text-[11px] text-muted-foreground">
                                    {articles.length}
                                </span>
                            </div>
                            <div className="overflow-hidden rounded-[1.75rem] border border-border/70 bg-card/65 shadow-sm">
                                {articles.map((entry, index) => (
                                    <ArticleRow
                                        key={entry.key}
                                        entry={entry}
                                        first={index === 0}
                                        deleting={deletingId === entry.readerItemId}
                                        onOpen={() => openEntry(entry)}
                                        onDelete={() => void handleDelete(entry)}
                                    />
                                ))}
                            </div>
                        </section>
                    )}
                </>
            )}

            {bookModalOpen && searchSpaceId && (
                <BookImportModal
                    searchSpaceId={searchSpaceId}
                    onClose={() => setBookModalOpen(false)}
                    onImported={handleImported}
                />
            )}
            {urlModalOpen && searchSpaceId && (
                <UrlImportModal
                    searchSpaceId={searchSpaceId}
                    onClose={() => setUrlModalOpen(false)}
                    onImported={handleImported}
                />
            )}
        </section>
    )
}

function sourceBadge(entry: ShelfEntry): string {
    if (entry.source === "zenkb") {
        return entry.collectionTitle
            ? `ZenKB · ${entry.collectionTitle}`
            : "ZenKB"
    }
    if (entry.format === "epub") return "EPUB"
    if (entry.format === "pdf") return "PDF"
    if (entry.readerItem) return formatTypeLabel(entry.readerItem)
    if (entry.format === "html") return "网页文章"
    return entry.format.toUpperCase()
}

function ProgressChip({ progress }: { progress: number | null }) {
    if (progress === null || progress <= 0) {
        return (
            <span className="rounded-full border border-border/60 bg-background/60 px-2 py-0.5 text-[10px] font-medium text-muted-foreground">
                未开始
            </span>
        )
    }
    return (
        <span className="inline-flex items-center gap-1.5 rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-semibold text-primary">
            <span className="h-1.5 w-10 overflow-hidden rounded-full bg-primary/15">
                <span
                    className="block h-full rounded-full bg-primary"
                    style={{ width: `${Math.max(2, progress)}%` }}
                />
            </span>
            已读 {Math.round(progress)}%
        </span>
    )
}

function BookCard({
    entry,
    deleting,
    onOpen,
    onDelete,
}: {
    entry: ShelfEntry
    deleting: boolean
    onOpen: () => void
    onDelete: () => void
}) {
    const updated = formatDate(entry.updatedAt)
    const isZenkb = entry.source === "zenkb"
    return (
        <article
            className={cn(
                "group relative flex min-h-[168px] gap-4 rounded-[1.75rem] border bg-card/75 p-4 shadow-[0_10px_26px_rgba(44,35,26,0.06)] transition-all hover:-translate-y-0.5 hover:shadow-[0_16px_38px_rgba(44,35,26,0.11)]",
                isZenkb
                    ? "border-primary/25 bg-primary/[0.045] hover:border-primary/45"
                    : "border-border/70 hover:border-primary/35",
            )}
        >
            <button
                type="button"
                onClick={onOpen}
                className="flex min-w-0 flex-1 items-stretch gap-4 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-2xl"
                aria-label={`打开 ${entry.title}`}
            >
                <ShelfCover title={entry.title} />
                <span className="flex min-w-0 flex-1 flex-col py-0.5">
                    <span className="flex items-start justify-between gap-2">
                        <span className="line-clamp-2 font-display text-[17px] font-semibold leading-snug text-foreground">
                            {entry.title}
                        </span>
                    </span>
                    <span className="mt-1 truncate text-xs text-muted-foreground">
                        {entry.author || (isZenkb ? "来自知识库文档" : "本地导入")}
                    </span>
                    <span className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                        <span
                            className={cn(
                                "inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-semibold",
                                isZenkb
                                    ? "bg-primary/12 text-primary"
                                    : "bg-muted/80 text-foreground/70",
                            )}
                        >
                            {isZenkb ? (
                                <Database className="h-3 w-3" />
                            ) : (
                                <BookOpen className="h-3 w-3" />
                            )}
                            {sourceBadge(entry)}
                        </span>
                        {entry.chapterCount !== null && (
                            <span>{entry.chapterCount} 章</span>
                        )}
                        {updated && <span>{updated}</span>}
                    </span>
                    <span className="mt-auto flex items-center justify-between gap-2 pt-3">
                        <ProgressChip progress={entry.progress} />
                    </span>
                </span>
            </button>
            {entry.readerItemId && (
                <button
                    type="button"
                    onClick={(event) => {
                        event.stopPropagation()
                        onDelete()
                    }}
                    disabled={deleting}
                    aria-label={`移除 ${entry.title}`}
                    title="从书库移除"
                    className="absolute bottom-3 right-3 inline-flex h-7 w-7 items-center justify-center rounded-full text-muted-foreground/50 opacity-0 transition hover:bg-destructive/10 hover:text-destructive group-hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                    {deleting ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                        <Trash2 className="h-3.5 w-3.5" />
                    )}
                </button>
            )}
        </article>
    )
}

function ArticleRow({
    entry,
    first,
    deleting,
    onOpen,
    onDelete,
}: {
    entry: ShelfEntry
    first: boolean
    deleting: boolean
    onOpen: () => void
    onDelete: () => void
}) {
    const isZenkb = entry.source === "zenkb"
    return (
        <div
            className={cn(
                "group flex items-center gap-2 px-4 py-3 transition hover:bg-primary/[0.035]",
                !first && "border-t border-border/60",
            )}
        >
            <button
                type="button"
                onClick={onOpen}
                className="flex min-w-0 flex-1 items-center gap-3 rounded-2xl text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                aria-label={`打开 ${entry.title}`}
            >
                <span
                    className={cn(
                        "flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl border",
                        isZenkb
                            ? "border-primary/25 bg-primary/10 text-primary"
                            : "border-border/70 bg-background/70 text-muted-foreground",
                    )}
                >
                    {entry.format === "html" ? (
                        <Globe className="h-4 w-4" />
                    ) : isZenkb ? (
                        <Database className="h-4 w-4" />
                    ) : (
                        <FileText className="h-4 w-4" />
                    )}
                </span>
                <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-semibold text-foreground">
                        {entry.title}
                    </span>
                    <span className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                        <span>{sourceBadge(entry)}</span>
                        {entry.author && <span>· {entry.author}</span>}
                        {entry.chapterCount !== null && (
                            <span>· {entry.chapterCount} 节</span>
                        )}
                    </span>
                </span>
                <ProgressChip progress={entry.progress} />
            </button>
            {entry.readerItemId && (
                <button
                    type="button"
                    onClick={onDelete}
                    disabled={deleting}
                    aria-label={`移除 ${entry.title}`}
                    title="从书库移除"
                    className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-muted-foreground/55 transition hover:bg-destructive/10 hover:text-destructive focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                    {deleting ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                        <Trash2 className="h-3.5 w-3.5" />
                    )}
                </button>
            )}
        </div>
    )
}

function ModalFrame({
    title,
    eyebrow,
    icon,
    onClose,
    children,
    wide = false,
}: {
    title: string
    eyebrow: string
    icon: React.ReactNode
    onClose: () => void
    children: React.ReactNode
    wide?: boolean
}) {
    React.useEffect(() => {
        const onKeyDown = (event: KeyboardEvent) => {
            if (event.key === "Escape") onClose()
        }
        window.addEventListener("keydown", onKeyDown)
        return () => window.removeEventListener("keydown", onKeyDown)
    }, [onClose])

    return (
        <div
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm"
            onMouseDown={(event) => {
                if (event.target === event.currentTarget) onClose()
            }}
        >
            <div
                role="dialog"
                aria-modal="true"
                aria-label={title}
                className={cn(
                    "flex max-h-[90vh] w-full flex-col overflow-hidden rounded-[2rem] border border-border/70 bg-card shadow-2xl",
                    wide ? "max-w-2xl" : "max-w-lg",
                )}
            >
                <div className="flex items-start justify-between gap-3 border-b border-border/70 px-6 py-4">
                    <div className="flex items-start gap-3">
                        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-primary/10 text-primary">
                            {icon}
                        </span>
                        <div>
                            <p className="text-[10px] font-semibold uppercase tracking-[0.2em] text-primary">
                                {eyebrow}
                            </p>
                            <h3 className="mt-0.5 font-display text-xl text-foreground">
                                {title}
                            </h3>
                        </div>
                    </div>
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8 shrink-0 rounded-full"
                        onClick={onClose}
                        aria-label="关闭弹窗"
                    >
                        <X className="h-4 w-4" />
                    </Button>
                </div>
                {children}
            </div>
        </div>
    )
}

function BookImportModal({
    searchSpaceId,
    onClose,
    onImported,
}: {
    searchSpaceId: number
    onClose: () => void
    onImported: (response: ReaderOpenResponse) => void
}) {
    const [file, setFile] = React.useState<File | null>(null)
    const [alsoIndex, setAlsoIndex] = React.useState(false)
    const [dragging, setDragging] = React.useState(false)
    const [uploading, setUploading] = React.useState(false)
    const [error, setError] = React.useState<string | null>(null)
    const inputRef = React.useRef<HTMLInputElement | null>(null)

    const chooseFile = (candidate: File | undefined | null) => {
        if (!candidate) return
        const lowerName = candidate.name.toLowerCase()
        if (!BOOK_EXTENSIONS.some((extension) => lowerName.endsWith(extension))) {
            setError("仅支持 EPUB、PDF、Markdown（.md）和 TXT 文件。")
            setFile(null)
            return
        }
        setError(null)
        setFile(candidate)
    }

    const handleImport = async () => {
        if (!file || uploading) {
            if (!file) setError("请先选择一本书或文章文件。")
            return
        }
        setUploading(true)
        setError(null)
        try {
            const response = await importReaderFile(
                file,
                searchSpaceId,
                alsoIndex,
            )
            onImported(response)
        } catch (err) {
            setError(err instanceof Error ? err.message : "导入失败，请稍后重试。")
            setUploading(false)
        }
    }

    return (
        <ModalFrame
            title="导入书籍"
            eyebrow="Import · Book / Paper"
            icon={<Upload className="h-5 w-5" />}
            onClose={uploading ? () => undefined : onClose}
            wide
        >
            <div className="space-y-4 overflow-y-auto px-6 py-5">
                <div
                    onDragOver={(event) => {
                        event.preventDefault()
                        if (!uploading) setDragging(true)
                    }}
                    onDragLeave={(event) => {
                        event.preventDefault()
                        setDragging(false)
                    }}
                    onDrop={(event) => {
                        event.preventDefault()
                        setDragging(false)
                        if (!uploading) {
                            chooseFile(event.dataTransfer.files?.[0])
                        }
                    }}
                    onClick={() => {
                        if (!uploading) inputRef.current?.click()
                    }}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(event) => {
                        if (
                            !uploading &&
                            (event.key === "Enter" || event.key === " ")
                        ) {
                            event.preventDefault()
                            inputRef.current?.click()
                        }
                    }}
                    className={cn(
                        "flex cursor-pointer flex-col items-center justify-center rounded-[1.5rem] border-2 border-dashed px-5 py-8 text-center transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                        dragging
                            ? "border-primary bg-primary/10"
                            : "border-border bg-background/55 hover:border-primary/50 hover:bg-primary/[0.035]",
                    )}
                >
                    <input
                        ref={inputRef}
                        type="file"
                        accept={BOOK_EXTENSIONS.join(",")}
                        className="hidden"
                        onChange={(event) => {
                            chooseFile(event.target.files?.[0])
                            event.target.value = ""
                        }}
                        disabled={uploading}
                    />
                    <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-primary/10 text-primary">
                        {file ? (
                            <BookOpen className="h-6 w-6" />
                        ) : (
                            <Upload className="h-6 w-6" />
                        )}
                    </span>
                    {file ? (
                        <>
                            <p className="mt-3 max-w-full truncate text-sm font-semibold text-foreground">
                                {file.name}
                            </p>
                            <p className="mt-1 text-xs text-muted-foreground">
                                {(file.size / 1024 / 1024).toFixed(2)} MB ·
                                点击或拖拽可更换文件
                            </p>
                        </>
                    ) : (
                        <>
                            <p className="mt-3 text-sm font-semibold text-foreground">
                                拖拽书籍到这里，或点击选择
                            </p>
                            <p className="mt-1 text-xs leading-5 text-muted-foreground">
                                支持 EPUB、PDF、MD、TXT。大文件会自动进入后台解析，解析完成后可直接开始阅读。
                            </p>
                        </>
                    )}
                </div>

                <label className="flex cursor-pointer items-start gap-3 rounded-2xl border border-border/70 bg-background/45 px-4 py-3">
                    <input
                        type="checkbox"
                        checked={alsoIndex}
                        onChange={(event) => setAlsoIndex(event.target.checked)}
                        disabled={uploading}
                        className="mt-0.5 h-4 w-4 accent-[var(--primary)]"
                    />
                    <span>
                        <span className="block text-sm font-medium text-foreground">
                            同时加入当前空间知识库问答索引
                        </span>
                        <span className="mt-0.5 block text-xs leading-5 text-muted-foreground">
                            勾选后会同时走现有文档入库流程，书籍内容也可在首页问答中被引用。
                        </span>
                    </span>
                </label>

                {error && (
                    <div className="flex items-start gap-2 rounded-2xl border border-destructive/30 bg-destructive/5 px-4 py-3 text-xs leading-5 text-destructive">
                        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                        <span className="break-words">{error}</span>
                    </div>
                )}

                <div className="flex flex-wrap items-center justify-end gap-2">
                    <Button
                        type="button"
                        variant="outline"
                        className="rounded-full"
                        onClick={onClose}
                        disabled={uploading}
                    >
                        取消
                    </Button>
                    <Button
                        type="button"
                        className="gap-2 rounded-full"
                        onClick={() => void handleImport()}
                        disabled={uploading || !file}
                    >
                        {uploading ? (
                            <Loader2 className="h-4 w-4 animate-spin" />
                        ) : (
                            <Upload className="h-4 w-4" />
                        )}
                        {uploading ? "正在上传…" : "导入并开始阅读"}
                    </Button>
                </div>
            </div>
        </ModalFrame>
    )
}

function UrlImportModal({
    searchSpaceId,
    onClose,
    onImported,
}: {
    searchSpaceId: number
    onClose: () => void
    onImported: (response: ReaderOpenResponse) => void
}) {
    const [url, setUrl] = React.useState("")
    const [alsoIndex, setAlsoIndex] = React.useState(false)
    const [importing, setImporting] = React.useState(false)
    const [error, setError] = React.useState<string | null>(null)

    const handleImport = async (event: React.FormEvent) => {
        event.preventDefault()
        const value = url.trim()
        if (!value) {
            setError("请输入文章链接。")
            return
        }
        if (!/^https?:\/\//i.test(value)) {
            setError("仅支持公开 http/https 网页链接。")
            return
        }
        setImporting(true)
        setError(null)
        try {
            const response = await importReaderUrl({
                search_space_id: searchSpaceId,
                url: value,
                also_index_to_kb: alsoIndex,
            })
            onImported(response)
        } catch (err) {
            setError(err instanceof Error ? err.message : "网页导入失败。")
            setImporting(false)
        }
    }

    return (
        <ModalFrame
            title="导入网页文章"
            eyebrow="Import · Web Article"
            icon={<Link2 className="h-5 w-5" />}
            onClose={importing ? () => undefined : onClose}
        >
            <form onSubmit={(event) => void handleImport(event)} className="space-y-4 px-6 py-5">
                <label className="block">
                    <span className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                        文章 URL
                    </span>
                    <div className="mt-2 flex items-center gap-2 rounded-2xl border border-border/80 bg-background/70 px-4 py-3 focus-within:border-primary/50 focus-within:ring-2 focus-within:ring-primary/15">
                        <Globe className="h-4 w-4 shrink-0 text-primary" />
                        <input
                            type="url"
                            inputMode="url"
                            autoFocus
                            value={url}
                            onChange={(event) => setUrl(event.target.value)}
                            placeholder="https://example.com/article"
                            disabled={importing}
                            className="min-w-0 flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground"
                        />
                    </div>
                    <p className="mt-1.5 text-xs leading-5 text-muted-foreground">
                        仅允许公开的 http/https 地址；内网、回环地址与跳转到私网的链接会被安全拦截。
                    </p>
                </label>

                <label className="flex cursor-pointer items-start gap-3 rounded-2xl border border-border/70 bg-background/45 px-4 py-3">
                    <input
                        type="checkbox"
                        checked={alsoIndex}
                        onChange={(event) => setAlsoIndex(event.target.checked)}
                        disabled={importing}
                        className="mt-0.5 h-4 w-4 accent-[var(--primary)]"
                    />
                    <span className="text-xs leading-5 text-muted-foreground">
                        同时加入当前空间知识库问答索引（按需勾选）
                    </span>
                </label>

                {error && (
                    <div className="flex items-start gap-2 rounded-2xl border border-destructive/30 bg-destructive/5 px-4 py-3 text-xs leading-5 text-destructive">
                        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                        <span className="break-words">{error}</span>
                    </div>
                )}

                <div className="flex items-center justify-end gap-2">
                    <Button
                        type="button"
                        variant="outline"
                        className="rounded-full"
                        onClick={onClose}
                        disabled={importing}
                    >
                        取消
                    </Button>
                    <Button
                        type="submit"
                        className="gap-2 rounded-full"
                        disabled={importing || !url.trim()}
                    >
                        {importing ? (
                            <Loader2 className="h-4 w-4 animate-spin" />
                        ) : (
                            <Link2 className="h-4 w-4" />
                        )}
                        {importing ? "正在抓取文章…" : "导入并阅读"}
                    </Button>
                </div>
            </form>
        </ModalFrame>
    )
}

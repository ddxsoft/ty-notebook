"use client"

import * as React from "react"
import Link from "next/link"
import {
    AlertTriangle,
    ArrowLeft,
    BookOpen,
    Database,
    FileText,
    Loader2,
    RefreshCw,
    X,
} from "lucide-react"
import { AppShell } from "@/components/app-shell"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import {
    getDocuments,
    getZenKBDocuments,
    type Document,
    type ZenKBDocumentItem,
    type ZenKBDocumentListResponse,
} from "@/lib/api"

type SourceFilter = "ALL" | "LOCAL" | "ZENKB"

interface FocusTarget {
    source: "local" | "zenkb"
    docId: string
}

type ActiveDetail =
    | { kind: "local"; item: Document }
    | { kind: "zenkb"; item: ZenKBDocumentItem }

const SOURCE_FILTERS: Array<{ key: SourceFilter; label: string }> = [
    { key: "ALL", label: "全部" },
    { key: "LOCAL", label: "本地资料" },
    { key: "ZENKB", label: "ZenKB" },
]

const NON_RETRYABLE_REASONS = new Set([
    "disabled_globally",
    "disabled_for_space",
    "unsupported_contract",
])

function zenkbReasonText(reason: string | null | undefined): string {
    if (reason === "disabled_globally" || reason === "disabled_for_space") {
        return "当前空间未启用 ZenKB，可在对话区上方点击「ZenKB」徽标配置绑定集合。"
    }
    if (reason === "unsupported_contract") {
        return "当前 ZenKB 服务为 3.1 契约，暂不支持文档目录列表（升级至 3.2 后自动启用），对话检索不受影响。"
    }
    if (reason === "client_not_ready") {
        return "ZenKB 服务尚未就绪，请稍后重试。本地资料不受影响。"
    }
    if (reason === "no_authorized_collections") {
        return "当前 Token 未授权任何 ZenKB 集合，请检查 ZenKB 凭据配置。"
    }
    if (reason === "no_matching_collections") {
        return "当前空间绑定的集合不在 ZenKB 授权范围内，请调整空间集合绑定。"
    }
    return "ZenKB 文档目录暂不可用，请稍后重试。本地资料不受影响。"
}

function formatDateTime(value?: string | null): string {
    if (!value) return "暂无"
    const date = new Date(value)
    if (Number.isNaN(date.getTime())) return value
    return date.toLocaleString()
}

function formatUpdatedDate(value?: string | null): string {
    if (!value) return ""
    const date = new Date(value)
    if (Number.isNaN(date.getTime())) return value
    return date.toLocaleDateString()
}

function isBookItem(item: ZenKBDocumentItem): boolean {
    return item.source_kind === "book"
}

export default function ReaderPage() {
    return (
        <AppShell>
            {({ activeSpaceId }) => (
                <div className="flex min-h-0 flex-1 px-4 pb-4 pt-4">
                    <ReaderLibraryPreview searchSpaceId={activeSpaceId} />
                </div>
            )}
        </AppShell>
    )
}

function ReaderLibraryPreview({
    searchSpaceId,
}: {
    searchSpaceId: number | null
}) {
    const [sourceFilter, setSourceFilter] = React.useState<SourceFilter>("ALL")
    const [selectedCollectionId, setSelectedCollectionId] = React.useState<
        string | null
    >(null)
    const [localDocs, setLocalDocs] = React.useState<Document[]>([])
    const [zenkbResponse, setZenkbResponse] =
        React.useState<ZenKBDocumentListResponse | null>(null)
    const [zenkbItems, setZenkbItems] = React.useState<ZenKBDocumentItem[]>([])
    const [localLoading, setLocalLoading] = React.useState(true)
    const [zenkbLoading, setZenkbLoading] = React.useState(true)
    const [zenkbLoadingMore, setZenkbLoadingMore] = React.useState(false)
    const [zenkbError, setZenkbError] = React.useState<string | null>(null)
    const [reloadToken, setReloadToken] = React.useState(0)
    const [focus, setFocus] = React.useState<FocusTarget | null>(null)
    const [activeDetail, setActiveDetail] = React.useState<ActiveDetail | null>(
        null,
    )
    const focusAppliedRef = React.useRef<string | null>(null)
    const spaceRef = React.useRef(searchSpaceId)

    React.useEffect(() => {
        spaceRef.current = searchSpaceId
    }, [searchSpaceId])

    React.useEffect(() => {
        const params = new URLSearchParams(window.location.search)
        const source = params.get("source")
        const docId = params.get("doc_id")
        if (!docId || (source !== "local" && source !== "zenkb")) {
            return
        }
        setFocus({ source, docId })
        setSourceFilter(source === "zenkb" ? "ZENKB" : "LOCAL")
    }, [])

    React.useEffect(() => {
        setLocalDocs([])
        setLocalLoading(Boolean(searchSpaceId))
        setSelectedCollectionId(null)
        setActiveDetail(null)
        setZenkbResponse(null)
        setZenkbItems([])
        setZenkbError(null)
        setZenkbLoading(Boolean(searchSpaceId))
        focusAppliedRef.current = null
    }, [searchSpaceId])

    React.useEffect(() => {
        if (!searchSpaceId) return
        let cancelled = false
        setLocalLoading(true)
        void getDocuments(searchSpaceId, { pageSize: 200 })
            .then((docs) => {
                if (!cancelled) {
                    setLocalDocs(docs)
                }
            })
            .finally(() => {
                if (!cancelled) {
                    setLocalLoading(false)
                }
            })
        return () => {
            cancelled = true
        }
    }, [reloadToken, searchSpaceId])

    React.useEffect(() => {
        if (!searchSpaceId) return
        let cancelled = false
        setZenkbLoading(true)
        setZenkbError(null)
        void getZenKBDocuments(searchSpaceId, {
            collectionId: selectedCollectionId,
            limit: 50,
        })
            .then((response) => {
                if (cancelled) return
                setZenkbResponse(response)
                setZenkbItems(response.items ?? [])
            })
            .catch((error: unknown) => {
                if (cancelled) return
                setZenkbResponse(null)
                setZenkbItems([])
                setZenkbError(
                    error instanceof Error
                        ? error.message
                        : "加载 ZenKB 资料失败",
                )
            })
            .finally(() => {
                if (!cancelled) {
                    setZenkbLoading(false)
                }
            })
        return () => {
            cancelled = true
        }
    }, [reloadToken, searchSpaceId, selectedCollectionId])

    const focusKey = focus ? `${focus.source}:${focus.docId}` : null

    React.useEffect(() => {
        if (!focus || !focusKey || focusAppliedRef.current === focusKey) {
            return
        }
        if (focus.source === "local") {
            const match = localDocs.find(
                (doc) => String(doc.id) === focus.docId,
            )
            if (match) {
                focusAppliedRef.current = focusKey
                setActiveDetail({ kind: "local", item: match })
            }
            return
        }
        const match = zenkbItems.find(
            (item) => item.document_id === focus.docId,
        )
        if (match) {
            focusAppliedRef.current = focusKey
            setActiveDetail({ kind: "zenkb", item: match })
        }
    }, [focus, focusKey, localDocs, zenkbItems])

    const loadMoreZenkb = async () => {
        if (
            !searchSpaceId ||
            !zenkbResponse?.next_cursor ||
            zenkbLoadingMore
        ) {
            return
        }
        const requestSpaceId = searchSpaceId
        setZenkbLoadingMore(true)
        try {
            const next = await getZenKBDocuments(searchSpaceId, {
                collectionId: selectedCollectionId,
                cursor: zenkbResponse.next_cursor,
                limit: 50,
            })
            if (spaceRef.current !== requestSpaceId) return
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
            setZenkbResponse(next)
        } catch (error) {
            if (spaceRef.current !== requestSpaceId) return
            setZenkbError(
                error instanceof Error
                    ? error.message
                    : "加载更多 ZenKB 资料失败",
            )
        } finally {
            if (spaceRef.current === requestSpaceId) {
                setZenkbLoadingMore(false)
            }
        }
    }

    const showLocal = sourceFilter !== "ZENKB"
    const showZenkb = sourceFilter !== "LOCAL"
    const zenkbSupported = zenkbResponse?.supported === true
    const collections = zenkbResponse?.collections ?? []
    const canFilterCollections =
        showZenkb && zenkbSupported && collections.length > 0

    const visibleLocal = showLocal ? localDocs : []
    const normalizedCollectionId = selectedCollectionId?.toLowerCase() ?? null
    const visibleZenkb =
        showZenkb && zenkbSupported
            ? zenkbItems.filter(
                  (item) =>
                      !normalizedCollectionId ||
                      item.collection_id.toLowerCase() ===
                          normalizedCollectionId,
              )
            : []
    const totalVisible = visibleLocal.length + visibleZenkb.length
    const zenkbRetryable = Boolean(
        zenkbError ||
            (zenkbResponse &&
                !zenkbResponse.supported &&
                !NON_RETRYABLE_REASONS.has(zenkbResponse.reason)),
    )
    const focusResolved =
        focusKey === null || focusAppliedRef.current === focusKey
    const focusMissing = Boolean(
        focus && !focusResolved && !localLoading && !zenkbLoading,
    )
    const busy = localLoading || zenkbLoading

    return (
        <section className="flex h-full min-h-0 w-full flex-col gap-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                    <p className="text-xs font-semibold uppercase tracking-[0.2em] text-muted-foreground">
                        Reader · Library Preview
                    </p>
                    <h2 className="font-display text-2xl text-foreground">
                        书库预览
                    </h2>
                    <p className="mt-1 text-sm text-muted-foreground">
                        当前空间的双源资料入口：本地文档与 ZenKB 3.2
                        文档目录。
                    </p>
                </div>
                <div className="flex items-center gap-2">
                    <Link
                        href="/"
                        className="inline-flex items-center gap-1 rounded-full border border-border/70 bg-background/70 px-3 py-1.5 text-xs font-semibold text-muted-foreground transition hover:text-foreground"
                    >
                        <ArrowLeft className="h-3.5 w-3.5" />
                        返回对话
                    </Link>
                    <Button
                        type="button"
                        variant="outline"
                        className="gap-2 rounded-full"
                        onClick={() => setReloadToken((value) => value + 1)}
                        disabled={!searchSpaceId || busy}
                    >
                        {busy ? (
                            <Loader2 className="h-4 w-4 animate-spin" />
                        ) : (
                            <RefreshCw className="h-4 w-4" />
                        )}
                        刷新
                    </Button>
                </div>
            </div>

            <div
                role="note"
                className="flex items-start gap-2 rounded-2xl border border-primary/25 bg-primary/10 px-4 py-3 text-sm text-foreground"
            >
                <BookOpen className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
                <p>
                    <span className="font-semibold text-primary">
                        v0.3.0 M1 书库预览：
                    </span>
                    章节阅读器与双语对照翻译将在 M2–M3 上线
                </p>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                    {SOURCE_FILTERS.map((item) => {
                        const active = sourceFilter === item.key
                        return (
                            <button
                                key={item.key}
                                type="button"
                                onClick={() => setSourceFilter(item.key)}
                                aria-pressed={active}
                                className={cn(
                                    "rounded-full border px-3 py-1 text-xs font-semibold tracking-wide transition",
                                    active
                                        ? "border-primary/40 bg-primary/15 text-primary"
                                        : "border-border/70 bg-background/60 text-muted-foreground hover:text-foreground",
                                )}
                            >
                                {item.label}
                            </button>
                        )
                    })}
                    <span className="rounded-full border border-border/70 bg-background/70 px-3 py-1 text-xs text-muted-foreground">
                        {totalVisible} 项可见
                    </span>
                </div>
                {canFilterCollections && (
                    <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                            ZenKB 集合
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
                                        setSelectedCollectionId(collection.id)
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

            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1">
                {!searchSpaceId ? (
                    <div className="flex h-full min-h-40 items-center justify-center rounded-3xl border border-dashed border-border/70 bg-background/50 text-sm text-muted-foreground">
                        请选择或创建知识库
                    </div>
                ) : (
                    <>
                        {focusMissing && focus && (
                            <div className="flex items-start gap-2 rounded-2xl border border-amber-500/30 bg-amber-50 px-4 py-3 text-xs text-amber-800">
                                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                                <span>
                                    未在当前空间找到 URL 指定的资料（
                                    {focus.source === "zenkb"
                                        ? "ZenKB"
                                        : "本地"}
                                    : {focus.docId}）。它可能已被删除或不在当前作用域内。
                                </span>
                            </div>
                        )}

                        {activeDetail && (
                            <ActiveDetailCard
                                detail={activeDetail}
                                onClose={() => setActiveDetail(null)}
                            />
                        )}

                        {showLocal && (
                            <div className="space-y-3">
                                <div className="flex items-center justify-between gap-2">
                                    <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                                        <FileText className="h-4 w-4 text-muted-foreground" />
                                        本地资料
                                        <span className="rounded-full bg-muted/60 px-2 py-0.5 text-[11px] font-medium text-muted-foreground">
                                            {visibleLocal.length}
                                        </span>
                                    </h3>
                                    {localLoading && (
                                        <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
                                    )}
                                </div>
                                {localLoading && localDocs.length === 0 ? (
                                    <LoadingBlock label="正在加载本地资料…" />
                                ) : visibleLocal.length === 0 ? (
                                    <EmptyBlock text="当前空间暂无本地资料。可在首页上传文件或创建笔记。" />
                                ) : (
                                    <div className="grid gap-3 md:grid-cols-2 2xl:grid-cols-3">
                                        {visibleLocal.map((doc) => {
                                            const highlighted = Boolean(
                                                focus?.source === "local" &&
                                                    focus.docId ===
                                                        String(doc.id),
                                            )
                                            const selected =
                                                activeDetail?.kind ===
                                                    "local" &&
                                                activeDetail.item.id === doc.id
                                            return (
                                                <LocalPreviewCard
                                                    key={doc.id}
                                                    doc={doc}
                                                    highlighted={highlighted}
                                                    selected={selected}
                                                    onOpen={() =>
                                                        setActiveDetail({
                                                            kind: "local",
                                                            item: doc,
                                                        })
                                                    }
                                                />
                                            )
                                        })}
                                    </div>
                                )}
                            </div>
                        )}

                        {showZenkb && (
                            <div className="space-y-3">
                                <div className="flex items-center justify-between gap-2">
                                    <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                                        <Database className="h-4 w-4 text-primary" />
                                        ZenKB 资料
                                        {zenkbSupported && (
                                            <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[11px] font-medium text-primary">
                                                {visibleZenkb.length}
                                                {typeof zenkbResponse?.total ===
                                                "number"
                                                    ? ` / ${zenkbResponse.total}`
                                                    : ""}
                                            </span>
                                        )}
                                        {zenkbResponse?.contract_version && (
                                            <span className="rounded-full border border-border/70 px-2 py-0.5 text-[10px] font-medium text-muted-foreground">
                                                Contract{" "}
                                                {zenkbResponse.contract_version}
                                            </span>
                                        )}
                                    </h3>
                                    {zenkbLoading && (
                                        <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
                                    )}
                                </div>

                                {zenkbError && !zenkbResponse ? (
                                    <DegradedBlock text={zenkbError}>
                                        <Button
                                            type="button"
                                            size="sm"
                                            variant="outline"
                                            className="h-7 rounded-full"
                                            onClick={() =>
                                                setReloadToken(
                                                    (value) => value + 1,
                                                )
                                            }
                                        >
                                            重试
                                        </Button>
                                    </DegradedBlock>
                                ) : zenkbLoading && !zenkbResponse ? (
                                    <LoadingBlock label="正在加载 ZenKB 资料…" />
                                ) : zenkbResponse && !zenkbResponse.supported ? (
                                    sourceFilter === "ZENKB" ? (
                                        <DegradedBlock
                                            text={zenkbReasonText(
                                                zenkbResponse.reason,
                                            )}
                                        >
                                            {zenkbRetryable && (
                                                <Button
                                                    type="button"
                                                    size="sm"
                                                    variant="outline"
                                                    className="h-7 rounded-full"
                                                    onClick={() =>
                                                        setReloadToken(
                                                            (value) =>
                                                                value + 1,
                                                        )
                                                    }
                                                >
                                                    重试
                                                </Button>
                                            )}
                                        </DegradedBlock>
                                    ) : (
                                        <p className="rounded-2xl border border-dashed border-border/70 bg-background/50 px-4 py-3 text-xs text-muted-foreground">
                                            ZenKB 资料暂不可用，当前仅展示本地资料。
                                        </p>
                                    )
                                ) : visibleZenkb.length === 0 ? (
                                    <EmptyBlock
                                        text={
                                            selectedCollectionId
                                                ? "该集合下暂无文档。"
                                                : "当前空间暂无可用的 ZenKB 文档。"
                                        }
                                    />
                                ) : (
                                    <div className="grid gap-3 md:grid-cols-2 2xl:grid-cols-3">
                                        {visibleZenkb.map((item) => {
                                            const highlighted = Boolean(
                                                focus?.source === "zenkb" &&
                                                    focus.docId ===
                                                        item.document_id,
                                            )
                                            const selected =
                                                activeDetail?.kind ===
                                                    "zenkb" &&
                                                activeDetail.item
                                                    .document_id ===
                                                    item.document_id
                                            return (
                                                <ZenKBPreviewCard
                                                    key={item.document_id}
                                                    item={item}
                                                    highlighted={highlighted}
                                                    selected={selected}
                                                    onOpen={() =>
                                                        setActiveDetail({
                                                            kind: "zenkb",
                                                            item,
                                                        })
                                                    }
                                                />
                                            )
                                        })}
                                    </div>
                                )}

                                {zenkbSupported &&
                                    zenkbResponse?.next_cursor && (
                                        <div className="flex justify-center pb-1">
                                            <Button
                                                type="button"
                                                variant="outline"
                                                className="gap-2 rounded-full"
                                                onClick={() =>
                                                    void loadMoreZenkb()
                                                }
                                                disabled={zenkbLoadingMore}
                                            >
                                                {zenkbLoadingMore && (
                                                    <Loader2 className="h-4 w-4 animate-spin" />
                                                )}
                                                加载更多 ZenKB 资料
                                            </Button>
                                        </div>
                                    )}
                            </div>
                        )}
                    </>
                )}
            </div>
        </section>
    )
}

function LoadingBlock({ label }: { label: string }) {
    return (
        <div className="flex items-center justify-center gap-2 rounded-3xl border border-dashed border-border/70 bg-background/50 py-8 text-xs text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            {label}
        </div>
    )
}

function EmptyBlock({ text }: { text: string }) {
    return (
        <div className="rounded-2xl border border-dashed border-border/70 bg-background/60 px-4 py-4 text-xs text-muted-foreground">
            {text}
        </div>
    )
}

function DegradedBlock({
    text,
    children,
}: {
    text: string
    children?: React.ReactNode
}) {
    return (
        <div className="flex flex-wrap items-start gap-2 rounded-2xl border border-amber-500/30 bg-amber-50 px-4 py-3 text-xs text-amber-800">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span className="min-w-0 flex-1 break-words">{text}</span>
            {children}
        </div>
    )
}

function LocalPreviewCard({
    doc,
    highlighted,
    selected,
    onOpen,
}: {
    doc: Document
    highlighted: boolean
    selected: boolean
    onOpen: () => void
}) {
    return (
        <button
            type="button"
            onClick={onOpen}
            className={cn(
                "flex w-full items-start gap-3 rounded-2xl border border-border/70 bg-background/80 px-4 py-3 text-left text-card-foreground shadow-sm transition-all hover:-translate-y-0.5 hover:border-border hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                highlighted && "border-primary/50 ring-2 ring-primary/40",
                selected && "border-primary/50 bg-primary/5",
            )}
        >
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl border border-border/70 bg-background/80 text-muted-foreground">
                <FileText className="h-4 w-4" />
            </span>
            <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-semibold text-foreground">
                    {doc.title}
                </span>
                <span className="mt-1 flex flex-wrap gap-2 text-xs text-muted-foreground">
                    <span className="rounded-full bg-muted/60 px-2 py-0.5">
                        {doc.document_type ?? "本地文档"}
                    </span>
                    <span>
                        {new Date(doc.created_at).toLocaleDateString()}
                    </span>
                </span>
            </span>
            {highlighted && (
                <span className="rounded-full bg-primary/15 px-2 py-0.5 text-[10px] font-semibold text-primary">
                    来自链接
                </span>
            )}
        </button>
    )
}

function ZenKBPreviewCard({
    item,
    highlighted,
    selected,
    onOpen,
}: {
    item: ZenKBDocumentItem
    highlighted: boolean
    selected: boolean
    onOpen: () => void
}) {
    const updated = formatUpdatedDate(item.updated_at)
    return (
        <button
            type="button"
            onClick={onOpen}
            className={cn(
                "flex w-full items-start gap-3 rounded-2xl border border-primary/25 bg-primary/10 px-4 py-3 text-left text-card-foreground shadow-sm transition-all hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                highlighted && "ring-2 ring-primary/50",
                selected && "border-primary/50 bg-primary/15",
            )}
        >
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl border border-primary/30 bg-primary/15 text-primary">
                {isBookItem(item) ? (
                    <BookOpen className="h-4 w-4" />
                ) : (
                    <Database className="h-4 w-4" />
                )}
            </span>
            <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-semibold text-foreground">
                    {item.title}
                </span>
                <span className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                    <span className="rounded-full border border-primary/25 bg-background/70 px-2 py-0.5 font-semibold text-primary">
                        ZenKB
                    </span>
                    {item.collection_title && (
                        <span className="rounded-full bg-background/70 px-2 py-0.5">
                            {item.collection_title}
                        </span>
                    )}
                    {typeof item.page_count === "number" && (
                        <span>{item.page_count} 页</span>
                    )}
                    {updated && <span>{updated}</span>}
                </span>
                {item.tags && item.tags.length > 0 && (
                    <span className="mt-1.5 flex flex-wrap gap-1">
                        {item.tags.slice(0, 3).map((tag) => (
                            <span
                                key={tag}
                                className="rounded-full border border-border/60 bg-background/50 px-2 py-0.5 text-[10px] text-muted-foreground"
                            >
                                #{tag}
                            </span>
                        ))}
                    </span>
                )}
            </span>
            {highlighted && (
                <span className="rounded-full bg-primary/15 px-2 py-0.5 text-[10px] font-semibold text-primary">
                    来自链接
                </span>
            )}
        </button>
    )
}

function ActiveDetailCard({
    detail,
    onClose,
}: {
    detail: ActiveDetail
    onClose: () => void
}) {
    const isLocal = detail.kind === "local"
    return (
        <div className="rounded-3xl border border-primary/25 bg-card/80 p-4 shadow-sm">
            <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                    <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-muted-foreground">
                        {isLocal
                            ? "本地资料详情"
                            : "ZenKB 资料详情（只读）"}
                    </p>
                    <h3 className="mt-1 break-words font-display text-lg text-foreground">
                        {detail.item.title}
                    </h3>
                </div>
                <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-8 w-8 shrink-0 rounded-full"
                    onClick={onClose}
                    aria-label="关闭资料详情"
                    title="关闭"
                >
                    <X className="h-4 w-4" />
                </Button>
            </div>

            {detail.kind === "local" ? (
                <div className="mt-4 space-y-3 text-sm">
                    <div className="grid gap-3 sm:grid-cols-3">
                        <div>
                            <p className="text-xs text-muted-foreground">
                                类型
                            </p>
                            <p className="font-medium text-foreground">
                                {detail.item.document_type ?? "未知"}
                            </p>
                        </div>
                        <div>
                            <p className="text-xs text-muted-foreground">
                                创建时间
                            </p>
                            <p className="font-medium text-foreground">
                                {formatDateTime(detail.item.created_at)}
                            </p>
                        </div>
                        <div>
                            <p className="text-xs text-muted-foreground">
                                更新时间
                            </p>
                            <p className="font-medium text-foreground">
                                {formatDateTime(detail.item.updated_at)}
                            </p>
                        </div>
                    </div>
                    <p className="rounded-2xl border border-dashed border-border/70 bg-background/50 px-3 py-2 text-xs text-muted-foreground">
                        章节阅读器将在 M2
                        上线；当前可先查看本地资料元数据，或返回对话区勾选资料继续提问。
                    </p>
                </div>
            ) : (
                <div className="mt-4 space-y-3 text-sm">
                    <div className="grid gap-3 sm:grid-cols-4">
                        <div>
                            <p className="text-xs text-muted-foreground">
                                集合
                            </p>
                            <p className="font-medium text-foreground">
                                {detail.item.collection_title ?? "未知集合"}
                            </p>
                        </div>
                        <div>
                            <p className="text-xs text-muted-foreground">
                                类型
                            </p>
                            <p className="font-medium text-foreground">
                                {detail.item.source_kind === "book"
                                    ? "书籍"
                                    : "文章"}
                                {detail.item.media_type
                                    ? ` · ${detail.item.media_type}`
                                    : ""}
                            </p>
                        </div>
                        <div>
                            <p className="text-xs text-muted-foreground">
                                页数 / 字数
                            </p>
                            <p className="font-medium text-foreground">
                                {typeof detail.item.page_count === "number"
                                    ? `${detail.item.page_count} 页`
                                    : "页数未知"}
                                {" · "}
                                {typeof detail.item.char_count === "number"
                                    ? `${detail.item.char_count} 字`
                                    : "字数未知"}
                            </p>
                        </div>
                        <div>
                            <p className="text-xs text-muted-foreground">
                                更新时间
                            </p>
                            <p className="font-medium text-foreground">
                                {formatDateTime(detail.item.updated_at)}
                            </p>
                        </div>
                    </div>
                    <div className="grid gap-2 text-xs text-muted-foreground sm:grid-cols-2">
                        <p className="break-all">
                            document_id：
                            <span className="text-foreground">
                                {detail.item.document_id}
                            </span>
                        </p>
                        <p className="break-all">
                            revision_id：
                            <span className="text-foreground">
                                {detail.item.revision_id ?? "暂无"}
                            </span>
                        </p>
                    </div>
                    {detail.item.tags && detail.item.tags.length > 0 && (
                        <div className="flex flex-wrap gap-1.5">
                            {detail.item.tags.map((tag) => (
                                <span
                                    key={tag}
                                    className="rounded-full bg-muted/60 px-2 py-0.5 text-[11px] text-muted-foreground"
                                >
                                    #{tag}
                                </span>
                            ))}
                        </div>
                    )}
                    <p className="rounded-2xl border border-dashed border-primary/25 bg-primary/5 px-3 py-2 text-xs text-muted-foreground">
                        ZenKB 资料为只读预览，不会改变首页的问答资料勾选。章节阅读器与双语对照翻译将在
                        M2–M3 上线。
                    </p>
                </div>
            )}
        </div>
    )
}

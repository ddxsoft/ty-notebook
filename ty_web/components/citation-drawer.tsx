"use client"

import * as React from "react"
import {
    AlertTriangle,
    BookPlus,
    BookOpen,
    Check,
    Loader2,
    RefreshCw,
    ShieldCheck,
    X,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import {
    getDocumentByChunk,
    resolveReaderCitation,
    resolveZenKBCitation,
    submitZenKBFeedback,
    type BookSourceDraftInput,
    type BookSourceRead,
    type DocumentChunkLookup,
    type ReaderCitationResolved,
    type ZenKBCitationEntry,
    type ZenKBLocator,
    type ZenKBResolvedCitation,
} from "@/lib/api"

interface CitationDrawerProps {
    citationId: string | null
    searchSpaceId: number | null
    citation?: ZenKBCitationEntry | null
    sourceEntry?: BookSourceRead | null
    onClose: () => void
    /** v0.4.0 M3: hand the verified evidence to the book source library. */
    onSaveToBook?: (source: BookSourceDraftInput) => void
}

type Relevance = "relevant" | "irrelevant"

function describeLocator(locator?: ZenKBLocator | null): string[] {
    if (!locator) {
        return []
    }
    const parts: string[] = []
    if (typeof locator.page_start === "number") {
        parts.push(
            typeof locator.page_end === "number" &&
                locator.page_end !== locator.page_start
                ? `页码 P.${locator.page_start}-${locator.page_end}`
                : `页码 P.${locator.page_start}`,
        )
    }
    if (typeof locator.start_line === "number") {
        parts.push(
            typeof locator.end_line === "number" &&
                locator.end_line !== locator.start_line
                ? `行 ${locator.start_line}-${locator.end_line}`
                : `行 ${locator.start_line}`,
        )
    }
    return parts
}

function shortLocator(locator?: ZenKBLocator | null): string {
    const parts = describeLocator(locator)
    return parts.join(" · ")
}

export function CitationDrawer({
    citationId,
    searchSpaceId,
    citation,
    sourceEntry = null,
    onClose,
    onSaveToBook,
}: CitationDrawerProps) {
    const isReader =
        citationId !== null &&
        (/^(rd|ra)-\d+$/.test(citationId) ||
            citation?.source === "reader_block" ||
            citation?.source === "reader_annotation" ||
            sourceEntry?.source_type === "reader_block" ||
            sourceEntry?.source_type === "reader_annotation")
    const isZenKB =
        citationId !== null &&
        !isReader &&
        (/^zk-(\d+|[0-9a-f]{8})$/.test(citationId) ||
            sourceEntry?.source_type === "zenkb_chunk")
    const numericId =
        citationId !== null && !isZenKB && !isReader
            ? Number(citationId)
            : Number.NaN
    const sourceLocator =
        (sourceEntry?.locator as Record<string, unknown> | null | undefined) ??
        null
    const citationLocator =
        (citation?.locator as Record<string, unknown> | null | undefined) ?? null
    const mergedLocator = citationLocator ?? sourceLocator
    const reference =
        citation?.reference ??
        (typeof sourceLocator?.reference === "string"
            ? sourceLocator.reference
            : null)

    const [resolved, setResolved] = React.useState<ZenKBResolvedCitation | null>(
        null,
    )
    const [readerResolved, setReaderResolved] =
        React.useState<ReaderCitationResolved | null>(null)
    const [document, setDocument] = React.useState<DocumentChunkLookup | null>(
        null,
    )
    const [loading, setLoading] = React.useState(false)
    const [error, setError] = React.useState<string | null>(null)
    const [reloadToken, setReloadToken] = React.useState(0)
    const [feedbackLoading, setFeedbackLoading] =
        React.useState<Relevance | null>(null)
    const [feedbackSubmitted, setFeedbackSubmitted] =
        React.useState<Relevance | null>(null)
    const [feedbackError, setFeedbackError] = React.useState<string | null>(
        null,
    )

    React.useEffect(() => {
        setResolved(null)
        setReaderResolved(null)
        setDocument(null)
        setError(null)
        setFeedbackLoading(null)
        setFeedbackSubmitted(null)
        setFeedbackError(null)

        if (citationId === null) {
            setLoading(false)
            return
        }

        let cancelled = false
        const load = async () => {
            setLoading(true)
            try {
                if (isReader) {
                    if (!searchSpaceId) {
                        throw new Error("尚未选择搜索空间，无法验证阅读器引用")
                    }
                    const itemIdRaw =
                        mergedLocator?.reader_item_id ?? citation?.document_id
                    const itemId = Number(itemIdRaw)
                    const blockIdRaw =
                        mergedLocator?.block_id ??
                        (citationId.startsWith("rd-") &&
                        citation?.chunk_id?.startsWith("rb:")
                            ? citation.chunk_id.slice(3)
                            : undefined)
                    const annIdRaw =
                        mergedLocator?.annotation_id ??
                        (citationId.startsWith("ra-")
                            ? citationId.slice(3)
                            : citation?.chunk_id?.startsWith("ra:")
                              ? citation.chunk_id.slice(3)
                              : undefined)
                    if (!Number.isInteger(itemId) || itemId <= 0) {
                        if (sourceEntry) {
                            return
                        }
                        throw new Error("缺少阅读器书目定位信息，无法验证引用")
                    }
                    const result = await resolveReaderCitation({
                        searchSpaceId,
                        readerItemId: itemId,
                        blockId:
                            blockIdRaw !== undefined &&
                            Number.isInteger(Number(blockIdRaw))
                                ? Number(blockIdRaw)
                                : null,
                        annotationId:
                            annIdRaw !== undefined &&
                            Number.isInteger(Number(annIdRaw))
                                ? Number(annIdRaw)
                                : null,
                    })
                    if (!cancelled) {
                        setReaderResolved(result)
                    }
                } else if (isZenKB) {
                    if (!searchSpaceId) {
                        throw new Error("尚未选择搜索空间，无法验证引用")
                    }
                    if (!reference) {
                        if (sourceEntry) {
                            return
                        }
                        throw new Error(
                            "缺少引用签名 reference，无法验证该引用",
                        )
                    }
                    const result = await resolveZenKBCitation({
                        search_space_id: searchSpaceId,
                        reference,
                        before: 1,
                        after: 1,
                    })
                    if (!cancelled) {
                        setResolved(result)
                    }
                } else {
                    if (!Number.isInteger(numericId) || numericId <= 0) {
                        if (sourceEntry) {
                            return
                        }
                        throw new Error("无效的本地引用编号")
                    }
                    const result = await getDocumentByChunk(numericId)
                    if (!cancelled) {
                        setDocument(result)
                    }
                }
            } catch (err) {
                if (!cancelled) {
                    setError(
                        err instanceof Error
                            ? err.message
                            : "加载引用证据失败",
                    )
                }
            } finally {
                if (!cancelled) {
                    setLoading(false)
                }
            }
        }

        void load()
        return () => {
            cancelled = true
        }
    }, [
        citationId,
        citation?.chunk_id,
        citation?.document_id,
        isReader,
        isZenKB,
        mergedLocator,
        numericId,
        reference,
        reloadToken,
        searchSpaceId,
        sourceEntry,
    ])

    React.useEffect(() => {
        if (citationId === null) {
            return
        }
        const onKeyDown = (event: KeyboardEvent) => {
            if (event.key === "Escape") {
                onClose()
            }
        }
        window.addEventListener("keydown", onKeyDown)
        return () => window.removeEventListener("keydown", onKeyDown)
    }, [citationId, onClose])

    if (citationId === null) {
        return null
    }

    const locator = resolved?.locator ?? citation?.locator ?? null
    const locatorParts = describeLocator(locator)
    const title = isZenKB
        ? citation?.title ?? "ZenKB 证据"
        : document?.title ?? "本地资料"
    const targetChunk =
        document?.chunks?.find(
            (chunk) => String(chunk.id) === citationId,
        ) ?? null

    const feedbackRequestId =
        resolved?.request_id ?? citation?.request_id ?? null
    const feedbackChunkId = resolved?.chunk_id ?? citation?.chunk_id ?? null
    const canSubmitFeedback = Boolean(
        isZenKB &&
            searchSpaceId &&
            feedbackRequestId &&
            feedbackChunkId,
    )

    const zenkbDocumentId = resolved?.document_id || citation?.document_id || null
    const zenkbRevisionId =
        resolved?.revision_id || citation?.revision_id || null
    const zenkbChunkId = resolved?.chunk_id ?? citation?.chunk_id ?? null
    const locatorPage =
        typeof locator?.page_start === "number"
            ? locator.page_start
            : typeof locator?.page === "number"
              ? locator.page
              : null
    const locatorLine =
        typeof locator?.start_line === "number" ? locator.start_line : null

    let zenkbReaderHref: string | null = null
    if (zenkbDocumentId) {
        const params = new URLSearchParams({
            source: "zenkb",
            doc_id: String(zenkbDocumentId),
        })
        if (zenkbRevisionId) params.set("rev", zenkbRevisionId)
        if (locatorPage !== null) params.set("page", String(locatorPage))
        if (locatorLine !== null) params.set("line", String(locatorLine))
        if (zenkbChunkId) params.set("chunk_id", String(zenkbChunkId))
        const quoteText = resolved?.text.trim().slice(0, 160)
        if (quoteText) params.set("quote", quoteText)
        zenkbReaderHref = `/reader/open?${params.toString()}`
    }
    const zenkbReaderLabel =
        locatorPage !== null
            ? `在阅读器中打开并定位（P.${locatorPage}）`
            : locatorLine !== null
              ? `在阅读器中打开并定位（L.${locatorLine}）`
              : "在阅读器中打开全文"

    let localReaderHref: string | null = null
    if (!isZenKB && document?.id) {
        const params = new URLSearchParams({
            source: "local",
            doc_id: String(document.id),
        })
        if (targetChunk) {
            params.set("chunk_id", String(targetChunk.id))
            const quoteText = targetChunk.content.trim().slice(0, 160)
            if (quoteText) params.set("quote", quoteText)
        }
        localReaderHref = `/reader/open?${params.toString()}`
    }
    const readerHref = isZenKB ? zenkbReaderHref : localReaderHref
    const readerLabel = isZenKB
        ? zenkbReaderLabel
        : "在阅读器中打开并定位"

    const handleFeedback = async (relevance: Relevance) => {
        if (
            !resolved ||
            !searchSpaceId ||
            !feedbackRequestId ||
            !feedbackChunkId
        ) {
            setFeedbackError("缺少反馈所需的请求或片段标识")
            return
        }
        setFeedbackLoading(relevance)
        setFeedbackError(null)
        try {
            await submitZenKBFeedback({
                search_space_id: searchSpaceId,
                request_id: feedbackRequestId,
                chunk_id: feedbackChunkId,
                relevance,
            })
            setFeedbackSubmitted(relevance)
        } catch (err) {
            setFeedbackError(
                err instanceof Error ? err.message : "提交反馈失败",
            )
        } finally {
            setFeedbackLoading(null)
        }
    }

    const handleSaveToBook = () => {
        if (!onSaveToBook) {
            return
        }
        if (isZenKB && resolved) {
            const signature = [
                resolved.document_id
                    ? `document_id=${resolved.document_id}`
                    : "",
                resolved.revision_id
                    ? `revision_id=${resolved.revision_id}`
                    : "",
                resolved.chunk_id ? `chunk_id=${resolved.chunk_id}` : "",
                reference ? `reference=${reference}` : "",
            ]
                .filter(Boolean)
                .join("; ")
            onSaveToBook({
                source_type: "zenkb_chunk",
                source_ref_id: resolved.chunk_id,
                citation_key: citationId,
                title: citation?.title ?? "ZenKB 证据",
                excerpt: resolved.text,
                locator: resolved.locator ?? citation?.locator ?? null,
                author_note: signature
                    ? `签名验签元数据：${signature}`
                    : "来自 ZenKB 验签证据",
            })
            return
        }
        if (!isZenKB && document) {
            onSaveToBook({
                source_type: "local_document",
                source_ref_id: String(document.id),
                citation_key: citationId,
                title: document.title ?? "本地资料",
                excerpt:
                    targetChunk?.content ??
                    (document.content ? document.content.slice(0, 2000) : ""),
                locator: citation?.locator ?? null,
                author_note: `来自本地资料 #${document.id}`,
            })
        }
    }

    const neighbors = resolved?.neighbors ?? []

    return (
        <div className="fixed inset-0 z-50 flex justify-end">
            <div
                className="absolute inset-0 bg-black/40 backdrop-blur-sm"
                aria-hidden="true"
                onClick={onClose}
            />
            <aside
                role="dialog"
                aria-modal="true"
                aria-label="引用溯源"
                className="relative z-10 flex h-full w-full max-w-xl flex-col border-l border-border/70 bg-background shadow-2xl"
            >
                <header className="flex items-start justify-between gap-3 border-b border-border/70 px-5 py-4">
                    <div className="min-w-0">
                        <p className="text-[10px] font-semibold uppercase tracking-[0.2em] text-muted-foreground">
                            {isZenKB ? "ZenKB 证据溯源" : "本地资料引用"}
                        </p>
                        <h2 className="truncate font-display text-lg text-foreground">
                            {title}
                        </h2>
                        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                            <span className="rounded-full border border-border/70 bg-muted/50 px-2 py-0.5 font-semibold">
                                {isZenKB ? citationId : `#${citationId}`}
                            </span>
                            {locatorParts.map((part) => (
                                <span
                                    key={part}
                                    className="rounded-full border border-border/70 bg-background px-2 py-0.5"
                                >
                                    {part}
                                </span>
                            ))}
                            {isZenKB && citation?.ranking_method && (
                                <span className="rounded-full border border-border/70 bg-background px-2 py-0.5">
                                    排序 {citation.ranking_method}
                                </span>
                            )}
                            {isZenKB && typeof citation?.score === "number" && (
                                <span className="rounded-full border border-border/70 bg-background px-2 py-0.5">
                                    得分 {citation.score.toFixed(2)}
                                </span>
                            )}
                        </div>
                    </div>
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        onClick={onClose}
                        aria-label="关闭引用溯源"
                        title="关闭"
                        className="h-8 w-8 shrink-0 rounded-full"
                    >
                        <X className="h-4 w-4" />
                    </Button>
                </header>

                <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4 text-sm">
                    {loading && (
                        <div className="flex items-center gap-2 rounded-2xl border border-border/70 bg-muted/30 px-4 py-3 text-xs text-muted-foreground">
                            <Loader2 className="h-4 w-4 animate-spin" />
                            {isZenKB
                                ? "正在验证引用签名并读取精确原文…"
                                : "正在读取资料片段…"}
                        </div>
                    )}

                    {error && (
                        <div className="rounded-2xl border border-destructive/40 bg-destructive/5 px-4 py-3 text-xs text-destructive">
                            <div className="flex items-start gap-2">
                                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                                <span className="break-words">{error}</span>
                            </div>
                            <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                className="mt-3 h-8 rounded-full"
                                onClick={() => setReloadToken((value) => value + 1)}
                            >
                                <RefreshCw className="mr-1 h-3.5 w-3.5" />
                                重试
                            </Button>
                        </div>
                    )}

                    {isZenKB && !loading && !error && resolved && (
                        <>
                            {resolved.superseded && (
                                <div className="flex items-start gap-2 rounded-2xl border border-amber-400/70 bg-amber-50 px-4 py-3 text-xs font-medium text-amber-900">
                                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                                    <span>
                                        该文档已发布更新版本，当前展示的是引用时的历史版本原文
                                    </span>
                                </div>
                            )}

                            <div className="flex items-center gap-2 text-xs font-semibold text-emerald-700">
                                <ShieldCheck className="h-4 w-4" />
                                已验签 · 证据原文
                            </div>
                            <section className="rounded-2xl border border-emerald-500/20 bg-emerald-50/60 p-4 leading-7 text-foreground">
                                <p className="whitespace-pre-wrap break-words">
                                    {resolved.text}
                                </p>
                            </section>

                            <div className="grid gap-2 text-[11px] text-muted-foreground">
                                <div className="break-all rounded-xl border border-border/60 bg-muted/30 px-3 py-2">
                                    片段 ID: {resolved.chunk_id}
                                </div>
                                {resolved.revision_id && (
                                    <div className="break-all rounded-xl border border-border/60 bg-muted/30 px-3 py-2">
                                        修订版本: {resolved.revision_id}
                                    </div>
                                )}
                            </div>

                            {resolved.truncated && (
                                <p className="text-[11px] text-muted-foreground">
                                    证据原文超出返回预算，以上为截断后的内容。
                                </p>
                            )}

                            {neighbors.length > 0 && (
                                <section className="space-y-2">
                                    <h3 className="text-xs font-semibold text-foreground/90">
                                        相邻片段
                                    </h3>
                                    {neighbors.map((neighbor, index) => (
                                        <div
                                            key={
                                                neighbor.chunk_id ??
                                                neighbor.id ??
                                                `neighbor-${index}`
                                            }
                                            className="rounded-2xl border border-border/60 bg-muted/20 p-3 text-xs leading-6"
                                        >
                                            {shortLocator(neighbor.locator) && (
                                                <p className="mb-1 text-[10px] font-semibold text-muted-foreground">
                                                    {shortLocator(neighbor.locator)}
                                                </p>
                                            )}
                                            <p className="whitespace-pre-wrap break-words">
                                                {neighbor.text ?? ""}
                                            </p>
                                        </div>
                                    ))}
                                </section>
                            )}

                            <section className="rounded-2xl border border-border/70 p-4">
                                <p className="text-xs font-semibold text-foreground">
                                    这条证据对你有帮助吗？
                                </p>
                                <div className="mt-3 flex flex-wrap items-center gap-2">
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant={
                                            feedbackSubmitted === "relevant"
                                                ? "default"
                                                : "outline"
                                        }
                                        disabled={
                                            feedbackLoading !== null ||
                                            feedbackSubmitted !== null ||
                                            !canSubmitFeedback
                                        }
                                        onClick={() => void handleFeedback("relevant")}
                                        className="h-8 rounded-full"
                                    >
                                        {feedbackLoading === "relevant" && (
                                            <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
                                        )}
                                        有帮助
                                    </Button>
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant={
                                            feedbackSubmitted === "irrelevant"
                                                ? "default"
                                                : "outline"
                                        }
                                        disabled={
                                            feedbackLoading !== null ||
                                            feedbackSubmitted !== null ||
                                            !canSubmitFeedback
                                        }
                                        onClick={() => void handleFeedback("irrelevant")}
                                        className="h-8 rounded-full"
                                    >
                                        {feedbackLoading === "irrelevant" && (
                                            <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
                                        )}
                                        不相关
                                    </Button>
                                    {feedbackSubmitted && (
                                        <span className="inline-flex items-center gap-1 text-xs font-semibold text-emerald-700">
                                            <Check className="h-3.5 w-3.5" />
                                            已反馈
                                        </span>
                                    )}
                                </div>
                                {!canSubmitFeedback && !feedbackSubmitted && (
                                    <p className="mt-2 text-[11px] text-muted-foreground">
                                        缺少请求或片段标识，暂时无法提交反馈。
                                    </p>
                                )}
                                {feedbackError && (
                                    <p className="mt-2 text-[11px] text-destructive">
                                        {feedbackError}
                                    </p>
                                )}
                            </section>
                        </>
                    )}

                    {isReader && !loading && !error && readerResolved && (
                        <>
                            <div className="flex flex-wrap gap-1.5 text-[11px] text-muted-foreground">
                                <span className="rounded-full border border-amber-400/50 bg-amber-50 px-2 py-0.5 font-medium text-amber-800 dark:bg-amber-500/15 dark:text-amber-200">
                                    阅读器 · {readerResolved.format.toUpperCase()}
                                </span>
                                {readerResolved.chapter_title && (
                                    <span className="rounded-full border border-border/70 bg-background px-2 py-0.5">
                                        {readerResolved.chapter_title}
                                    </span>
                                )}
                            </div>
                            <section className="rounded-2xl border border-amber-400/40 bg-amber-50/40 p-4 leading-7 dark:bg-amber-500/10">
                                <p className="mb-1.5 text-[10px] font-semibold uppercase tracking-[0.18em] text-amber-800 dark:text-amber-300">
                                    原文片段
                                </p>
                                <p className="whitespace-pre-wrap break-words text-sm text-foreground">
                                    {readerResolved.source_text}
                                </p>
                            </section>
                            {readerResolved.translation?.translated_text && (
                                <section className="rounded-2xl border border-primary/25 bg-primary/5 p-4 leading-7">
                                    <p className="mb-1.5 text-[10px] font-semibold uppercase tracking-[0.18em] text-primary">
                                        译文（{readerResolved.translation.target_lang}）
                                    </p>
                                    <p className="whitespace-pre-wrap break-words text-sm text-foreground">
                                        {readerResolved.translation.translated_text}
                                    </p>
                                </section>
                            )}
                            {readerResolved.annotations.length > 0 && (
                                <section className="space-y-2">
                                    <p className="text-[11px] font-semibold text-muted-foreground">
                                        关联批注（{readerResolved.annotations.length}）
                                    </p>
                                    {readerResolved.annotations.map((ann) => (
                                        <div
                                            key={ann.id}
                                            className="rounded-xl border border-border/70 bg-card p-3 text-xs"
                                        >
                                            <p className="italic text-muted-foreground">
                                                {ann.quote_text}
                                            </p>
                                            {ann.note_text && (
                                                <p className="mt-1 text-foreground">
                                                    {ann.note_text}
                                                </p>
                                            )}
                                        </div>
                                    ))}
                                </section>
                            )}
                        </>
                    )}

                    {!loading &&
                        !error &&
                        !resolved &&
                        !readerResolved &&
                        !document &&
                        sourceEntry && (
                            <section className="space-y-2 rounded-2xl border border-border/70 bg-card p-4 text-xs">
                                <p className="font-semibold text-foreground">
                                    {sourceEntry.title}
                                </p>
                                <p className="whitespace-pre-wrap leading-6 text-foreground/90">
                                    {sourceEntry.excerpt || "（无摘录内容）"}
                                </p>
                                {sourceEntry.author_note && (
                                    <p className="border-t border-border/50 pt-2 text-muted-foreground">
                                        作者批注：{sourceEntry.author_note}
                                    </p>
                                )}
                            </section>
                        )}

                    {!isZenKB && !isReader && !loading && !error && document && (
                        <>
                            <div className="flex flex-wrap gap-1.5 text-[11px] text-muted-foreground">
                                <span className="rounded-full border border-border/70 bg-muted/50 px-2 py-0.5">
                                    资料 ID {document.id}
                                </span>
                                {document.document_type && (
                                    <span className="rounded-full border border-border/70 bg-background px-2 py-0.5">
                                        {document.document_type}
                                    </span>
                                )}
                            </div>
                            {targetChunk ? (
                                <section className="rounded-2xl border border-primary/30 bg-primary/5 p-4 leading-7">
                                    <p className="mb-2 text-[10px] font-semibold uppercase tracking-[0.18em] text-primary">
                                        命中片段 · Chunk {targetChunk.id}
                                    </p>
                                    <p className="whitespace-pre-wrap break-words">
                                        {targetChunk.content}
                                    </p>
                                </section>
                            ) : (
                                <div className="rounded-2xl border border-amber-400/60 bg-amber-50 px-4 py-3 text-xs text-amber-800">
                                    未在该文档的片段列表中找到编号为 {citationId} 的片段。
                                </div>
                            )}
                            {!targetChunk && document.content && (
                                <p className="whitespace-pre-wrap break-words text-xs leading-6 text-muted-foreground">
                                    {document.content.slice(0, 1200)}
                                </p>
                            )}
                        </>
                    )}
                </div>
                {onSaveToBook && isReader && readerResolved !== null ? (
                    <div className="border-t border-border/70 px-5 py-3">
                        <Button
                            type="button"
                            variant="outline"
                            className="h-9 w-full rounded-full text-xs"
                            onClick={() => {
                                const firstAnn = readerResolved.annotations[0]
                                onSaveToBook({
                                    source_type: firstAnn
                                        ? "reader_annotation"
                                        : "reader_block",
                                    source_ref_id: String(
                                        firstAnn?.id ??
                                            readerResolved.block_id ??
                                            readerResolved.reader_item_id,
                                    ),
                                    citation_key: firstAnn
                                        ? `ra-${firstAnn.id}`
                                        : readerResolved.block_id
                                          ? `rd-${readerResolved.block_id}`
                                          : undefined,
                                    title: [
                                        readerResolved.item_title,
                                        readerResolved.chapter_title,
                                    ]
                                        .filter(Boolean)
                                        .join(" · "),
                                    excerpt: readerResolved.source_text,
                                    author_note: firstAnn?.note_text,
                                    locator: readerResolved.locator,
                                })
                            }}
                        >
                            <BookPlus className="mr-1.5 h-3.5 w-3.5" />
                            收入书稿素材
                        </Button>
                    </div>
                ) : null}
                {isReader && readerResolved !== null ? (
                    <div className="border-t border-border/70 px-5 py-3">
                        <a
                            href={(() => {
                                const params = new URLSearchParams()
                                if (readerResolved.chapter_id !== null)
                                    params.set(
                                        "chapter",
                                        String(readerResolved.chapter_id),
                                    )
                                if (readerResolved.block_id !== null)
                                    params.set(
                                        "block",
                                        String(readerResolved.block_id),
                                    )
                                const annId =
                                    readerResolved.locator?.annotation_id ??
                                    readerResolved.annotations[0]?.id
                                if (annId)
                                    params.set("annotation", String(annId))
                                const qs = params.toString()
                                return `/reader/${readerResolved.reader_item_id}${qs ? `?${qs}` : ""}`
                            })()}
                            className="inline-flex h-10 w-full items-center justify-center gap-2 rounded-full bg-primary px-4 text-sm font-medium text-primary-foreground transition-colors hover:bg-primary/90"
                        >
                            <BookOpen className="h-4 w-4 shrink-0" />
                            在阅读器中定位
                        </a>
                    </div>
                ) : null}
                {onSaveToBook &&
                ((isZenKB && resolved !== null) ||
                    (!isZenKB && !isReader && document !== null)) ? (
                    <div className="border-t border-border/70 px-5 py-3">
                        <Button
                            type="button"
                            variant="outline"
                            className="h-9 w-full rounded-full text-xs"
                            onClick={handleSaveToBook}
                        >
                            <BookPlus className="mr-1.5 h-3.5 w-3.5" />
                            收藏到书稿素材
                        </Button>
                    </div>
                ) : null}
                {readerHref && (
                    <div className="border-t border-border/70 px-5 py-3">
                        <a
                            href={readerHref}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex h-10 w-full items-center justify-center gap-2 rounded-full bg-primary px-4 text-sm font-medium text-primary-foreground ring-offset-background transition-colors hover:bg-primary/90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
                        >
                            <BookOpen className="h-4 w-4 shrink-0" />
                            {readerLabel}
                        </a>
                    </div>
                )}
            </aside>
        </div>
    )
}

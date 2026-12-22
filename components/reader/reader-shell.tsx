"use client"

import * as React from "react"
import Link from "next/link"
import {
    AlertTriangle,
    ArrowLeft,
    Bookmark,
    BookmarkCheck,
    BookOpen,
    Check,
    ChevronLeft,
    Loader2,
    Maximize2,
    Minimize2,
    PanelLeftClose,
    PanelLeftOpen,
    RefreshCw,
    Sparkles,
    X,
} from "lucide-react"
import {
    BilingualCanvas,
    ReaderChapterNavigation,
} from "@/components/reader/bilingual-canvas"
import { ReaderTocSidebar } from "@/components/reader/reader-toc-sidebar"
import {
    ReaderCompanionDrawer,
    type CompanionPendingAsk,
    type CompanionPendingExcerpt,
    type CompanionTab,
} from "@/components/reader/reader-companion-drawer"
import { TranslationSettingsPopover } from "@/components/reader/translation-settings-popover"
import { Button } from "@/components/ui/button"
import {
    getTranslationStatus,
    getReaderChapterBlocks,
    getReaderItem,
    getReaderToc,
    getReadingProgress,
    saveReadingProgress,
    syncReaderItem,
    type BlockTranslationRead,
    type ReaderBlockRead,
    type ReaderBookmark,
    type ReaderChapterNode,
    type ReaderItem,
    type ReaderViewMode,
    type TranslationStatusResponse,
    type TranslationStyle,
} from "@/lib/api"
import { cn } from "@/lib/utils"

type FontSize = "S" | "M" | "L"
type SaveState = "idle" | "pending" | "saving" | "saved" | "error"

interface PendingLocate {
    blockId: number | null
    highlight: boolean
    scrollToTop: boolean
}

interface ReaderShellProps {
    itemId: number | null
    initialChapterId: number | null
    initialBlockId: number | null
    focusMode: boolean
    onFocusModeChange: (value: boolean) => void
}

const FONT_CLASSES: Record<FontSize, string> = {
    S: "text-[15px] leading-7",
    M: "text-[17px] leading-8",
    L: "text-[19px] leading-9",
}

const VIEW_MODE_OPTIONS: Array<{
    value: ReaderViewMode
    label: string
    title: string
}> = [
    { value: "original", label: "原文", title: "仅显示原文" },
    {
        value: "side-by-side",
        label: "左右对照",
        title: "原文与译文逐段左右对齐",
    },
    {
        value: "interleaved",
        label: "段间交错",
        title: "原文在上，译文紧贴其下",
    },
    {
        value: "translation-only",
        label: "仅译文",
        title: "单栏仅显示译文，代码与公式保留原文",
    },
]

function isTranslationStyle(value: unknown): value is TranslationStyle {
    return value === "standard" || value === "academic" || value === "literal"
}

function isReaderViewMode(value: unknown): value is ReaderViewMode {
    return (
        value === "original" ||
        value === "side-by-side" ||
        value === "interleaved" ||
        value === "translation-only"
    )
}

function flattenChapters(
    nodes: ReaderChapterNode[],
    result: ReaderChapterNode[] = [],
): ReaderChapterNode[] {
    for (const node of nodes) {
        result.push(node)
        flattenChapters(node.children ?? [], result)
    }
    return result
}

function stringMeta(
    metadata: Record<string, unknown> | null | undefined,
    key: string,
): string | null {
    const value = metadata?.[key]
    return typeof value === "string" && value.trim() ? value : null
}

function sourceBadge(item: ReaderItem): string {
    if (item.source_type === "zenkb") {
        const collection = stringMeta(item.item_metadata, "collection_title")
        return collection ? `ZenKB · ${collection}` : "ZenKB"
    }
    if (item.source_type === "web_url" || item.format === "html") {
        return "网页文章"
    }
    if (item.source_type === "local_document") return "本地文档"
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

function parsePositiveInt(value: string | null): number | null {
    if (!value || !/^\d+$/.test(value)) return null
    const parsed = Number(value)
    return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null
}

function blockLocationLabel(
    locator: Record<string, unknown> | null | undefined,
): string | null {
    if (!locator) return null
    if (typeof locator.page_start === "number") {
        return `P.${locator.page_start}`
    }
    if (typeof locator.start_line === "number") {
        return `L.${locator.start_line}`
    }
    return null
}

export function ReaderShell({
    itemId,
    initialChapterId,
    initialBlockId,
    focusMode,
    onFocusModeChange,
}: ReaderShellProps) {
    const [item, setItem] = React.useState<ReaderItem | null>(null)
    const [itemLoading, setItemLoading] = React.useState(true)
    const [itemError, setItemError] = React.useState<string | null>(null)
    const [reloadToken, setReloadToken] = React.useState(0)

    const [toc, setToc] = React.useState<ReaderChapterNode[]>([])
    const [flatChapters, setFlatChapters] = React.useState<
        ReaderChapterNode[]
    >([])
    const [contentLoading, setContentLoading] = React.useState(false)
    const [contentError, setContentError] = React.useState<string | null>(null)
    const [contentReloadToken, setContentReloadToken] = React.useState(0)
    const [currentChapterId, setCurrentChapterId] = React.useState<
        number | null
    >(null)

    const [blocks, setBlocks] = React.useState<ReaderBlockRead[]>([])
    const [blockLoading, setBlockLoading] = React.useState(false)
    const [blockError, setBlockError] = React.useState<string | null>(null)
    const [blockReloadToken, setBlockReloadToken] = React.useState(0)
    const [prevChapterId, setPrevChapterId] = React.useState<number | null>(
        null,
    )
    const [nextChapterId, setNextChapterId] = React.useState<number | null>(
        null,
    )
    const [prevChapterTitle, setPrevChapterTitle] = React.useState<
        string | null
    >(null)
    const [nextChapterTitle, setNextChapterTitle] = React.useState<
        string | null
    >(null)
    const [activeBlockId, setActiveBlockId] = React.useState<number | null>(
        null,
    )
    const [highlightBlockId, setHighlightBlockId] = React.useState<
        number | null
    >(null)
    const [bookmarks, setBookmarks] = React.useState<ReaderBookmark[]>([])
    const [fontSize, setFontSize] = React.useState<FontSize>("M")
    const [tocOpen, setTocOpen] = React.useState(false)
    const [saveState, setSaveState] = React.useState<SaveState>("idle")
    const [viewMode, setViewMode] = React.useState<ReaderViewMode>("original")
    const [targetLang, setTargetLang] = React.useState("zh-CN")
    const [translationStyle, setTranslationStyle] =
        React.useState<TranslationStyle>("standard")
    const [translationStatus, setTranslationStatus] =
        React.useState<TranslationStatusResponse | null>(null)
    const [companionOpen, setCompanionOpen] = React.useState(false)
    const [companionTab, setCompanionTab] = React.useState<CompanionTab>("ai")
    const [pendingAskContext, setPendingAskContext] =
        React.useState<CompanionPendingAsk | null>(null)
    const [pendingExcerpt, setPendingExcerpt] =
        React.useState<CompanionPendingExcerpt | null>(null)
    const companionRequestIdRef = React.useRef(0)
    const [stale, setStale] = React.useState(false)
    const [latestRevisionId, setLatestRevisionId] = React.useState<
        string | null
    >(null)
    const [syncingRevision, setSyncingRevision] = React.useState(false)
    const [syncError, setSyncError] = React.useState<string | null>(null)
    const [syncNotice, setSyncNotice] = React.useState<string | null>(null)
    const syncNoticeTimerRef = React.useRef<number | null>(null)

    const scrollRef = React.useRef<HTMLDivElement | null>(null)
    const pendingLocateRef = React.useRef<PendingLocate | null>(null)
    const highlightTimerRef = React.useRef<number | null>(null)
    const viewPrefsRef = React.useRef<Record<string, unknown>>({})
    const tocParamKeyRef = React.useRef<string | null>(null)
    const tocRefreshTimerRef = React.useRef<number | null>(null)

    const translationReady = Boolean(
        translationStatus?.enabled && translationStatus?.ready,
    )
    const itemReady = Boolean(
        itemId && item && item.id === itemId && item.parse_status === "ready",
    )
    const itemParsing = Boolean(
        itemId &&
            item &&
            item.id === itemId &&
            (item.parse_status === "pending" ||
                item.parse_status === "parsing"),
    )
    const itemFormat = item?.format ?? ""
    const effectiveMode: ReaderViewMode = translationReady
        ? viewMode
        : "original"
    const translationQueryKey =
        effectiveMode === "original"
            ? "original"
            : `${targetLang}:${translationStyle}`

    React.useEffect(() => {
        function handleResize() {
            if (window.innerWidth < 1024) setTocOpen(false)
            if (window.innerWidth < 768) {
                setViewMode((previous) =>
                    previous === "side-by-side" ? "interleaved" : previous,
                )
            }
        }
        setTocOpen(window.innerWidth >= 1024)
        window.addEventListener("resize", handleResize)
        return () => window.removeEventListener("resize", handleResize)
    }, [])

    React.useEffect(() => {
        setItem(null)
        setItemError(null)
        setItemLoading(true)
        setToc([])
        setFlatChapters([])
        setCurrentChapterId(null)
        setBlocks([])
        setActiveBlockId(null)
        setHighlightBlockId(null)
        setBookmarks([])
        setFontSize("M")
        setViewMode("original")
        setTargetLang("zh-CN")
        setTranslationStyle("standard")
        setTranslationStatus(null)
        setSaveState("idle")
        setCompanionOpen(false)
        setCompanionTab("ai")
        setPendingAskContext(null)
        setPendingExcerpt(null)
        companionRequestIdRef.current = 0
        setStale(false)
        setLatestRevisionId(null)
        setSyncingRevision(false)
        setSyncError(null)
        setSyncNotice(null)
        if (syncNoticeTimerRef.current !== null) {
            window.clearTimeout(syncNoticeTimerRef.current)
            syncNoticeTimerRef.current = null
        }
        setContentError(null)
        setBlockError(null)
        setPrevChapterId(null)
        setNextChapterId(null)
        pendingLocateRef.current = null
        viewPrefsRef.current = {}
        tocParamKeyRef.current = null
        if (tocRefreshTimerRef.current !== null) {
            window.clearTimeout(tocRefreshTimerRef.current)
            tocRefreshTimerRef.current = null
        }
        if (highlightTimerRef.current !== null) {
            window.clearTimeout(highlightTimerRef.current)
            highlightTimerRef.current = null
        }
    }, [itemId])

    React.useEffect(() => {
        let cancelled = false
        void getTranslationStatus()
            .then((status) => {
                if (!cancelled) setTranslationStatus(status)
            })
            .catch((error: unknown) => {
                if (cancelled) return
                setTranslationStatus({
                    enabled: false,
                    ready: false,
                    provider: "",
                    model_name: "",
                    reason:
                        error instanceof Error
                            ? error.message
                            : "无法读取翻译引擎状态。",
                })
            })
        return () => {
            cancelled = true
        }
    }, [itemId])

    React.useEffect(() => {
        if (!itemId) {
            setItemError("无效的阅读项编号。")
            setItemLoading(false)
            return
        }
        let cancelled = false
        setItemLoading(true)
        setItemError(null)
        void getReaderItem(itemId)
            .then((response) => {
                if (cancelled) return
                setItem(response)
            })
            .catch((error: unknown) => {
                if (!cancelled) {
                    setItemError(
                        error instanceof Error
                            ? error.message
                            : "加载阅读项失败。",
                    )
                }
            })
            .finally(() => {
                if (!cancelled) setItemLoading(false)
            })
        return () => {
            cancelled = true
        }
    }, [itemId, reloadToken])

    React.useEffect(() => {
        if (!itemId || !itemParsing) {
            return
        }
        let cancelled = false
        const timer = window.setInterval(() => {
            void getReaderItem(itemId)
                .then((next) => {
                    if (!cancelled) setItem(next)
                })
                .catch(() => undefined)
        }, 1500)
        return () => {
            cancelled = true
            window.clearInterval(timer)
        }
    }, [itemId, itemParsing])

    React.useEffect(() => {
        if (!itemId || !itemReady) {
            return
        }
        let cancelled = false
        setContentLoading(true)
        setContentError(null)
        void getReadingProgress(itemId)
            .then(async (progress) => {
                if (cancelled) return
                const prefs = progress.view_prefs ?? {}
                const storedMode: ReaderViewMode = isReaderViewMode(prefs.mode)
                    ? prefs.mode
                    : "original"
                const storedLang = prefs.target_lang === "en" ? "en" : "zh-CN"
                const storedStyle: TranslationStyle = isTranslationStyle(
                    prefs.style,
                )
                    ? prefs.style
                    : itemFormat.toLowerCase() === "pdf"
                      ? "academic"
                      : "standard"
                const tocResponse = await getReaderToc(
                    itemId,
                    storedMode !== "original"
                        ? { targetLang: storedLang, style: storedStyle }
                        : undefined,
                )
                if (cancelled) return
                tocParamKeyRef.current =
                    storedMode !== "original"
                        ? `t:${storedLang}:${storedStyle}`
                        : "o"
                const nextFlat = flattenChapters(tocResponse.chapters ?? [])
                setToc(tocResponse.chapters ?? [])
                setFlatChapters(nextFlat)
                setStale(Boolean(tocResponse.stale))
                setLatestRevisionId(tocResponse.latest_revision_id ?? null)
                setBookmarks(progress.bookmarks ?? [])
                viewPrefsRef.current = prefs
                const storedFont = prefs.font_size
                if (
                    storedFont === "S" ||
                    storedFont === "M" ||
                    storedFont === "L"
                ) {
                    setFontSize(storedFont)
                }
                const narrowViewport =
                    typeof window !== "undefined" && window.innerWidth < 768
                setViewMode(
                    storedMode === "side-by-side" && narrowViewport
                        ? "interleaved"
                        : storedMode,
                )
                setTargetLang(storedLang)
                setTranslationStyle(storedStyle)
                const validIds = new Set(nextFlat.map((chapter) => chapter.id))
                const readableIds = new Set(
                    nextFlat
                        .filter((chapter) => chapter.block_count > 0)
                        .map((chapter) => chapter.id),
                )
                const firstReadableId =
                    nextFlat.find((chapter) => chapter.block_count > 0)?.id ??
                    nextFlat[0]?.id ??
                    null
                const progressChapterId =
                    progress.last_chapter_id !== null &&
                    progress.last_chapter_id !== undefined &&
                    validIds.has(progress.last_chapter_id) &&
                    (readableIds.size === 0 ||
                        readableIds.has(progress.last_chapter_id))
                        ? progress.last_chapter_id
                        : null
                const desiredChapterId =
                    initialChapterId !== null && validIds.has(initialChapterId)
                        ? initialChapterId
                        : (progressChapterId ?? firstReadableId)

                let pendingBlockId: number | null = null
                let highlight = false
                let scrollToTop = true
                if (
                    desiredChapterId !== null &&
                    initialChapterId === desiredChapterId &&
                    initialBlockId !== null
                ) {
                    pendingBlockId = initialBlockId
                    highlight = true
                    scrollToTop = false
                } else if (
                    desiredChapterId !== null &&
                    initialChapterId === null &&
                    progress.last_chapter_id === desiredChapterId &&
                    progress.last_block_id !== null &&
                    progress.last_block_id !== undefined
                ) {
                    pendingBlockId = progress.last_block_id
                    highlight = false
                    scrollToTop = false
                }
                pendingLocateRef.current =
                    desiredChapterId !== null
                        ? {
                              blockId: pendingBlockId,
                              highlight,
                              scrollToTop,
                          }
                        : null
                setCurrentChapterId(desiredChapterId)
            })
            .catch((error: unknown) => {
                if (!cancelled) {
                    setContentError(
                        error instanceof Error
                            ? error.message
                            : "加载目录与阅读进度失败。",
                    )
                }
            })
            .finally(() => {
                if (!cancelled) setContentLoading(false)
            })
        return () => {
            cancelled = true
        }
    }, [
        contentReloadToken,
        initialBlockId,
        initialChapterId,
        itemFormat,
        itemId,
        itemReady,
    ])

    React.useEffect(() => {
        if (!itemId || currentChapterId === null || !itemReady) {
            return
        }
        let cancelled = false
        setBlockLoading(true)
        setBlockError(null)
        setBlocks([])
        setActiveBlockId(null)
        setHighlightBlockId(null)
        if (highlightTimerRef.current !== null) {
            window.clearTimeout(highlightTimerRef.current)
            highlightTimerRef.current = null
        }
        void getReaderChapterBlocks(
            itemId,
            currentChapterId,
            translationQueryKey === "original"
                ? undefined
                : { targetLang, style: translationStyle },
        )
            .then((response) => {
                if (cancelled) return
                const nextBlocks = response.blocks ?? []
                setBlocks(nextBlocks)
                setPrevChapterId(response.prev_chapter_id ?? null)
                setNextChapterId(response.next_chapter_id ?? null)
                setPrevChapterTitle(response.prev_chapter_title ?? null)
                setNextChapterTitle(response.next_chapter_title ?? null)

                const pending = pendingLocateRef.current
                pendingLocateRef.current = null
                const requestedId = pending?.blockId ?? null
                const requestedExists =
                    requestedId !== null &&
                    nextBlocks.some((block) => block.id === requestedId)
                const targetBlockId = requestedExists
                    ? requestedId
                    : (nextBlocks[0]?.id ?? null)
                setActiveBlockId(targetBlockId)
                const shouldHighlight = Boolean(
                    requestedExists && pending?.highlight,
                )
                const shouldScrollToBlock = Boolean(
                    requestedExists && pending && !pending.scrollToTop,
                )
                window.setTimeout(() => {
                    if (cancelled) return
                    const root = scrollRef.current
                    if (!root) return
                    if (shouldScrollToBlock && targetBlockId !== null) {
                        const element = document.getElementById(
                            `block-${targetBlockId}`,
                        )
                        element?.scrollIntoView({
                            behavior: shouldHighlight ? "smooth" : "auto",
                            block: "center",
                        })
                    } else {
                        root.scrollTo({ top: 0, behavior: "auto" })
                    }
                    if (shouldHighlight && targetBlockId !== null) {
                        setHighlightBlockId(targetBlockId)
                        highlightTimerRef.current = window.setTimeout(() => {
                            setHighlightBlockId(null)
                            highlightTimerRef.current = null
                        }, 3000)
                    }
                }, 80)
            })
            .catch((error: unknown) => {
                if (!cancelled) {
                    setBlockError(
                        error instanceof Error
                            ? error.message
                            : "加载章节正文失败。",
                    )
                }
            })
            .finally(() => {
                if (!cancelled) setBlockLoading(false)
            })
        return () => {
            cancelled = true
        }
    }, [
        blockReloadToken,
        currentChapterId,
        itemId,
        itemReady,
        targetLang,
        translationQueryKey,
        translationStyle,
    ])

    const refreshTocForTranslation = React.useCallback(async () => {
        if (!itemId || !itemReady || !translationReady) {
            return
        }
        try {
            const response = await getReaderToc(itemId, {
                targetLang,
                style: translationStyle,
            })
            const nextChapters = response.chapters ?? []
            setToc(nextChapters)
            setFlatChapters(flattenChapters(nextChapters))
            setStale(Boolean(response.stale))
            setLatestRevisionId(response.latest_revision_id ?? null)
            tocParamKeyRef.current = `t:${targetLang}:${translationStyle}`
        } catch (error: unknown) {
            console.error("Failed to refresh translated TOC", error)
        }
    }, [
        itemId,
        itemReady,
        targetLang,
        translationReady,
        translationStyle,
    ])

    // Re-fetch TOC progress dots whenever the effective language/style changes
    // or the reader moves from original into a bilingual mode.
    React.useEffect(() => {
        if (!itemId || !itemReady || contentLoading) {
            return
        }
        const key =
            effectiveMode === "original"
                ? "o"
                : `t:${targetLang}:${translationStyle}`
        if (tocParamKeyRef.current === key) return
        tocParamKeyRef.current = key
        let cancelled = false
        void getReaderToc(
            itemId,
            key === "o"
                ? undefined
                : { targetLang, style: translationStyle },
        )
            .then((response) => {
                if (cancelled) return
                const nextChapters = response.chapters ?? []
                setToc(nextChapters)
                setFlatChapters(flattenChapters(nextChapters))
                setStale(Boolean(response.stale))
                setLatestRevisionId(response.latest_revision_id ?? null)
            })
            .catch((error: unknown) => {
                console.error("Failed to refresh reader TOC", error)
            })
        return () => {
            cancelled = true
        }
    }, [
        contentLoading,
        effectiveMode,
        itemId,
        itemReady,
        targetLang,
        translationStyle,
    ])

    React.useEffect(() => {
        const root = scrollRef.current
        if (
            !root ||
            blocks.length === 0 ||
            blockLoading ||
            typeof IntersectionObserver === "undefined"
        ) {
            return
        }
        const visible = new Map<number, IntersectionObserverEntry>()
        const observer = new IntersectionObserver(
            (entries) => {
                for (const entry of entries) {
                    const blockId = Number(
                        (entry.target as HTMLElement).dataset.blockId,
                    )
                    if (!blockId) continue
                    if (entry.isIntersecting) {
                        visible.set(blockId, entry)
                    } else {
                        visible.delete(blockId)
                    }
                }
                if (visible.size === 0) return
                const topmost = Array.from(visible.values()).sort(
                    (left, right) =>
                        left.boundingClientRect.top -
                        right.boundingClientRect.top,
                )[0]
                const topId = Number(
                    (topmost.target as HTMLElement).dataset.blockId,
                )
                if (topId) setActiveBlockId(topId)
            },
            {
                root,
                rootMargin: "-6% 0px -58% 0px",
                threshold: [0, 0.1, 0.4, 0.75, 1],
            },
        )
        root.querySelectorAll<HTMLElement>("[data-block-id]").forEach((node) => {
            observer.observe(node)
        })
        return () => observer.disconnect()
    }, [blockLoading, blocks])

    const currentChapter = React.useMemo(
        () =>
            flatChapters.find((chapter) => chapter.id === currentChapterId) ??
            null,
        [currentChapterId, flatChapters],
    )
    const currentChapterIndex = React.useMemo(
        () =>
            flatChapters.findIndex((chapter) => chapter.id === currentChapterId),
        [currentChapterId, flatChapters],
    )

    const dismissSyncNotice = React.useCallback(() => {
        setSyncNotice(null)
        if (syncNoticeTimerRef.current !== null) {
            window.clearTimeout(syncNoticeTimerRef.current)
            syncNoticeTimerRef.current = null
        }
    }, [])

    const handleAskAI = React.useCallback(
        (block: ReaderBlockRead, translation?: BlockTranslationRead) => {
            const requestId = ++companionRequestIdRef.current
            setPendingExcerpt(null)
            setPendingAskContext({
                requestId,
                block,
                translation,
                chapterTitle: currentChapter?.title ?? "当前章节",
                locationLabel: blockLocationLabel(block.locator),
            })
            setCompanionTab("ai")
            setCompanionOpen(true)
        },
        [currentChapter],
    )

    const handleExcerptToNote = React.useCallback(
        (block: ReaderBlockRead, translation?: BlockTranslationRead) => {
            const requestId = ++companionRequestIdRef.current
            setPendingAskContext(null)
            setPendingExcerpt({
                requestId,
                block,
                translation,
                chapterTitle: currentChapter?.title ?? "当前章节",
                locationLabel: blockLocationLabel(block.locator),
            })
            setCompanionTab("notes")
            setCompanionOpen(true)
        },
        [currentChapter],
    )

    const handlePendingAskConsumed = React.useCallback(() => {
        setPendingAskContext(null)
    }, [])

    const handlePendingExcerptConsumed = React.useCallback(() => {
        setPendingExcerpt(null)
    }, [])

    const handleSyncRevision = React.useCallback(async () => {
        if (!itemId || !item || item.id !== itemId || syncingRevision) return
        setSyncingRevision(true)
        setSyncError(null)
        dismissSyncNotice()
        try {
            const result = await syncReaderItem(itemId)
            const translationOptions =
                effectiveMode === "original"
                    ? undefined
                    : { targetLang, style: translationStyle }
            const tocResponse = await getReaderToc(
                itemId,
                translationOptions,
            )
            let nextItem: ReaderItem | null = null
            try {
                nextItem = await getReaderItem(itemId)
            } catch (refreshError: unknown) {
                console.error(
                    "Failed to refresh reader item after sync",
                    refreshError,
                )
            }
            let progress: Awaited<
                ReturnType<typeof getReadingProgress>
            > | null = null
            try {
                progress = await getReadingProgress(itemId)
            } catch (progressError: unknown) {
                console.error(
                    "Failed to refresh remapped progress after sync",
                    progressError,
                )
            }

            const nextChapters = tocResponse.chapters ?? []
            const nextFlat = flattenChapters(nextChapters)
            const oldChapterKey =
                flatChapters.find(
                    (chapter) => chapter.id === currentChapterId,
                )?.chapter_key ?? null
            const activeHash =
                blocks.find((block) => block.id === activeBlockId)
                    ?.content_hash ?? null
            const nextCurrent =
                (oldChapterKey
                    ? nextFlat.find(
                          (chapter) => chapter.chapter_key === oldChapterKey,
                      )
                    : undefined) ??
                nextFlat.find(
                    (chapter) => chapter.id === currentChapterId,
                ) ??
                nextFlat.find((chapter) => chapter.block_count > 0) ??
                nextFlat[0] ??
                null
            let blockResponse: Awaited<
                ReturnType<typeof getReaderChapterBlocks>
            > | null = null
            if (nextCurrent) {
                blockResponse = await getReaderChapterBlocks(
                    itemId,
                    nextCurrent.id,
                    translationOptions,
                )
            }
            const nextBlocks = blockResponse?.blocks ?? []
            const mappedBlock =
                (activeHash
                    ? nextBlocks.find(
                          (block) => block.content_hash === activeHash,
                      )
                    : undefined) ??
                nextBlocks[0] ??
                null

            if (nextItem) setItem(nextItem)
            setToc(nextChapters)
            setFlatChapters(nextFlat)
            setStale(Boolean(tocResponse.stale))
            setLatestRevisionId(tocResponse.latest_revision_id ?? null)
            if (progress) {
                setBookmarks(progress.bookmarks ?? [])
                viewPrefsRef.current =
                    progress.view_prefs ?? viewPrefsRef.current
            }
            tocParamKeyRef.current =
                effectiveMode === "original"
                    ? "o"
                    : `t:${targetLang}:${translationStyle}`
            setBlockError(null)
            setBlockLoading(false)
            if (nextCurrent) {
                const chapterChanged = nextCurrent.id !== currentChapterId
                if (chapterChanged) {
                    pendingLocateRef.current = {
                        blockId: mappedBlock?.id ?? null,
                        highlight: Boolean(
                            mappedBlock && activeBlockId !== null,
                        ),
                        scrollToTop: mappedBlock === null,
                    }
                    setCurrentChapterId(nextCurrent.id)
                } else {
                    pendingLocateRef.current = null
                }
                setBlocks(nextBlocks)
                setActiveBlockId(mappedBlock?.id ?? null)
                setPrevChapterId(blockResponse?.prev_chapter_id ?? null)
                setNextChapterId(blockResponse?.next_chapter_id ?? null)
                setPrevChapterTitle(
                    blockResponse?.prev_chapter_title ?? null,
                )
                setNextChapterTitle(
                    blockResponse?.next_chapter_title ?? null,
                )
                if (!chapterChanged && mappedBlock && activeBlockId !== null) {
                    setHighlightBlockId(mappedBlock.id)
                    if (highlightTimerRef.current !== null) {
                        window.clearTimeout(highlightTimerRef.current)
                    }
                    highlightTimerRef.current = window.setTimeout(() => {
                        setHighlightBlockId(null)
                        highlightTimerRef.current = null
                    }, 3000)
                }
            } else {
                pendingLocateRef.current = null
                setCurrentChapterId(null)
                setBlocks([])
                setActiveBlockId(null)
                setPrevChapterId(null)
                setNextChapterId(null)
                setPrevChapterTitle(null)
                setNextChapterTitle(null)
            }

            const notice = result.synced
                ? `同步完成：已自动继承 ${result.inherited_translations} 条译文（含 ${result.preserved_user_edits} 条人工校对）`
                : "源文档已是最新版本，无需重建。"
            setSyncNotice(notice)
            if (syncNoticeTimerRef.current !== null) {
                window.clearTimeout(syncNoticeTimerRef.current)
            }
            syncNoticeTimerRef.current = window.setTimeout(() => {
                setSyncNotice(null)
                syncNoticeTimerRef.current = null
            }, 10000)
        } catch (syncFailure: unknown) {
            setSyncError(
                syncFailure instanceof Error
                    ? syncFailure.message
                    : "同步最新修订失败，请稍后重试。",
            )
        } finally {
            setSyncingRevision(false)
        }
    }, [
        activeBlockId,
        blocks,
        currentChapterId,
        dismissSyncNotice,
        effectiveMode,
        flatChapters,
        item,
        itemId,
        syncingRevision,
        targetLang,
        translationStyle,
    ])

    React.useEffect(() => {
        return () => {
            if (syncNoticeTimerRef.current !== null) {
                window.clearTimeout(syncNoticeTimerRef.current)
                syncNoticeTimerRef.current = null
            }
        }
    }, [])

    const progressPercent = React.useMemo(() => {
        if (
            currentChapterId === null ||
            activeBlockId === null ||
            flatChapters.length === 0 ||
            currentChapterIndex < 0
        ) {
            return 0
        }
        const blockIndex = blocks.findIndex(
            (block) => block.id === activeBlockId,
        )
        const withinChapter = blocks.length
            ? (Math.max(0, blockIndex) + 1) / blocks.length
            : 1
        const percent =
            ((currentChapterIndex + withinChapter) / flatChapters.length) * 100
        return Math.round(Math.min(100, Math.max(0.1, percent)) * 10) / 10
    }, [
        activeBlockId,
        blocks,
        currentChapterId,
        currentChapterIndex,
        flatChapters.length,
    ])

    React.useEffect(() => {
        if (
            !itemId ||
            currentChapterId === null ||
            activeBlockId === null ||
            blockLoading ||
            !blocks.some((block) => block.id === activeBlockId)
        ) {
            return
        }
        let cancelled = false
        setSaveState("pending")
        const timer = window.setTimeout(() => {
            setSaveState("saving")
            void saveReadingProgress(itemId, {
                last_chapter_id: currentChapterId,
                last_block_id: activeBlockId,
                progress_percent: progressPercent,
                view_prefs: {
                    ...viewPrefsRef.current,
                    font_size: fontSize,
                    mode: effectiveMode,
                    target_lang: targetLang,
                    style: translationStyle,
                },
            })
                .then((saved) => {
                    if (cancelled) return
                    viewPrefsRef.current = saved.view_prefs ?? {}
                    setSaveState("saved")
                })
                .catch((error: unknown) => {
                    if (cancelled) return
                    console.error("Failed to save reading progress", error)
                    setSaveState("error")
                })
        }, 1500)
        return () => {
            cancelled = true
            window.clearTimeout(timer)
        }
    }, [
        activeBlockId,
        blockLoading,
        blocks,
        currentChapterId,
        effectiveMode,
        fontSize,
        itemId,
        progressPercent,
        targetLang,
        translationStyle,
    ])

    const scheduleTocStatusRefresh = React.useCallback(() => {
        if (typeof window === "undefined") return
        if (tocRefreshTimerRef.current !== null) {
            window.clearTimeout(tocRefreshTimerRef.current)
        }
        tocRefreshTimerRef.current = window.setTimeout(() => {
            tocRefreshTimerRef.current = null
            void refreshTocForTranslation()
        }, 700)
    }, [refreshTocForTranslation])

    const handleBlockTranslated = React.useCallback(
        (blockId: number, translation: BlockTranslationRead) => {
            setBlocks((previous) =>
                previous.map((block) =>
                    block.id === blockId ? { ...block, translation } : block,
                ),
            )
            scheduleTocStatusRefresh()
        },
        [scheduleTocStatusRefresh],
    )

    const refreshAfterJob = React.useCallback(async () => {
        if (!itemId || currentChapterId === null || !item || item.id !== itemId) {
            return
        }
        try {
            const response = await getReaderChapterBlocks(
                itemId,
                currentChapterId,
                { targetLang, style: translationStyle },
            )
            setBlocks(response.blocks ?? [])
            setPrevChapterId(response.prev_chapter_id ?? null)
            setNextChapterId(response.next_chapter_id ?? null)
            setPrevChapterTitle(response.prev_chapter_title ?? null)
            setNextChapterTitle(response.next_chapter_title ?? null)
        } catch (error: unknown) {
            console.error("Failed to refresh translated chapter", error)
        }
        await refreshTocForTranslation()
    }, [
        currentChapterId,
        item,
        itemId,
        refreshTocForTranslation,
        targetLang,
        translationStyle,
    ])

    React.useEffect(() => {
        return () => {
            if (tocRefreshTimerRef.current !== null) {
                window.clearTimeout(tocRefreshTimerRef.current)
                tocRefreshTimerRef.current = null
            }
        }
    }, [])

    const goToChapter = React.useCallback(
        (chapterId: number | null) => {
            if (chapterId === null || chapterId === currentChapterId) return
            setHighlightBlockId(null)
            pendingLocateRef.current = {
                blockId: null,
                highlight: false,
                scrollToTop: true,
            }
            setCurrentChapterId(chapterId)
            if (typeof window !== "undefined" && window.innerWidth < 1024) {
                setTocOpen(false)
            }
        },
        [currentChapterId],
    )

    const handleViewModeChange = React.useCallback(
        (nextMode: ReaderViewMode) => {
            if (nextMode !== "original" && !translationReady) return
            const narrowViewport =
                typeof window !== "undefined" && window.innerWidth < 768
            setViewMode(
                nextMode === "side-by-side" && narrowViewport
                    ? "interleaved"
                    : nextMode,
            )
        },
        [translationReady],
    )

    const handleTargetLangChange = React.useCallback((nextLang: string) => {
        setTargetLang(nextLang === "en" ? "en" : "zh-CN")
    }, [])

    const handleStyleChange = React.useCallback((nextStyle: TranslationStyle) => {
        setTranslationStyle(nextStyle)
    }, [])

    React.useEffect(() => {
        const handleKeyDown = (event: KeyboardEvent) => {
            const target = event.target as HTMLElement | null
            if (
                target &&
                (target.tagName === "INPUT" ||
                    target.tagName === "TEXTAREA" ||
                    target.isContentEditable)
            ) {
                return
            }
            if (event.key === "ArrowLeft" && prevChapterId !== null) {
                event.preventDefault()
                goToChapter(prevChapterId)
            } else if (event.key === "ArrowRight" && nextChapterId !== null) {
                event.preventDefault()
                goToChapter(nextChapterId)
            }
        }
        window.addEventListener("keydown", handleKeyDown)
        return () => window.removeEventListener("keydown", handleKeyDown)
    }, [goToChapter, nextChapterId, prevChapterId])

    const locateBlockInCurrentChapter = React.useCallback(
        (blockId: number, highlight: boolean) => {
            const element = document.getElementById(`block-${blockId}`)
            if (!element) return
            element.scrollIntoView({ behavior: "smooth", block: "center" })
            setActiveBlockId(blockId)
            if (highlight) {
                setHighlightBlockId(blockId)
                if (highlightTimerRef.current !== null) {
                    window.clearTimeout(highlightTimerRef.current)
                }
                highlightTimerRef.current = window.setTimeout(() => {
                    setHighlightBlockId(null)
                    highlightTimerRef.current = null
                }, 3000)
            }
        },
        [],
    )

    const isCurrentBlockBookmarked =
        activeBlockId !== null &&
        currentChapterId !== null &&
        bookmarks.some(
            (bookmark) =>
                bookmark.chapter_id === currentChapterId &&
                bookmark.block_id === activeBlockId,
        )

    const persistBookmarks = async (nextBookmarks: ReaderBookmark[]) => {
        if (!itemId) return
        const previous = bookmarks
        setBookmarks(nextBookmarks)
        try {
            const saved = await saveReadingProgress(itemId, {
                bookmarks: nextBookmarks,
            })
            setBookmarks(saved.bookmarks ?? nextBookmarks)
        } catch (error) {
            console.error("Failed to save bookmarks", error)
            setBookmarks(previous)
        }
    }

    const handleToggleBookmark = () => {
        if (activeBlockId === null || currentChapterId === null) return
        if (isCurrentBlockBookmarked) {
            void persistBookmarks(
                bookmarks.filter(
                    (bookmark) =>
                        !(
                            bookmark.chapter_id === currentChapterId &&
                            bookmark.block_id === activeBlockId
                        ),
                ),
            )
            return
        }
        const block = blocks.find((candidate) => candidate.id === activeBlockId)
        const label = (block?.source_text ?? "")
            .replace(/\s+/g, " ")
            .trim()
            .slice(0, 100)
        const bookmark: ReaderBookmark = {
            chapter_id: currentChapterId,
            block_id: activeBlockId,
            label: label || `段落 ${activeBlockId}`,
            note: "",
            created_at: new Date().toISOString(),
        }
        void persistBookmarks([...bookmarks, bookmark])
    }

    const handleDeleteBookmark = (target: ReaderBookmark) => {
        const targetKey = `${target.chapter_id}:${target.block_id}:${target.created_at ?? ""}`
        void persistBookmarks(
            bookmarks.filter(
                (bookmark) =>
                    `${bookmark.chapter_id}:${bookmark.block_id}:${bookmark.created_at ?? ""}` !==
                    targetKey,
            ),
        )
    }

    const handleSelectBookmark = (bookmark: ReaderBookmark) => {
        if (bookmark.chapter_id === currentChapterId) {
            locateBlockInCurrentChapter(bookmark.block_id, true)
        } else {
            setHighlightBlockId(null)
            pendingLocateRef.current = {
                blockId: bookmark.block_id,
                highlight: true,
                scrollToTop: false,
            }
            setCurrentChapterId(bookmark.chapter_id)
        }
        if (typeof window !== "undefined" && window.innerWidth < 1024) {
            setTocOpen(false)
        }
    }

    if (itemLoading && !item) {
        return (
            <ReaderStateCard
                icon={<Loader2 className="h-7 w-7 animate-spin text-primary" />}
                title="正在打开阅读器…"
                description="正在读取书目信息与解析状态。"
            />
        )
    }

    if (itemError || !item) {
        return (
            <ReaderStateCard
                tone="error"
                icon={<AlertTriangle className="h-7 w-7" />}
                title="无法打开这份阅读资料"
                description={itemError || "阅读项不存在或无权访问。"}
            >
                <Button
                    type="button"
                    className="gap-2 rounded-full"
                    onClick={() => setReloadToken((value) => value + 1)}
                >
                    <RefreshCw className="h-4 w-4" />
                    重试
                </Button>
                <Link
                    href="/reader"
                    className="inline-flex h-10 items-center gap-2 rounded-full border border-border/70 bg-background px-4 text-sm font-medium text-foreground transition hover:bg-muted/60"
                >
                    <ArrowLeft className="h-4 w-4" />
                    返回书库
                </Link>
            </ReaderStateCard>
        )
    }

    if (item.parse_status !== "ready") {
        const failed = item.parse_status === "failed"
        return (
            <ReaderStateCard
                tone={failed ? "error" : "default"}
                icon={
                    failed ? (
                        <AlertTriangle className="h-7 w-7" />
                    ) : (
                        <Loader2 className="h-7 w-7 animate-spin text-primary" />
                    )
                }
                title={
                    failed
                        ? `《${item.title}》解析失败`
                        : `《${item.title}》正在后台解析`
                }
                description={
                    failed
                        ? item.parse_error ||
                          "没有成功生成章节目录与正文，请返回书库重试。"
                        : "大书正在拆章、保留公式与表格。此页面每 1.5 秒自动刷新，就绪后直接进入阅读。"
                }
            >
                {failed ? (
                    <Button
                        type="button"
                        variant="outline"
                        className="gap-2 rounded-full"
                        onClick={() => setReloadToken((value) => value + 1)}
                    >
                        <RefreshCw className="h-4 w-4" />
                        重新检查状态
                    </Button>
                ) : (
                    <span className="inline-flex items-center gap-2 rounded-full bg-primary/10 px-4 py-2 text-xs font-semibold text-primary">
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        {item.parse_status === "pending"
                            ? "等待解析"
                            : "解析中"}
                    </span>
                )}
                <Link
                    href="/reader"
                    className="inline-flex h-10 items-center gap-2 rounded-full border border-border/70 bg-background px-4 text-sm font-medium text-foreground transition hover:bg-muted/60"
                >
                    <ArrowLeft className="h-4 w-4" />
                    返回书库
                </Link>
            </ReaderStateCard>
        )
    }

    const saveLabel: Record<SaveState, string> = {
        idle: "",
        pending: "稍后自动保存",
        saving: "正在保存进度…",
        saved: "进度已保存",
        error: "进度保存失败，请检查网络",
    }

    return (
        <div className="flex min-h-0 flex-1 overflow-hidden">
            <ReaderTocSidebar
                chapters={toc}
                currentChapterId={currentChapterId}
                bookmarks={bookmarks}
                open={tocOpen}
                onClose={() => setTocOpen(false)}
                onSelectChapter={goToChapter}
                onSelectBookmark={handleSelectBookmark}
                onDeleteBookmark={handleDeleteBookmark}
            />

            <div className="flex min-w-0 flex-1 flex-col">
                <div className="shrink-0 border-b border-border/50 bg-background/45 px-3 py-3 backdrop-blur sm:px-5">
                    <div className="mx-auto flex max-w-[1440px] flex-wrap items-center gap-2 rounded-[1.75rem] border border-border/70 bg-card/90 px-3 py-2 shadow-[0_10px_28px_rgba(44,35,26,0.08)] sm:rounded-full">
                        <Link
                            href="/reader"
                            className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full bg-background/70 px-3 text-xs font-semibold text-muted-foreground transition hover:text-foreground"
                        >
                            <ChevronLeft className="h-3.5 w-3.5" />
                            书库
                        </Link>
                        <div className="min-w-0 flex-1 basis-40">
                            <div className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
                                <span className="truncate font-medium text-foreground/85">
                                    {item.title}
                                </span>
                                {currentChapter && (
                                    <>
                                        <span className="text-border">/</span>
                                        <span className="truncate text-primary/80">
                                            {currentChapter.title}
                                        </span>
                                    </>
                                )}
                            </div>
                            <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                                <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-semibold text-primary">
                                    {sourceBadge(item)}
                                </span>
                                {item.author && (
                                    <span className="max-w-[150px] truncate text-[10px] text-muted-foreground">
                                        {item.author}
                                    </span>
                                )}
                            </div>
                        </div>

                        <div
                            role="group"
                            aria-label="阅读视图模式"
                            className="flex max-w-full items-center gap-0.5 overflow-x-auto rounded-full border border-border/60 bg-background/55 p-1"
                        >
                            {VIEW_MODE_OPTIONS.map((option) => {
                                const disabled =
                                    option.value !== "original" &&
                                    !translationReady
                                return (
                                    <button
                                        key={option.value}
                                        type="button"
                                        onClick={() =>
                                            handleViewModeChange(option.value)
                                        }
                                        disabled={disabled}
                                        aria-pressed={
                                            effectiveMode === option.value
                                        }
                                        title={
                                            disabled
                                                ? "翻译引擎未就绪，当前保持原文模式"
                                                : option.title
                                        }
                                        className={cn(
                                            "shrink-0 whitespace-nowrap rounded-full px-2.5 py-1 text-[11px] font-semibold transition",
                                            effectiveMode === option.value
                                                ? "bg-primary text-primary-foreground shadow-sm"
                                                : disabled
                                                  ? "cursor-not-allowed text-muted-foreground/45"
                                                  : "text-muted-foreground hover:text-foreground",
                                        )}
                                    >
                                        {option.label}
                                    </button>
                                )
                            })}
                        </div>

                        <div className="ml-auto flex flex-wrap items-center justify-end gap-1.5">
                            <button
                                type="button"
                                onClick={() =>
                                    setCompanionOpen((value) => !value)
                                }
                                aria-label={
                                    companionOpen
                                        ? "收起伴读抽屉"
                                        : "展开伴读抽屉"
                                }
                                aria-pressed={companionOpen}
                                title={
                                    companionOpen
                                        ? "收起伴读抽屉"
                                        : "展开伴读：AI 伴读、阅读笔记、术语与任务"
                                }
                                className={cn(
                                    "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-[11px] font-semibold transition",
                                    companionOpen
                                        ? "border-primary/40 bg-primary/15 text-primary"
                                        : "border-border/60 bg-background/55 text-muted-foreground hover:text-foreground",
                                )}
                            >
                                <Sparkles className="h-3.5 w-3.5" />
                                <span className="hidden sm:inline">伴读</span>
                            </button>
                            <TranslationSettingsPopover
                                itemId={item.id}
                                chapterId={currentChapterId}
                                targetLang={targetLang}
                                style={translationStyle}
                                onTargetLangChange={handleTargetLangChange}
                                onStyleChange={handleStyleChange}
                                translationStatus={translationStatus}
                                isPdf={item.format.toLowerCase() === "pdf"}
                                onJobCompleted={() => {
                                    void refreshAfterJob()
                                }}
                                onJobCancelled={() => {
                                    void refreshAfterJob()
                                }}
                            />
                            <div className="flex items-center rounded-full border border-border/60 bg-background/55 p-0.5">
                                {(["S", "M", "L"] as const).map((size) => (
                                    <button
                                        key={size}
                                        type="button"
                                        onClick={() => setFontSize(size)}
                                        aria-pressed={fontSize === size}
                                        title={`字号 ${size}`}
                                        className={cn(
                                            "h-7 min-w-7 rounded-full px-1.5 text-[11px] font-bold transition",
                                            fontSize === size
                                                ? "bg-primary text-primary-foreground shadow-sm"
                                                : "text-muted-foreground hover:text-foreground",
                                        )}
                                    >
                                        {size}
                                    </button>
                                ))}
                            </div>
                            <button
                                type="button"
                                onClick={handleToggleBookmark}
                                disabled={activeBlockId === null}
                                aria-label={
                                    isCurrentBlockBookmarked
                                        ? "取消当前段书签"
                                        : "添加当前段书签"
                                }
                                title={
                                    isCurrentBlockBookmarked
                                        ? "取消当前段书签"
                                        : "添加当前段书签"
                                }
                                className={cn(
                                    "inline-flex h-8 w-8 items-center justify-center rounded-full border transition disabled:cursor-not-allowed disabled:opacity-40",
                                    isCurrentBlockBookmarked
                                        ? "border-primary/40 bg-primary/15 text-primary"
                                        : "border-border/60 bg-background/55 text-muted-foreground hover:text-foreground",
                                )}
                            >
                                {isCurrentBlockBookmarked ? (
                                    <BookmarkCheck className="h-4 w-4" />
                                ) : (
                                    <Bookmark className="h-4 w-4" />
                                )}
                            </button>
                            <button
                                type="button"
                                onClick={() => setTocOpen((value) => !value)}
                                aria-label={tocOpen ? "收起目录" : "展开目录"}
                                aria-pressed={tocOpen}
                                title={tocOpen ? "收起目录" : "展开目录"}
                                className="inline-flex h-8 w-8 items-center justify-center rounded-full border border-border/60 bg-background/55 text-muted-foreground transition hover:text-foreground"
                            >
                                {tocOpen ? (
                                    <PanelLeftClose className="h-4 w-4" />
                                ) : (
                                    <PanelLeftOpen className="h-4 w-4" />
                                )}
                            </button>
                            <button
                                type="button"
                                onClick={() =>
                                    onFocusModeChange(!focusMode)
                                }
                                aria-label={
                                    focusMode ? "退出专注模式" : "进入专注模式"
                                }
                                aria-pressed={focusMode}
                                title={
                                    focusMode
                                        ? "退出专注模式"
                                        : "专注模式：隐藏顶栏"
                                }
                                className={cn(
                                    "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-[11px] font-semibold transition",
                                    focusMode
                                        ? "border-primary/40 bg-primary/15 text-primary"
                                        : "border-border/60 bg-background/55 text-muted-foreground hover:text-foreground",
                                )}
                            >
                                {focusMode ? (
                                    <Minimize2 className="h-3.5 w-3.5" />
                                ) : (
                                    <Maximize2 className="h-3.5 w-3.5" />
                                )}
                                <span className="hidden sm:inline">
                                    {focusMode ? "退出专注" : "专注"}
                                </span>
                            </button>
                        </div>
                    </div>
                </div>

                {(stale || syncError) && (
                    <div className="shrink-0 border-b border-amber-400/60 bg-amber-50 px-3 py-2.5 text-amber-900 dark:bg-amber-500/10 dark:text-amber-100 sm:px-5">
                        {stale && (
                            <div className="mx-auto flex max-w-[1440px] flex-wrap items-center gap-2 sm:gap-3">
                                <AlertTriangle className="h-4 w-4 shrink-0 text-amber-700 dark:text-amber-300" />
                                <p className="min-w-[220px] flex-1 text-xs font-medium leading-5">
                                    检测到 ZenKB 源文档已发布新修订版本，可同步最新正文（未修改段落的译文与人工校对将自动保留）
                                </p>
                                <button
                                    type="button"
                                    onClick={() => void handleSyncRevision()}
                                    disabled={syncingRevision}
                                    title={
                                        latestRevisionId
                                            ? `最新修订：${latestRevisionId}`
                                            : undefined
                                    }
                                    className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border border-amber-500/40 bg-background/75 px-3.5 text-[11px] font-semibold text-amber-900 shadow-sm transition hover:bg-background disabled:cursor-not-allowed disabled:opacity-60 dark:text-amber-100"
                                >
                                    {syncingRevision ? (
                                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                    ) : (
                                        <RefreshCw className="h-3.5 w-3.5" />
                                    )}
                                    {syncingRevision
                                        ? "正在同步…"
                                        : "同步最新修订"}
                                </button>
                            </div>
                        )}
                        {syncError && (
                            <p
                                className={cn(
                                    "mx-auto max-w-[1440px] text-[11px] font-medium text-destructive",
                                    stale && "mt-1.5",
                                )}
                            >
                                {syncError}
                            </p>
                        )}
                    </div>
                )}

                {syncNotice && (
                    <div className="shrink-0 border-b border-emerald-500/30 bg-emerald-50 px-3 py-2.5 text-emerald-800 dark:bg-emerald-500/10 dark:text-emerald-200 sm:px-5">
                        <div className="mx-auto flex max-w-[1440px] items-center gap-2">
                            <Check className="h-4 w-4 shrink-0" />
                            <p className="min-w-0 flex-1 text-xs font-medium leading-5">
                                {syncNotice}
                            </p>
                            <button
                                type="button"
                                onClick={dismissSyncNotice}
                                aria-label="关闭同步提示"
                                className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full transition hover:bg-emerald-500/10"
                            >
                                <X className="h-3.5 w-3.5" />
                            </button>
                        </div>
                    </div>
                )}

                <div
                    ref={scrollRef}
                    className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden px-3 py-5 sm:px-6 sm:py-7 lg:px-8"
                >
                    {contentLoading ? (
                        <ReaderInlineLoading label="正在展开目录与上次进度…" />
                    ) : contentError ? (
                        <ReaderInlineError
                            message={contentError}
                            onRetry={() =>
                                setContentReloadToken((value) => value + 1)
                            }
                        />
                    ) : currentChapterId === null ? (
                        <ReaderInlineEmpty message="这本书还没有可阅读的章节。" />
                    ) : blockLoading ? (
                        <ReaderInlineLoading label="正在载入本章正文…" />
                    ) : blockError ? (
                        <ReaderInlineError
                            message={blockError}
                            onRetry={() =>
                                setBlockReloadToken((value) => value + 1)
                            }
                        />
                    ) : blocks.length === 0 ? (
                        <div className="mx-auto max-w-3xl">
                            <ReaderInlineEmpty message="本章暂时没有正文内容。" />
                            {(prevChapterId !== null ||
                                nextChapterId !== null) && (
                                <ReaderChapterNavigation
                                    prevChapterId={prevChapterId}
                                    nextChapterId={nextChapterId}
                                    prevChapterTitle={prevChapterTitle}
                                    nextChapterTitle={nextChapterTitle}
                                    onNavigate={goToChapter}
                                />
                            )}
                        </div>
                    ) : (
                        <article
                            className={cn(
                                "reader-paper mx-auto w-full rounded-[2rem] border border-border/65 px-5 py-8 shadow-[0_18px_52px_rgba(54,42,30,0.09)] sm:px-10 sm:py-11 lg:px-14 lg:py-14",
                                effectiveMode === "side-by-side"
                                    ? "max-w-6xl"
                                    : effectiveMode === "interleaved"
                                      ? "max-w-4xl"
                                      : "max-w-3xl",
                            )}
                        >
                            <header className="mb-9 border-b border-border/60 pb-6">
                                <p className="flex flex-wrap items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.18em] text-primary/75">
                                    <BookOpen className="h-3.5 w-3.5" />
                                    {currentChapterIndex >= 0
                                        ? `第 ${currentChapterIndex + 1} / ${flatChapters.length} 章`
                                        : "章节正文"}
                                    {currentChapter?.level && (
                                        <span className="rounded-full border border-border/60 px-2 py-0.5 tracking-normal text-muted-foreground">
                                            {currentChapter.level === 1
                                                ? "章"
                                                : currentChapter.level === 2
                                                  ? "节"
                                                  : "小节"}
                                        </span>
                                    )}
                                </p>
                                <h1 className="mt-3 font-display text-3xl font-semibold leading-tight tracking-tight text-foreground sm:text-[2.15rem]">
                                    {currentChapter?.title ?? "章节正文"}
                                </h1>
                            </header>

                            <BilingualCanvas
                                itemId={item.id}
                                chapterId={currentChapterId}
                                blocks={blocks}
                                mode={effectiveMode}
                                translationReady={translationReady}
                                targetLang={targetLang}
                                style={translationStyle}
                                fontClassName={FONT_CLASSES[fontSize]}
                                highlightBlockId={highlightBlockId}
                                scrollContainerRef={scrollRef}
                                prevChapterId={prevChapterId}
                                nextChapterId={nextChapterId}
                                prevChapterTitle={prevChapterTitle}
                                nextChapterTitle={nextChapterTitle}
                                onNavigate={goToChapter}
                                onBlockTranslated={handleBlockTranslated}
                                onAskAI={handleAskAI}
                                onExcerptToNote={handleExcerptToNote}
                            />

                            <div className="mt-5 flex min-h-5 items-center justify-center gap-1.5 text-[11px] text-muted-foreground">
                                {saveState !== "idle" && (
                                    <>
                                        {saveState === "saved" && (
                                            <Check className="h-3.5 w-3.5 text-primary" />
                                        )}
                                        {saveState === "error" && (
                                            <AlertTriangle className="h-3.5 w-3.5 text-destructive" />
                                        )}
                                        {(saveState === "saving" ||
                                            saveState === "pending") && (
                                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                        )}
                                        <span
                                            className={cn(
                                                saveState === "error" &&
                                                    "text-destructive",
                                            )}
                                        >
                                            {saveLabel[saveState]}
                                        </span>
                                        <span className="text-border">·</span>
                                    </>
                                )}
                                <span>
                                    阅读进度 {Math.round(progressPercent)}%
                                </span>
                            </div>
                        </article>
                    )}
                </div>
            </div>

            <ReaderCompanionDrawer
                open={companionOpen}
                onClose={() => setCompanionOpen(false)}
                searchSpaceId={item.search_space_id}
                item={item}
                activeTab={companionTab}
                onTabChange={setCompanionTab}
                pendingAsk={pendingAskContext}
                pendingExcerpt={pendingExcerpt}
                onPendingAskConsumed={handlePendingAskConsumed}
                onPendingExcerptConsumed={handlePendingExcerptConsumed}
            />
        </div>
    )
}

function ReaderInlineLoading({ label }: { label: string }) {
    return (
        <div className="mx-auto flex min-h-[50vh] max-w-3xl items-center justify-center gap-2 rounded-[2rem] border border-dashed border-border/70 bg-card/45 px-6 py-14 text-sm text-muted-foreground">
            <Loader2 className="h-5 w-5 animate-spin text-primary" />
            {label}
        </div>
    )
}

function ReaderInlineError({
    message,
    onRetry,
}: {
    message: string
    onRetry: () => void
}) {
    return (
        <div className="mx-auto flex min-h-[40vh] max-w-3xl flex-col items-center justify-center rounded-[2rem] border border-destructive/25 bg-destructive/[0.035] px-6 py-12 text-center">
            <AlertTriangle className="h-7 w-7 text-destructive" />
            <p className="mt-3 max-w-lg text-sm leading-6 text-foreground/85">
                {message}
            </p>
            <Button
                type="button"
                variant="outline"
                className="mt-4 gap-2 rounded-full bg-background/70"
                onClick={onRetry}
            >
                <RefreshCw className="h-4 w-4" />
                重试
            </Button>
        </div>
    )
}

function ReaderInlineEmpty({ message }: { message: string }) {
    return (
        <div className="mx-auto flex min-h-[32vh] max-w-3xl items-center justify-center rounded-[2rem] border border-dashed border-border/70 bg-card/45 px-6 py-12 text-center text-sm text-muted-foreground">
            {message}
        </div>
    )
}

function ReaderStateCard({
    icon,
    title,
    description,
    tone = "default",
    children,
}: {
    icon: React.ReactNode
    title: string
    description: string
    tone?: "default" | "error"
    children?: React.ReactNode
}) {
    return (
        <div className="flex min-h-0 flex-1 items-center justify-center overflow-y-auto px-4 py-8">
            <div
                className={cn(
                    "w-full max-w-xl rounded-[2.5rem] border bg-card/85 p-8 text-center shadow-[0_24px_70px_rgba(54,42,30,0.12)] backdrop-blur sm:p-10",
                    tone === "error"
                        ? "border-destructive/25"
                        : "border-border/70",
                )}
            >
                <div
                    className={cn(
                        "mx-auto flex h-16 w-16 items-center justify-center rounded-2xl",
                        tone === "error"
                            ? "bg-destructive/10 text-destructive"
                            : "bg-primary/10 text-primary",
                    )}
                >
                    {icon}
                </div>
                <h2 className="mt-5 font-display text-2xl text-foreground">
                    {title}
                </h2>
                <p className="mx-auto mt-3 max-w-md whitespace-pre-wrap break-words text-sm leading-7 text-muted-foreground">
                    {description}
                </p>
                {children && (
                    <div className="mt-6 flex flex-wrap items-center justify-center gap-2">
                        {children}
                    </div>
                )}
            </div>
        </div>
    )
}

export function readerQueryParams(search: string): {
    chapterId: number | null
    blockId: number | null
} {
    const params = new URLSearchParams(search)
    return {
        chapterId: parsePositiveInt(params.get("chapter")),
        blockId: parsePositiveInt(params.get("block")),
    }
}

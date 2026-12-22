"use client"

import * as React from "react"
import Link from "next/link"
import { useRouter, useSearchParams } from "next/navigation"
import {
    AlertTriangle,
    ArrowLeft,
    BookOpen,
    Loader2,
    RefreshCw,
} from "lucide-react"
import { AppShell } from "@/components/app-shell"
import { Button } from "@/components/ui/button"
import {
    getReaderItem,
    openReaderItem,
    type ReaderOpenResponse,
} from "@/lib/api"

interface OpenPageState {
    phase: "loading" | "waiting" | "error"
    itemId?: number
    parseStatus?: string
    parseError?: string | null
    title?: string
    initialChapterId?: number | null
    initialBlockId?: number | null
    error?: string
}

function readerTarget(response: ReaderOpenResponse): string {
    const params = new URLSearchParams()
    if (response.initial_chapter_id) {
        params.set("chapter", String(response.initial_chapter_id))
    }
    if (response.initial_block_id) {
        params.set("block", String(response.initial_block_id))
    }
    const query = params.toString()
    return `/reader/${response.item_id}${query ? `?${query}` : ""}`
}

function ReaderOpenFallback() {
    return (
        <main className="app-shell flex h-screen w-full items-center justify-center">
            <div className="flex items-center gap-2 rounded-full border border-border/70 bg-card/80 px-5 py-3 text-sm text-muted-foreground shadow-sm">
                <Loader2 className="h-4 w-4 animate-spin text-primary" />
                正在前往阅读器…
            </div>
        </main>
    )
}

export default function ReaderOpenPage() {
    return (
        <React.Suspense fallback={<ReaderOpenFallback />}>
            <ReaderOpenRoute />
        </React.Suspense>
    )
}

function ReaderOpenRoute() {
    const searchParams = useSearchParams()
    const source = searchParams.get("source") ?? ""
    const docId = searchParams.get("doc_id") ?? ""
    const rev = searchParams.get("rev") ?? ""
    const pageRaw = searchParams.get("page") ?? ""
    const lineRaw = searchParams.get("line") ?? ""
    const quoteRaw = searchParams.get("quote") ?? ""
    const chunkId =
        searchParams.get("chunk_id") ?? searchParams.get("chunk") ?? ""

    return (
        <AppShell>
            {({ activeSpaceId }) => (
                <ReaderOpenFlow
                    activeSpaceId={activeSpaceId}
                    source={source}
                    docId={docId}
                    rev={rev}
                    pageRaw={pageRaw}
                    lineRaw={lineRaw}
                    quoteRaw={quoteRaw}
                    chunkId={chunkId}
                />
            )}
        </AppShell>
    )
}

function ReaderOpenFlow({
    activeSpaceId,
    source,
    docId,
    rev,
    pageRaw,
    lineRaw,
    quoteRaw,
    chunkId,
}: {
    activeSpaceId: number | null
    source: string
    docId: string
    rev: string
    pageRaw: string
    lineRaw: string
    quoteRaw: string
    chunkId: string
}) {
    const router = useRouter()
    const [retryToken, setRetryToken] = React.useState(0)
    const [state, setState] = React.useState<OpenPageState>({
        phase: "loading",
    })

    React.useEffect(() => {
        if (!activeSpaceId) return
        if (!docId || (source !== "local" && source !== "zenkb")) {
            setState({
                phase: "error",
                error: "缺少阅读来源或资料编号，请返回书库重新选择。",
            })
            return
        }
        let cancelled = false
        setState({ phase: "loading" })
        const parsedPage =
            /^\d+$/.test(pageRaw) && Number(pageRaw) > 0
                ? Number(pageRaw)
                : undefined
        const parsedLine =
            /^\d+$/.test(lineRaw) && Number(lineRaw) > 0
                ? Number(lineRaw)
                : undefined
        const quote = quoteRaw.trim().slice(0, 240)
        void openReaderItem({
            search_space_id: activeSpaceId,
            source_type: source,
            source_id: docId,
            revision_id: rev || undefined,
            page: parsedPage,
            start_line: parsedLine,
            chunk_id: chunkId || undefined,
            quote: quote || undefined,
        })
            .then((response) => {
                if (cancelled) return
                if (response.parse_status === "ready") {
                    router.replace(readerTarget(response))
                    return
                }
                if (
                    response.parse_status === "parsing" ||
                    response.parse_status === "pending"
                ) {
                    setState({
                        phase: "waiting",
                        itemId: response.item_id,
                        parseStatus: response.parse_status,
                        initialChapterId: response.initial_chapter_id,
                        initialBlockId: response.initial_block_id,
                    })
                    return
                }
                setState({
                    phase: "error",
                    itemId: response.item_id,
                    parseStatus: response.parse_status,
                    error:
                        response.parse_error ||
                        "解析没有成功完成，请重试或返回书库。",
                })
            })
            .catch((error: unknown) => {
                if (cancelled) return
                setState({
                    phase: "error",
                    error:
                        error instanceof Error
                            ? error.message
                            : "无法打开阅读器，请稍后重试。",
                })
            })
        return () => {
            cancelled = true
        }
    }, [
        activeSpaceId,
        chunkId,
        docId,
        lineRaw,
        pageRaw,
        quoteRaw,
        retryToken,
        rev,
        router,
        source,
    ])

    React.useEffect(() => {
        if (state.phase !== "waiting" || !state.itemId) return
        let cancelled = false
        let resolving = false
        const itemId = state.itemId
        const parsedPage =
            /^\d+$/.test(pageRaw) && Number(pageRaw) > 0
                ? Number(pageRaw)
                : undefined
        const parsedLine =
            /^\d+$/.test(lineRaw) && Number(lineRaw) > 0
                ? Number(lineRaw)
                : undefined
        const quote = quoteRaw.trim().slice(0, 240)
        const hasPositionHints = Boolean(
            parsedPage !== undefined ||
                parsedLine !== undefined ||
                chunkId ||
                quote,
        )

        const poll = async () => {
            if (resolving) return
            try {
                const item = await getReaderItem(itemId)
                if (cancelled) return
                if (item.parse_status === "ready") {
                    resolving = true
                    let resolvedChapterId = state.initialChapterId
                    let resolvedBlockId = state.initialBlockId
                    if (
                        hasPositionHints &&
                        resolvedChapterId == null &&
                        resolvedBlockId == null &&
                        activeSpaceId &&
                        (source === "local" || source === "zenkb") &&
                        docId
                    ) {
                        try {
                            const located = await openReaderItem({
                                search_space_id: activeSpaceId,
                                source_type: source,
                                source_id: docId,
                                revision_id: rev || undefined,
                                page: parsedPage,
                                start_line: parsedLine,
                                chunk_id: chunkId || undefined,
                                quote: quote || undefined,
                            })
                            if (cancelled) return
                            resolvedChapterId = located.initial_chapter_id
                            resolvedBlockId = located.initial_block_id
                        } catch {
                            // Fall back to opening the ready item without location.
                        }
                    }
                    router.replace(
                        readerTarget({
                            item_id: itemId,
                            parse_status: "ready",
                            initial_chapter_id: resolvedChapterId,
                            initial_block_id: resolvedBlockId,
                        }),
                    )
                    return
                }
                if (item.parse_status === "failed") {
                    setState((previous) => ({
                        ...previous,
                        phase: "error",
                        parseStatus: "failed",
                        parseError: item.parse_error,
                        title: item.title,
                        error:
                            item.parse_error ||
                            "解析失败，请重试或返回书库。",
                    }))
                    return
                }
                setState((previous) => ({
                    ...previous,
                    parseStatus: item.parse_status,
                    title: item.title,
                    parseError: item.parse_error,
                }))
            } catch {
                // A transient polling failure should not lose the wait card.
            }
        }

        void poll()
        const timer = window.setInterval(() => void poll(), 1500)
        return () => {
            cancelled = true
            window.clearInterval(timer)
        }
    }, [
        activeSpaceId,
        chunkId,
        docId,
        lineRaw,
        pageRaw,
        quoteRaw,
        rev,
        router,
        source,
        state.initialBlockId,
        state.initialChapterId,
        state.itemId,
        state.phase,
    ])

    return (
        <div className="flex min-h-0 flex-1 items-center justify-center overflow-y-auto px-4 py-8">
            <div className="relative w-full max-w-xl overflow-hidden rounded-[2.5rem] border border-border/70 bg-card/85 p-7 shadow-[0_24px_70px_rgba(54,42,30,0.14)] backdrop-blur sm:p-9">
                <div className="pointer-events-none absolute -right-16 -top-16 h-48 w-48 rounded-full bg-accent/35 blur-2xl" />
                <div className="pointer-events-none absolute -bottom-20 -left-16 h-48 w-48 rounded-full bg-primary/10 blur-2xl" />
                <div className="relative">
                    <div className="flex items-center justify-between gap-3">
                        <p className="text-xs font-semibold uppercase tracking-[0.22em] text-primary/80">
                            Reader · Opening
                        </p>
                        <span className="rounded-full border border-border/70 bg-background/60 px-3 py-1 text-[11px] font-medium text-muted-foreground">
                            {source === "zenkb" ? "ZenKB" : "本地资料"}
                        </span>
                    </div>

                    {state.phase === "loading" && (
                        <div className="flex flex-col items-center py-10 text-center">
                            <div className="relative flex h-20 w-20 items-center justify-center rounded-[1.75rem] bg-primary/10 text-primary">
                                <BookOpen className="h-8 w-8" />
                                <span className="absolute -inset-2 animate-pulse rounded-[2rem] border border-primary/20" />
                            </div>
                            <h2 className="mt-6 font-display text-2xl text-foreground">
                                {activeSpaceId
                                    ? "正在准备你的阅读…"
                                    : "正在载入当前知识空间…"}
                            </h2>
                            <p className="mt-2 max-w-sm text-sm leading-6 text-muted-foreground">
                                正在校验资料作用域并查找目录。首次打开 ZenKB
                                或本地历史文档时，会按需还原全文并拆章。
                            </p>
                            <span className="mt-5 inline-flex items-center gap-2 rounded-full bg-background/70 px-4 py-2 text-xs font-medium text-muted-foreground">
                                <Loader2 className="h-4 w-4 animate-spin text-primary" />
                                整理章节目录与段落中
                            </span>
                        </div>
                    )}

                    {state.phase === "waiting" && (
                        <div className="py-7">
                            <div className="flex items-center gap-4">
                                <div className="flex h-16 w-16 shrink-0 items-center justify-center rounded-2xl bg-accent/60 text-accent-foreground">
                                    <BookOpen className="h-7 w-7" />
                                </div>
                                <div className="min-w-0">
                                    <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                                        {state.parseStatus === "pending"
                                            ? "等待解析"
                                            : "正在解析大书"}
                                    </p>
                                    <h2 className="mt-1 break-words font-display text-2xl text-foreground">
                                        {state.title || "你的书正在排章中"}
                                    </h2>
                                </div>
                            </div>
                            <p className="mt-5 text-sm leading-7 text-muted-foreground">
                                大文件正在后台用专门的解析引擎拆分章节、保留公式与表格。你可以停留在此页，每
                                1.5 秒自动更新状态，就绪后会直接进入阅读器。
                            </p>
                            <div className="mt-5 h-2 overflow-hidden rounded-full bg-primary/10">
                                <div className="h-full w-1/2 animate-pulse rounded-full bg-gradient-to-r from-primary/50 via-primary to-primary/50" />
                            </div>
                            <div className="mt-3 flex items-center justify-between text-xs text-muted-foreground">
                                <span className="inline-flex items-center gap-1.5">
                                    <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
                                    解析中，请保持此页打开
                                </span>
                                <span>状态会自动刷新</span>
                            </div>
                        </div>
                    )}

                    {state.phase === "error" && (
                        <div className="py-6">
                            <div className="flex flex-col items-center text-center">
                                <div className="flex h-16 w-16 items-center justify-center rounded-2xl bg-destructive/10 text-destructive">
                                    <AlertTriangle className="h-7 w-7" />
                                </div>
                                <h2 className="mt-4 font-display text-2xl text-foreground">
                                    暂时没能打开这份资料
                                </h2>
                                <p className="mt-2 max-w-md break-words text-sm leading-6 text-muted-foreground">
                                    {state.error || "打开失败，请稍后重试。"}
                                </p>
                            </div>
                            <div className="mt-6 flex flex-wrap items-center justify-center gap-2">
                                <Button
                                    type="button"
                                    className="gap-2 rounded-full"
                                    onClick={() =>
                                        setRetryToken((value) => value + 1)
                                    }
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
                            </div>
                        </div>
                    )}
                </div>
            </div>
        </div>
    )
}

"use client"

import { PaidRetry } from "@/components/paid-retry"
import * as React from "react"
import {
    AlertTriangle,
    Check,
    Loader2,
    Plus,
    RefreshCw,
    Trash2,
} from "lucide-react"
import {
    cancelTranslationJob,
    createGlossaryTerm,
    deleteGlossaryTerm,
    getGlossaryTerms,
    getTranslationJobs,
    type GlossaryTermRead,
    type ReaderItem,
    type TranslationJobRead,
} from "@/lib/api"
import { cn } from "@/lib/utils"
import { errorMessage, formatTimestamp, type GlossaryScope } from "./types"

function jobStatusMeta(status: string): {
    label: string
    className: string
} {
    switch (status) {
        case "pending_reconcile":
            return { label: "待核对", className: "text-amber-700" }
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
                className:
                    "border-emerald-500/30 bg-emerald-50 text-emerald-700",
            }
        case "failed":
            return {
                label: "失败",
                className:
                    "border-destructive/30 bg-destructive/5 text-destructive",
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

export interface CompanionTermsTabProps {
    open: boolean
    active: boolean
    searchSpaceId: number
    item: ReaderItem
}

export function CompanionTermsTab({
    open,
    active,
    searchSpaceId,
    item,
}: CompanionTermsTabProps) {
    const [scopeFilter, setScopeFilter] =
        React.useState<GlossaryScope>("book")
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
    const [toast, setToast] = React.useState<string | null>(null)
    const toastTimerRef = React.useRef<number | null>(null)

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

    const loadTerms = React.useCallback(async () => {
        setTermsLoading(true)
        setTermsError(null)
        try {
            setAllTerms(await getGlossaryTerms(searchSpaceId))
        } catch (loadError: unknown) {
            setTermsError(errorMessage(loadError, "读取术语表失败。"))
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
            setJobsError(errorMessage(loadError, "读取后台预翻译任务失败。"))
        } finally {
            setJobsLoading(false)
        }
    }, [item.id])

    React.useEffect(() => {
        if (!open || !active) return
        void loadTerms()
        void loadJobs()
    }, [active, loadJobs, loadTerms, open])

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
        if (!open || !active || !hasActiveJobs) return
        const timer = window.setInterval(() => {
            if (
                typeof document === "undefined" ||
                document.visibilityState === "visible"
            ) {
                void loadJobs()
            }
        }, 3000)
        return () => window.clearInterval(timer)
    }, [active, hasActiveJobs, loadJobs, open])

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
        if (
            job.id === null ||
            job.id === undefined ||
            cancellingJobId !== null
        ) {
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

    const renderJobCard = (job: TranslationJobRead, isCurrent: boolean) => {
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
                    {job.id != null && <PaidRetry task={job}
                        path={`/reader/translate-jobs/${job.id}/retry`} refresh={loadJobs} />}
                    {isCurrent && job.id != null && (
                        <button
                            type="button"
                            onClick={() => void handleCancelJob(job)}
                            disabled={cancellingJobId !== null}
                            className="shrink-0 rounded-full border border-destructive/25 px-2 py-1 text-[10px] font-semibold text-destructive transition hover:bg-destructive/10 disabled:opacity-50"
                        >
                            {cancellingJobId === job.id
                                ? "取消中…"
                                : "取消任务"}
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
                        {job.error_message === "Dispatch confirmation pending"
                            ? "尚未确认投递，请核对任务状态后再操作。"
                            : job.error_message}
                    </p>
                )}
            </div>
        )
    }

    if (!active) return null

    return (
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 py-4">
            {toast && (
                <div className="flex items-center gap-1.5 rounded-2xl border border-emerald-500/25 bg-emerald-50/80 px-3 py-2 text-[11px] font-semibold text-emerald-800">
                    <Check className="h-3.5 w-3.5" />
                    {toast}
                </div>
            )}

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
                                onClick={() => setScopeFilter(value)}
                                aria-pressed={scopeFilter === value}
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
                        onChange={(event) => setTermNotes(event.target.value)}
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
                                        void handleDeleteTerm(term.id)
                                    }
                                    disabled={deletingTermId !== null}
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
    )
}

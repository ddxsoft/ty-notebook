"use client"

import * as React from "react"
import {
    AlertTriangle,
    Check,
    ChevronDown,
    Languages,
    Loader2,
    X,
} from "lucide-react"
import {
    cancelTranslationJob,
    createTranslationJob,
    getTranslationJobs,
    type TranslationJobEstimate,
    type TranslationJobRead,
    type TranslationStatusResponse,
    type TranslationStyle,
} from "@/lib/api"
import { cn } from "@/lib/utils"

const TARGET_LANGUAGES = [
    { value: "zh-CN", label: "中文", short: "中" },
    { value: "en", label: "English", short: "EN" },
]

const TRANSLATION_STYLES: Array<{
    value: TranslationStyle
    label: string
    title: string
}> = [
    { value: "standard", label: "标准", title: "流畅自然，适合书籍与文章通读" },
    { value: "academic", label: "学术", title: "严谨准确，适合论文与公式密集文本" },
    { value: "literal", label: "直译", title: "贴近原句结构，适合精读对照" },
]

const ACTIVE_STATUSES = new Set(["queued", "running", "paused"])

function providerLabel(provider: string): string {
    switch (provider) {
        case "openai_compatible":
            return "OpenAI 兼容 / Ollama"
        case "deepl":
            return "DeepL"
        case "anthropic":
            return "Anthropic"
        default:
            return provider || "翻译引擎"
    }
}

function jobStatusLabel(status: string): string {
    switch (status) {
        case "queued":
            return "排队中"
        case "running":
            return "翻译中"
        case "paused":
            return "已暂停"
        case "completed":
            return "已完成"
        case "failed":
            return "失败"
        case "cancelled":
            return "已取消"
        default:
            return status
    }
}

function progressPercent(job: TranslationJobRead): number {
    const total = Math.max(0, job.total_blocks)
    if (total === 0) return job.status === "completed" ? 100 : 0
    return Math.min(
        100,
        Math.round(
            ((job.completed_blocks + job.failed_blocks) / total) * 100,
        ),
    )
}

export interface TranslationSettingsPopoverProps {
    itemId: number
    chapterId: number | null
    targetLang: string
    style: TranslationStyle
    onTargetLangChange: (value: string) => void
    onStyleChange: (value: TranslationStyle) => void
    translationStatus: TranslationStatusResponse | null
    isPdf?: boolean
    onJobCompleted?: () => void
    onJobCancelled?: () => void
}

export function TranslationSettingsPopover({
    itemId,
    chapterId,
    targetLang,
    style,
    onTargetLangChange,
    onStyleChange,
    translationStatus,
    isPdf = false,
    onJobCompleted,
    onJobCancelled,
}: TranslationSettingsPopoverProps) {
    const [open, setOpen] = React.useState(false)
    const [jobs, setJobs] = React.useState<TranslationJobRead[]>([])
    const [jobsError, setJobsError] = React.useState<string | null>(null)
    const [estimate, setEstimate] =
        React.useState<TranslationJobEstimate | null>(null)
    const [busyAction, setBusyAction] = React.useState<
        "estimate" | "chapter" | "confirm" | null
    >(null)
    const [cancellingJobId, setCancellingJobId] = React.useState<number | null>(
        null,
    )
    const [actionError, setActionError] = React.useState<string | null>(null)

    const rootRef = React.useRef<HTMLDivElement | null>(null)
    const previousActiveIdsRef = React.useRef<Set<number>>(new Set())
    const onJobCompletedRef = React.useRef(onJobCompleted)
    onJobCompletedRef.current = onJobCompleted
    const onJobCancelledRef = React.useRef(onJobCancelled)
    onJobCancelledRef.current = onJobCancelled
    const pollingRef = React.useRef(false)

    const translationEnabled = Boolean(translationStatus?.enabled)
    const ready = Boolean(translationEnabled && translationStatus?.ready)
    const activeJobs = React.useMemo(
        () =>
            jobs.filter(
                (job) =>
                    job.id !== null && ACTIVE_STATUSES.has(job.status),
            ),
        [jobs],
    )
    const activeJob = activeJobs[0] ?? null
    const hasActiveJobs = activeJobs.length > 0

    const refreshJobs = React.useCallback(async () => {
        if (!translationEnabled || pollingRef.current) return
        pollingRef.current = true
        try {
            const next = await getTranslationJobs(itemId)
            const previousActive = previousActiveIdsRef.current
            const nextActive = new Set<number>()
            let completed = false
            let cancelled = false
            for (const job of next) {
                if (job.id === null) continue
                if (ACTIVE_STATUSES.has(job.status)) {
                    nextActive.add(job.id)
                } else if (previousActive.has(job.id)) {
                    if (job.status === "completed") completed = true
                    if (job.status === "cancelled") cancelled = true
                }
            }
            previousActiveIdsRef.current = nextActive
            setJobs(next)
            setJobsError(null)
            if (completed) onJobCompletedRef.current?.()
            if (cancelled) onJobCancelledRef.current?.()
        } catch (error: unknown) {
            setJobsError(
                error instanceof Error
                    ? error.message
                    : "读取预翻译任务失败。",
            )
        } finally {
            pollingRef.current = false
        }
    }, [itemId, translationEnabled])

    React.useEffect(() => {
        previousActiveIdsRef.current = new Set()
        setJobs([])
        setEstimate(null)
        setActionError(null)
        setJobsError(null)
        if (!translationEnabled) return
        void refreshJobs()
    }, [itemId, refreshJobs, translationEnabled])

    React.useEffect(() => {
        if (!translationEnabled || (!open && !hasActiveJobs)) return
        if (open) {
            void refreshJobs()
        }
        const timer = window.setInterval(() => {
            if (
                typeof document === "undefined" ||
                document.visibilityState === "visible"
            ) {
                void refreshJobs()
            }
        }, 2500)
        return () => window.clearInterval(timer)
    }, [hasActiveJobs, open, refreshJobs, translationEnabled])

    React.useEffect(() => {
        setEstimate(null)
        setActionError(null)
    }, [style, targetLang])

    React.useEffect(() => {
        if (!open) return
        const handlePointerDown = (event: PointerEvent) => {
            if (
                rootRef.current &&
                !rootRef.current.contains(event.target as Node)
            ) {
                setOpen(false)
            }
        }
        const handleKeyDown = (event: KeyboardEvent) => {
            if (event.key === "Escape") setOpen(false)
        }
        document.addEventListener("pointerdown", handlePointerDown)
        document.addEventListener("keydown", handleKeyDown)
        return () => {
            document.removeEventListener("pointerdown", handlePointerDown)
            document.removeEventListener("keydown", handleKeyDown)
        }
    }, [open])

    const handleEstimateBook = async () => {
        if (!ready || busyAction !== null) return
        setBusyAction("estimate")
        setActionError(null)
        try {
            const response = await createTranslationJob(itemId, {
                chapter_id: null,
                target_lang: targetLang,
                style,
                skip_references: true,
                skip_user_edited: true,
                dry_run: true,
            })
            if ("dry_run" in response && response.dry_run) {
                setEstimate(response)
            }
        } catch (error: unknown) {
            setActionError(
                error instanceof Error
                    ? error.message
                    : "估算全书预翻译成本失败。",
            )
        } finally {
            setBusyAction(null)
        }
    }

    const handleStartChapter = async () => {
        if (!ready || chapterId === null || busyAction !== null) return
        setBusyAction("chapter")
        setActionError(null)
        try {
            const response = await createTranslationJob(itemId, {
                chapter_id: chapterId,
                target_lang: targetLang,
                style,
                skip_references: true,
                skip_user_edited: true,
                dry_run: false,
            })
            if (!("dry_run" in response) && response.id !== null) {
                // A fast worker may finish before the first poll; remember the
                // freshly-created job so that poll still fires the refresh hook.
                previousActiveIdsRef.current.add(response.id)
            }
            setEstimate(null)
            await refreshJobs()
        } catch (error: unknown) {
            setActionError(
                error instanceof Error
                    ? error.message
                    : "创建本章预翻译任务失败。",
            )
            await refreshJobs()
        } finally {
            setBusyAction(null)
        }
    }

    const handleConfirmBook = async () => {
        if (!ready || busyAction !== null) return
        setBusyAction("confirm")
        setActionError(null)
        try {
            const response = await createTranslationJob(itemId, {
                chapter_id: null,
                target_lang: targetLang,
                style,
                skip_references: true,
                skip_user_edited: true,
                dry_run: false,
            })
            if (!("dry_run" in response) && response.id !== null) {
                previousActiveIdsRef.current.add(response.id)
            }
            setEstimate(null)
            await refreshJobs()
        } catch (error: unknown) {
            setActionError(
                error instanceof Error
                    ? error.message
                    : "创建全书预翻译任务失败。",
            )
            await refreshJobs()
        } finally {
            setBusyAction(null)
        }
    }

    const handleCancelJob = async (job: TranslationJobRead) => {
        if (job.id === null || cancellingJobId !== null) return
        setCancellingJobId(job.id)
        setActionError(null)
        try {
            await cancelTranslationJob(job.id)
            await refreshJobs()
        } catch (error: unknown) {
            setActionError(
                error instanceof Error
                    ? error.message
                    : "取消预翻译任务失败。",
            )
        } finally {
            setCancellingJobId(null)
        }
    }

    const statusTone = ready
        ? "border-emerald-500/25 bg-emerald-500/[0.06]"
        : "border-amber-500/30 bg-amber-500/[0.07]"

    return (
        <div ref={rootRef} className="relative flex items-center gap-1.5">
            {activeJob && (
                <div
                    title={
                        activeJob.failed_blocks > 0
                            ? `另有 ${activeJob.failed_blocks} 段失败`
                            : undefined
                    }
                    className="hidden items-center gap-1.5 rounded-full border border-primary/25 bg-primary/[0.07] py-1 pl-2.5 pr-1 text-[11px] font-semibold text-primary sm:flex"
                >
                    <Loader2 className="h-3 w-3 animate-spin" />
                    <span className="tabular-nums">
                        已译 {activeJob.completed_blocks}/
                        {activeJob.total_blocks} 段
                    </span>
                    <button
                        type="button"
                        onClick={() => void handleCancelJob(activeJob)}
                        disabled={cancellingJobId !== null}
                        aria-label="取消预翻译任务"
                        title="取消预翻译任务"
                        className="inline-flex h-5 w-5 items-center justify-center rounded-full transition hover:bg-primary/15 disabled:opacity-50"
                    >
                        {cancellingJobId === activeJob.id ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                            <X className="h-3 w-3" />
                        )}
                    </button>
                </div>
            )}
            <button
                type="button"
                onClick={() => setOpen((value) => !value)}
                aria-expanded={open}
                aria-haspopup="dialog"
                title="翻译设置与预翻译"
                className={cn(
                    "inline-flex h-8 items-center gap-1.5 rounded-full border px-2.5 text-[11px] font-semibold transition",
                    open
                        ? "border-primary/40 bg-primary/15 text-primary"
                        : ready
                          ? "border-border/60 bg-background/55 text-muted-foreground hover:text-foreground"
                          : "border-amber-500/35 bg-amber-500/10 text-amber-700 hover:bg-amber-500/15 dark:text-amber-300",
                )}
            >
                <Languages className="h-3.5 w-3.5" />
                翻译
                <ChevronDown
                    className={cn(
                        "h-3 w-3 transition-transform",
                        open && "rotate-180",
                    )}
                />
            </button>

            {open && (
                <div
                    role="dialog"
                    aria-label="翻译设置与预翻译"
                    className="absolute right-0 top-full z-50 mt-2 w-[min(92vw,360px)] rounded-3xl border border-border/75 bg-popover/98 p-4 text-popover-foreground shadow-[0_20px_60px_rgba(44,35,26,0.2)] backdrop-blur"
                >
                    <div className="flex items-start justify-between gap-2">
                        <div>
                            <p className="font-display text-base font-semibold">
                                双语翻译
                            </p>
                            <p className="mt-0.5 text-[11px] text-muted-foreground">
                                独立翻译引擎、语言方向与后台预翻译
                            </p>
                        </div>
                        <button
                            type="button"
                            onClick={() => setOpen(false)}
                            aria-label="关闭翻译设置"
                            className="inline-flex h-7 w-7 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted hover:text-foreground"
                        >
                            <X className="h-3.5 w-3.5" />
                        </button>
                    </div>

                    <div
                        className={cn(
                            "mt-3 rounded-2xl border px-3 py-2.5",
                            statusTone,
                        )}
                    >
                        {translationStatus === null ? (
                            <p className="flex items-center gap-2 text-xs text-muted-foreground">
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                正在检查翻译引擎状态…
                            </p>
                        ) : ready ? (
                            <>
                                <p className="flex items-center gap-1.5 text-xs font-semibold text-emerald-700 dark:text-emerald-300">
                                    <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                                    翻译引擎已就绪
                                </p>
                                <p className="mt-1 truncate text-xs text-foreground/85">
                                    {providerLabel(translationStatus.provider)}
                                    <span className="mx-1.5 text-border">·</span>
                                    {translationStatus.model_name ||
                                        "默认模型"}
                                </p>
                            </>
                        ) : (
                            <>
                                <p className="flex items-center gap-1.5 text-xs font-semibold text-amber-700 dark:text-amber-300">
                                    <AlertTriangle className="h-3.5 w-3.5" />
                                    {translationStatus.enabled
                                        ? "翻译引擎未就绪"
                                        : "翻译模块已停用"}
                                </p>
                                <p className="mt-1 text-[11px] leading-5 text-muted-foreground">
                                    {translationStatus.enabled
                                        ? "请在后端 .env 检查 TRANSLATION_PROVIDER、模型名与对应 API Key。"
                                        : "当前保持原文模式，既有译文与校对数据仍然保留。"}
                                    {translationStatus.reason && (
                                        <span className="mt-0.5 block break-words opacity-80">
                                            {translationStatus.reason}
                                        </span>
                                    )}
                                </p>
                            </>
                        )}
                    </div>

                    <div className="mt-4">
                        <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">
                            目标语言
                        </p>
                        <div className="mt-1.5 grid grid-cols-2 gap-1 rounded-full border border-border/65 bg-background/60 p-1">
                            {TARGET_LANGUAGES.map((language) => (
                                <button
                                    key={language.value}
                                    type="button"
                                    onClick={() =>
                                        onTargetLangChange(language.value)
                                    }
                                    aria-pressed={targetLang === language.value}
                                    className={cn(
                                        "h-7 rounded-full text-xs font-semibold transition",
                                        targetLang === language.value
                                            ? "bg-primary text-primary-foreground shadow-sm"
                                            : "text-muted-foreground hover:text-foreground",
                                    )}
                                >
                                    {language.label}
                                </button>
                            ))}
                        </div>
                    </div>

                    <div className="mt-4">
                        <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">
                            翻译风格
                        </p>
                        <div className="mt-1.5 grid grid-cols-3 gap-1 rounded-full border border-border/65 bg-background/60 p-1">
                            {TRANSLATION_STYLES.map((option) => (
                                <button
                                    key={option.value}
                                    type="button"
                                    onClick={() => onStyleChange(option.value)}
                                    aria-pressed={style === option.value}
                                    title={option.title}
                                    className={cn(
                                        "h-7 rounded-full text-xs font-semibold transition",
                                        style === option.value
                                            ? "bg-primary text-primary-foreground shadow-sm"
                                            : "text-muted-foreground hover:text-foreground",
                                    )}
                                >
                                    {option.label}
                                </button>
                            ))}
                        </div>
                        {isPdf && (
                            <p className="mt-1.5 text-[11px] leading-5 text-muted-foreground">
                                PDF 学术文献推荐使用「学术」风格，更好保留术语与公式语境。
                            </p>
                        )}
                    </div>

                    <div className="mt-4 border-t border-border/60 pt-3">
                        <div className="flex flex-wrap gap-1.5">
                            <button
                                type="button"
                                onClick={() => void handleStartChapter()}
                                disabled={
                                    !ready ||
                                    chapterId === null ||
                                    busyAction !== null
                                }
                                className="inline-flex h-8 flex-1 items-center justify-center gap-1.5 rounded-full bg-primary px-3 text-xs font-semibold text-primary-foreground shadow-sm transition hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-45"
                            >
                                {busyAction === "chapter" && (
                                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                )}
                                预翻译本章
                            </button>
                            <button
                                type="button"
                                onClick={() => void handleEstimateBook()}
                                disabled={!ready || busyAction !== null}
                                className="inline-flex h-8 flex-1 items-center justify-center gap-1.5 rounded-full border border-primary/30 bg-primary/[0.06] px-3 text-xs font-semibold text-primary transition hover:bg-primary/10 disabled:cursor-not-allowed disabled:opacity-45"
                            >
                                {busyAction === "estimate" && (
                                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                )}
                                预翻译全书
                            </button>
                        </div>
                        <p className="mt-1.5 text-[11px] leading-5 text-muted-foreground">
                            参考文献章与人工校对段落默认跳过；预翻译会消耗模型
                            Token 或 API 配额。
                        </p>
                    </div>

                    {estimate && (
                        <div className="mt-3 rounded-2xl border border-accent bg-accent/35 p-3">
                            <p className="text-xs font-semibold text-accent-foreground">
                                全书预翻译估算
                            </p>
                            <div className="mt-2 grid grid-cols-2 gap-2 text-center">
                                <div className="rounded-xl bg-background/55 px-2 py-1.5">
                                    <p className="font-display text-lg font-semibold tabular-nums">
                                        {estimate.total_blocks}
                                    </p>
                                    <p className="text-[10px] text-muted-foreground">
                                        待译段落
                                    </p>
                                </div>
                                <div className="rounded-xl bg-background/55 px-2 py-1.5">
                                    <p className="font-display text-lg font-semibold tabular-nums">
                                        {estimate.estimated_chars.toLocaleString()}
                                    </p>
                                    <p className="text-[10px] text-muted-foreground">
                                        预计字符
                                    </p>
                                </div>
                            </div>
                            {estimate.total_blocks === 0 ? (
                                <div className="mt-2 flex items-center justify-between gap-2">
                                    <p className="text-[11px] text-muted-foreground">
                                        没有需要预翻译的段落。
                                    </p>
                                    <button
                                        type="button"
                                        onClick={() => setEstimate(null)}
                                        className="h-7 rounded-full border border-border/70 bg-background/70 px-3 text-[11px] font-semibold"
                                    >
                                        知道了
                                    </button>
                                </div>
                            ) : (
                                <div className="mt-2 flex items-center justify-end gap-1.5">
                                    <button
                                        type="button"
                                        onClick={() => setEstimate(null)}
                                        disabled={busyAction !== null}
                                        className="h-7 rounded-full border border-border/70 bg-background/70 px-3 text-[11px] font-semibold text-muted-foreground transition hover:text-foreground disabled:opacity-50"
                                    >
                                        取消
                                    </button>
                                    <button
                                        type="button"
                                        onClick={() => void handleConfirmBook()}
                                        disabled={busyAction !== null}
                                        className="inline-flex h-7 items-center gap-1.5 rounded-full bg-primary px-3 text-[11px] font-semibold text-primary-foreground shadow-sm transition hover:bg-primary/90 disabled:opacity-50"
                                    >
                                        {busyAction === "confirm" ? (
                                            <Loader2 className="h-3 w-3 animate-spin" />
                                        ) : (
                                            <Check className="h-3 w-3" />
                                        )}
                                        确认开始
                                    </button>
                                </div>
                            )}
                        </div>
                    )}

                    {activeJobs.length > 0 && (
                        <div className="mt-3 space-y-2">
                            <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">
                                活跃任务
                            </p>
                            {activeJobs.map((job) => (
                                <div
                                    key={job.id}
                                    className="rounded-2xl border border-border/65 bg-background/50 p-2.5"
                                >
                                    <div className="flex items-center justify-between gap-2 text-xs">
                                        <span className="min-w-0 truncate font-semibold">
                                            {job.chapter_id === null
                                                ? "全书预翻译"
                                                : "本章预翻译"}
                                            <span className="ml-1.5 font-normal text-muted-foreground">
                                                {jobStatusLabel(job.status)}
                                            </span>
                                        </span>
                                        <button
                                            type="button"
                                            onClick={() =>
                                                void handleCancelJob(job)
                                            }
                                            disabled={cancellingJobId !== null}
                                            className="inline-flex h-6 shrink-0 items-center gap-1 rounded-full border border-destructive/25 px-2 text-[10px] font-semibold text-destructive transition hover:bg-destructive/10 disabled:opacity-50"
                                        >
                                            {cancellingJobId === job.id && (
                                                <Loader2 className="h-3 w-3 animate-spin" />
                                            )}
                                            取消
                                        </button>
                                    </div>
                                    <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-muted">
                                        <div
                                            className="h-full rounded-full bg-primary transition-[width] duration-500"
                                            style={{
                                                width: `${progressPercent(job)}%`,
                                            }}
                                        />
                                    </div>
                                    <div className="mt-1 flex items-center justify-between gap-2 text-[10px] tabular-nums text-muted-foreground">
                                        <span>
                                            已译 {job.completed_blocks}/
                                            {job.total_blocks} 段
                                        </span>
                                        <span>
                                            跳过 {job.skipped_blocks} · 失败{" "}
                                            {job.failed_blocks}
                                        </span>
                                    </div>
                                </div>
                            ))}
                        </div>
                    )}

                    {(actionError || jobsError) && (
                        <div className="mt-3 flex items-start gap-1.5 rounded-2xl border border-destructive/25 bg-destructive/[0.045] px-3 py-2 text-[11px] leading-5 text-destructive">
                            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                            <span className="break-words">
                                {actionError || jobsError}
                            </span>
                        </div>
                    )}
                </div>
            )}
        </div>
    )
}

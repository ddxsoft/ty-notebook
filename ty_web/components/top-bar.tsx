"use client"

import * as React from "react"
import { useCapabilities, useTeamManagement } from "@/components/capabilities"
import { TaskCenterDrawer } from "@/components/task-center-drawer"
import { listTasks, type TaskCenterResponse } from "@/lib/api/tasks"
import Link from "next/link"
import { usePathname } from "next/navigation"
import {
    BookOpen,
    Check,
    Headphones,
    Languages,
    Layers,
    Loader2,
    ListChecks,
    Palette,
    PanelLeft,
    PanelRight,
    PenTool,
    Plus,
    Settings,
    Users,
    X,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { ZenKBSpaceSettings } from "@/components/zenkb-space-settings"
import { cn } from "@/lib/utils"
import {
    getTranslationStatus,
    getWritingStatus,
    type SearchSpace,
    type TranslationStatusResponse,
    type WritingStatusResponse,
} from "@/lib/api"
import {
    applyTheme,
    DEFAULT_THEME,
    getStoredTheme,
    THEME_OPTIONS,
    type AppTheme,
} from "@/lib/theme"

interface TopBarProps {
    searchSpaces: SearchSpace[]
    activeSpaceId: number | null
    onSelectSpace: (id: number) => void
    onCreateSpace: () => void
    searchQuery: string
    onSearchQueryChange: (value: string) => void
    onToggleSources?: () => void
    onToggleNotes?: () => void
}

export function TopBar({
    searchSpaces,
    activeSpaceId,
    onSelectSpace,
    onCreateSpace,
    onToggleSources,
    onToggleNotes,
}: TopBarProps) {
    const pathname = usePathname()
    const [settingsOpen, setSettingsOpen] = React.useState(false)
    const [activeTheme, setActiveTheme] = React.useState<AppTheme>(DEFAULT_THEME)
    const [translationStatus, setTranslationStatus] =
        React.useState<TranslationStatusResponse | null>(null)
    const [translationLoading, setTranslationLoading] = React.useState(false)
    const [writingStatus, setWritingStatus] =
        React.useState<WritingStatusResponse | null>(null)
    const [writingLoading, setWritingLoading] = React.useState(false)

    React.useEffect(() => {
        const stored = getStoredTheme()
        setActiveTheme(stored)
        applyTheme(stored)
    }, [])

    const handleSelectTheme = (theme: AppTheme) => {
        setActiveTheme(theme)
        applyTheme(theme)
    }

    const team = useTeamManagement()
    const { features } = useCapabilities()
    const navItems = [
        { href: "/", label: "概览" },
        { href: "/reader", label: "阅读" },
        { href: "/books", label: "写作" },
        { href: "/podcasts", label: "播客" },
        ...(team ? [{ href: "/team", label: "团队" }] : []),
    ]

    React.useEffect(() => {
        if (!settingsOpen) return
        const handleKeyDown = (event: KeyboardEvent) => {
            if (event.key === "Escape") {
                setSettingsOpen(false)
            }
        }
        window.addEventListener("keydown", handleKeyDown)
        return () => window.removeEventListener("keydown", handleKeyDown)
    }, [settingsOpen])

    React.useEffect(() => {
        if (!settingsOpen) return
        let cancelled = false
        setTranslationLoading(true)
        void getTranslationStatus()
            .then((status) => {
                if (!cancelled) setTranslationStatus(status)
            })
            .catch(() => {
                if (!cancelled) {
                    setTranslationStatus({
                        enabled: false,
                        ready: false,
                        provider: "",
                        model_name: "",
                        reason: "无法读取翻译引擎状态",
                    })
                }
            })
            .finally(() => {
                if (!cancelled) setTranslationLoading(false)
            })
        return () => {
            cancelled = true
        }
    }, [settingsOpen])

    React.useEffect(() => {
        if (!settingsOpen) return
        let cancelled = false
        setWritingLoading(true)
        void getWritingStatus()
            .then((status) => {
                if (!cancelled) setWritingStatus(status)
            })
            .catch(() => {
                if (!cancelled) {
                    setWritingStatus({
                        enabled: false,
                        ai_enabled: false,
                        export_enabled: false,
                        writing_model: "",
                        temperature: 0.4,
                        max_snapshots_per_chapter: 50,
                        export_formats: [],
                    })
                }
            })
            .finally(() => {
                if (!cancelled) setWritingLoading(false)
            })
        return () => {
            cancelled = true
        }
    }, [settingsOpen])

    return (
        <>
            <header className="relative z-10 flex flex-col gap-3 border-b border-border/70 bg-background/70 px-4 pb-4 pt-4 backdrop-blur">
                <div className="flex items-center justify-between gap-3">
                    <div className="flex items-center gap-3">
                        {onToggleSources && (
                            <Button
                                variant="ghost"
                                size="icon"
                                className="h-9 w-9 rounded-full lg:hidden"
                                onClick={onToggleSources}
                                aria-label="打开资料库"
                            >
                                <PanelLeft className="h-4 w-4" />
                            </Button>
                        )}
                        <div className="flex items-center gap-3">
                            <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-primary/15 text-primary shadow-inner">
                                <Layers className="h-5 w-5" />
                            </div>
                            <div className="min-w-0">
                                <p className="whitespace-nowrap text-[10px] font-semibold uppercase tracking-[0.22em] text-muted-foreground sm:text-xs sm:tracking-[0.28em]">
                                    Taiyi Notebook
                                </p>
                                <h1 className="whitespace-nowrap font-display text-lg text-foreground sm:text-xl">
                                    戊真 @太一智库
                                </h1>
                            </div>
                        </div>
                    </div>
                    <nav className="hidden items-center gap-2 rounded-full border border-border/70 bg-background/70 px-2 py-1 text-xs font-semibold uppercase tracking-[0.2em] text-muted-foreground md:flex">
                        {navItems.map((item) => {
                            const active =
                                item.href === "/"
                                    ? pathname === "/"
                                    : pathname.startsWith(item.href)
                            return (
                                <Link
                                    key={item.href}
                                    href={item.href}
                                    className={cn(
                                        "rounded-full px-3 py-1 transition",
                                        active
                                            ? "bg-primary/15 text-primary"
                                            : "text-muted-foreground hover:text-foreground",
                                    )}
                                    aria-current={active ? "page" : undefined}
                                >
                                    {item.label}
                                </Link>
                            )
                        })}
                    </nav>
                    <div className="flex items-center gap-2">
                        <div
                            className={cn(
                                "hidden rounded-full border border-border/70 bg-primary/10 px-3 py-1 text-xs font-semibold uppercase tracking-[0.2em] text-primary lg:inline-block",
                                !searchSpaces.length && "opacity-0",
                            )}
                        >
                            Workspace Online
                        </div>
                        <Link
                            href="/reader"
                            className={cn(
                                "inline-flex h-9 w-9 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted/60 hover:text-foreground md:hidden",
                                pathname.startsWith("/reader") &&
                                    "bg-primary/15 text-primary",
                            )}
                            aria-label="阅读与书库"
                            title="阅读与书库"
                        >
                            <BookOpen className="h-4 w-4" />
                        </Link>
                        <Link
                            href="/books"
                            className={cn(
                                "inline-flex h-9 w-9 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted/60 hover:text-foreground md:hidden",
                                pathname.startsWith("/books") &&
                                    "bg-primary/15 text-primary",
                            )}
                            aria-label="书籍写作"
                            title="书籍写作"
                        >
                            <PenTool className="h-4 w-4" />
                        </Link>
                        <Link
                            href="/podcasts"
                            className={cn(
                                "inline-flex h-9 w-9 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted/60 hover:text-foreground md:hidden",
                                pathname === "/podcasts" &&
                                    "bg-primary/15 text-primary",
                            )}
                            aria-label="播客"
                            title="播客"
                        >
                            <Headphones className="h-4 w-4" />
                        </Link>
                        {team && <Link
                            href="/team"
                            className={cn(
                                "inline-flex h-9 w-9 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted/60 hover:text-foreground md:hidden",
                                pathname === "/team" &&
                                    "bg-primary/15 text-primary",
                            )}
                            aria-label="团队与权限"
                            title="团队与权限"
                        >
                            <Users className="h-4 w-4" />
                        </Link>}
                        {features.task_center && (
                            <TaskCenterButton key={activeSpaceId ?? "all"} space={activeSpaceId} />
                        )}
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            className={cn(
                                "h-9 w-9 rounded-full",
                                settingsOpen && "bg-primary/15 text-primary",
                            )}
                            onClick={() => setSettingsOpen(true)}
                            aria-label="设置"
                            aria-haspopup="dialog"
                            aria-expanded={settingsOpen}
                            title="工作区与系统设置"
                        >
                            <Settings className="h-4 w-4" />
                        </Button>
                        {onToggleNotes && (
                            <Button
                                variant="ghost"
                                size="icon"
                                className="h-9 w-9 rounded-full lg:hidden"
                                onClick={onToggleNotes}
                                aria-label="打开笔记"
                            >
                                <PanelRight className="h-4 w-4" />
                            </Button>
                        )}
                    </div>
                </div>
            </header>

            {settingsOpen && (
                <div
                    className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm"
                    onClick={() => setSettingsOpen(false)}
                >
                    <div
                        role="dialog"
                        aria-modal="true"
                        aria-label="工作区与系统设置"
                        className="flex max-h-[88vh] w-full max-w-lg flex-col overflow-hidden rounded-3xl border border-border/70 bg-background shadow-2xl"
                        onClick={(event) => event.stopPropagation()}
                    >
                        <div className="flex items-start justify-between gap-3 border-b border-border/70 px-6 py-4">
                            <div>
                                <p className="text-[10px] font-semibold uppercase tracking-[0.2em] text-primary">
                                    Workspace Settings
                                </p>
                                <h2 className="mt-0.5 font-display text-xl text-foreground">
                                    工作区与系统设置
                                </h2>
                            </div>
                            <Button
                                type="button"
                                variant="ghost"
                                size="icon"
                                className="h-8 w-8 rounded-full"
                                onClick={() => setSettingsOpen(false)}
                                aria-label="关闭设置"
                            >
                                <X className="h-4 w-4" />
                            </Button>
                        </div>

                        <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5 text-sm">
                            <section className="space-y-2.5">
                                <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                                    <Palette className="h-3.5 w-3.5" />
                                    主题显示
                                </h3>
                                <div className="grid gap-2.5 sm:grid-cols-3">
                                    {THEME_OPTIONS.map((option) => {
                                        const selected = activeTheme === option.id
                                        return (
                                            <button
                                                key={option.id}
                                                type="button"
                                                aria-pressed={selected}
                                                onClick={() => handleSelectTheme(option.id)}
                                                className={cn(
                                                    "flex flex-col items-start gap-2 rounded-2xl border p-3 text-left transition",
                                                    selected
                                                        ? "border-primary bg-primary/10 shadow-sm"
                                                        : "border-border/70 bg-card/50 hover:border-primary/40 hover:bg-muted/40",
                                                )}
                                            >
                                                <div className="flex w-full items-center justify-between gap-2">
                                                    <div
                                                        aria-hidden="true"
                                                        className="flex items-center gap-1 rounded-full border border-black/10 p-1"
                                                        style={{
                                                            backgroundColor:
                                                                option.swatches.background,
                                                        }}
                                                    >
                                                        <span
                                                            className="h-3 w-3 rounded-full border border-black/10"
                                                            style={{
                                                                backgroundColor:
                                                                    option.swatches.card,
                                                            }}
                                                        />
                                                        <span
                                                            className="h-3 w-3 rounded-full"
                                                            style={{
                                                                backgroundColor:
                                                                    option.swatches.primary,
                                                            }}
                                                        />
                                                        <span
                                                            className="h-3 w-3 rounded-full"
                                                            style={{
                                                                backgroundColor:
                                                                    option.swatches.accent,
                                                            }}
                                                        />
                                                    </div>
                                                    {selected && (
                                                        <Check className="h-4 w-4 shrink-0 text-primary" />
                                                    )}
                                                </div>
                                                <div>
                                                    <p className="text-xs font-semibold text-foreground">
                                                        {option.name}
                                                    </p>
                                                    <p className="mt-0.5 text-[11px] leading-4 text-muted-foreground">
                                                        {option.description}
                                                    </p>
                                                </div>
                                            </button>
                                        )
                                    })}
                                </div>
                            </section>

                            <section className="space-y-2.5 border-t border-border/60 pt-4">
                                <div className="flex items-center justify-between gap-2">
                                    <h3 className="text-xs font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                                        知识空间
                                    </h3>
                                    <Button
                                        type="button"
                                        variant="outline"
                                        size="sm"
                                        className="h-7 gap-1.5 rounded-full text-xs"
                                        onClick={() => {
                                            onCreateSpace()
                                        }}
                                    >
                                        <Plus className="h-3.5 w-3.5" />
                                        新建空间
                                    </Button>
                                </div>
                                {searchSpaces.length === 0 ? (
                                    <p className="rounded-2xl border border-dashed border-border/70 bg-card/50 p-3 text-xs text-muted-foreground">
                                        暂无可用知识空间。
                                    </p>
                                ) : (
                                    <div className="space-y-1.5">
                                        {searchSpaces.map((space) => {
                                            const active =
                                                space.id === activeSpaceId
                                            return (
                                                <button
                                                    key={space.id}
                                                    type="button"
                                                    onClick={() => {
                                                        onSelectSpace(space.id)
                                                    }}
                                                    className={cn(
                                                        "flex w-full items-center justify-between gap-3 rounded-2xl border px-3.5 py-2.5 text-left transition",
                                                        active
                                                            ? "border-primary/40 bg-primary/10 text-primary"
                                                            : "border-border/70 bg-card/50 text-foreground hover:bg-muted/50",
                                                    )}
                                                >
                                                    <div className="min-w-0">
                                                        <p className="truncate text-sm font-semibold">
                                                            {space.name}
                                                        </p>
                                                        {space.description && (
                                                            <p className="truncate text-xs text-muted-foreground">
                                                                {space.description}
                                                            </p>
                                                        )}
                                                    </div>
                                                    {active && (
                                                        <Check className="h-4 w-4 shrink-0 text-primary" />
                                                    )}
                                                </button>
                                            )
                                        })}
                                    </div>
                                )}
                            </section>

                            <section className="space-y-2.5 border-t border-border/60 pt-4">
                                <h3 className="text-xs font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                                    ZenKB 集合绑定
                                </h3>
                                <div className="flex items-center justify-between gap-3 rounded-2xl border border-border/70 bg-card/50 px-3.5 py-3">
                                    <p className="text-xs text-muted-foreground">
                                        配置当前空间检索的 ZenKB 集合范围
                                    </p>
                                    <ZenKBSpaceSettings
                                        searchSpaceId={activeSpaceId}
                                    />
                                </div>
                            </section>

                            <section className="space-y-2.5 border-t border-border/60 pt-4">
                                <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                                    <Languages className="h-3.5 w-3.5" />
                                    阅读器翻译引擎
                                </h3>
                                <div className="rounded-2xl border border-border/70 bg-card/50 px-3.5 py-3 text-xs">
                                    {translationLoading ? (
                                        <span className="inline-flex items-center gap-2 text-muted-foreground">
                                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                            正在检查翻译引擎状态…
                                        </span>
                                    ) : translationStatus?.enabled &&
                                      translationStatus?.ready ? (
                                        <div className="space-y-1">
                                            <p className="font-semibold text-emerald-700 dark:text-emerald-300">
                                                已就绪
                                            </p>
                                            <p className="text-muted-foreground">
                                                {translationStatus.provider || "默认提供方"} ·{" "}
                                                {translationStatus.model_name || "默认模型"}
                                            </p>
                                        </div>
                                    ) : (
                                        <div className="space-y-1">
                                            <p className="font-semibold text-amber-700 dark:text-amber-300">
                                                {translationStatus?.enabled
                                                    ? "未就绪"
                                                    : "未启用"}
                                            </p>
                                            {translationStatus?.reason && (
                                                <p className="text-muted-foreground">
                                                    {translationStatus.reason}
                                                </p>
                                            )}
                                        </div>
                                    )}
                                </div>
                            </section>

                            <section className="space-y-2.5 border-t border-border/60 pt-4">
                                <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                                    <PenTool className="h-3.5 w-3.5" />
                                    书籍写作引擎
                                </h3>
                                <div className="rounded-2xl border border-border/70 bg-card/50 px-3.5 py-3 text-xs">
                                    {writingLoading ? (
                                        <span className="inline-flex items-center gap-2 text-muted-foreground">
                                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                            正在检查写作引擎状态…
                                        </span>
                                    ) : writingStatus?.enabled ? (
                                        <div className="space-y-1">
                                            <p className="font-semibold text-emerald-700 dark:text-emerald-300">
                                                已启用
                                            </p>
                                            <p className="text-muted-foreground">
                                                {writingStatus.writing_model ||
                                                    "默认模型"}{" "}
                                                · AI 伴写
                                                {writingStatus.ai_enabled
                                                    ? "开启"
                                                    : "关闭"}{" "}
                                                · 导出
                                                {writingStatus.export_enabled
                                                    ? "开启"
                                                    : "关闭"}
                                            </p>
                                        </div>
                                    ) : (
                                        <div className="space-y-1">
                                            <p className="font-semibold text-amber-700 dark:text-amber-300">
                                                未启用
                                            </p>
                                            <p className="text-muted-foreground">
                                                WRITING_ENABLED=FALSE
                                                时,/books 将展示降级提示,既有书稿数据保留。
                                            </p>
                                        </div>
                                    )}
                                </div>
                            </section>
                        </div>

                        <div className="flex items-center justify-end gap-2 border-t border-border/70 px-6 py-3">
                            <Button
                                type="button"
                                variant="outline"
                                className="rounded-full"
                                onClick={() => setSettingsOpen(false)}
                            >
                                完成
                            </Button>
                        </div>
                    </div>
                </div>
            )}
        </>
    )
}

function TaskCenterButton({ space }: { space: number | null }) {
    const [open, setOpen] = React.useState(false)
    const [data, setData] = React.useState<TaskCenterResponse | null>(null)
    const [failed, setFailed] = React.useState(false)
    const [revision, refresh] = React.useReducer((n: number) => n + 1, 0)
    const pending = data?.summary.pending_reconcile ?? 0
    const active = data ? data.summary.running + data.summary.queued : 0

    React.useEffect(() => {
        let current = true
        let timer: ReturnType<typeof setTimeout>
        async function load() {
            try {
                const result = await listTasks({ search_space_id: space, limit: open ? 100 : 1 })
                if (!current) return
                setData(result)
                setFailed(false)
                if (open || result.summary.running + result.summary.queued > 0) {
                    // Wait for each response before scheduling the next request.
                    timer = setTimeout(load, 4000)
                }
            } catch {
                if (current) setFailed(true)
            }
        }
        void load()
        return () => {
            current = false
            clearTimeout(timer)
        }
    }, [space, open, revision])

    return <>
        <Button variant="ghost" size="icon" type="button" aria-haspopup="dialog"
            aria-label="任务中心" title="任务中心" aria-expanded={open}
            className="relative h-9 w-9 rounded-full" onClick={() => setOpen(true)}>
            <ListChecks className="h-4 w-4" />
            {(pending || active) > 0 && <span className={cn(
                "absolute -right-1 -top-1 min-w-4 rounded-full px-1 text-center text-[10px] font-semibold leading-4 tabular-nums",
                pending ? "bg-amber-400 text-amber-950" : "bg-primary text-primary-foreground",
            )}>{pending || active}</span>}
        </Button>
        <TaskCenterDrawer open={open} onClose={() => setOpen(false)} activeSpaceId={space}
            snapshot={data} failed={failed} onTasksUpdated={refresh} />
    </>
}

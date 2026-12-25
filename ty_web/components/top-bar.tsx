"use client"

import * as React from "react"
import { useCapabilities, useTeamManagement } from "@/components/capabilities"
import { TaskCenterDrawer } from "@/components/task-center-drawer"
import { listTasks, type TaskCenterResponse } from "@/lib/api/tasks"
import Link from "next/link"
import { usePathname } from "next/navigation"
import {
    BookOpen,
    Headphones,
    Layers,
    ListChecks,
    PanelLeft,
    PanelRight,
    PenTool,
    Settings,
    Users,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { WorkspaceSettingsModal } from "@/components/settings-modal"
import { cn } from "@/lib/utils"
import type { SearchSpace } from "@/lib/api"
import {
    applyTheme,
    DEFAULT_THEME,
    getStoredTheme,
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

            {settingsOpen && <WorkspaceSettingsModal open onClose={() => setSettingsOpen(false)}
                activeSpaceId={activeSpaceId} searchSpaces={searchSpaces} onSelectSpace={onSelectSpace}
                onCreateSpace={onCreateSpace} activeTheme={activeTheme} onSelectTheme={handleSelectTheme} />}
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

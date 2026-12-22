"use client"

import * as React from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import {
    BookOpen,
    Headphones,
    Layers,
    PanelLeft,
    PanelRight,
    Settings,
    Users,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import type { SearchSpace } from "@/lib/api"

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
    onToggleSources,
    onToggleNotes,
}: TopBarProps) {
    const pathname = usePathname()
    const navItems = [
        { href: "/", label: "概览" },
        { href: "/reader", label: "阅读" },
        { href: "/podcasts", label: "播客" },
        { href: "/team", label: "团队" },
    ]

    return (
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
                                        : "text-muted-foreground hover:text-foreground"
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
                            !searchSpaces.length && "opacity-0"
                        )}
                    >
                        Workspace Online
                    </div>
                    <Link
                        href="/reader"
                        className={cn(
                            "inline-flex h-9 w-9 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted/60 hover:text-foreground",
                            pathname.startsWith("/reader") &&
                                "bg-primary/15 text-primary"
                        )}
                        aria-label="阅读与书库"
                        title="阅读与书库"
                    >
                        <BookOpen className="h-4 w-4" />
                    </Link>
                    <Link
                        href="/podcasts"
                        className={cn(
                            "inline-flex h-9 w-9 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted/60 hover:text-foreground",
                            pathname === "/podcasts" && "bg-primary/15 text-primary"
                        )}
                        aria-label="播客"
                        title="播客"
                    >
                        <Headphones className="h-4 w-4" />
                    </Link>
                    <Link
                        href="/team"
                        className={cn(
                            "inline-flex h-9 w-9 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted/60 hover:text-foreground",
                            pathname === "/team" && "bg-primary/15 text-primary"
                        )}
                        aria-label="团队与权限"
                        title="团队与权限"
                    >
                        <Users className="h-4 w-4" />
                    </Link>
                    <Button
                        variant="ghost"
                        size="icon"
                        className="h-9 w-9 rounded-full"
                        aria-label="设置"
                        title="设置"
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
    )
}

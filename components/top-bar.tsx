"use client"

import * as React from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import {
    Headphones,
    Layers,
    PanelLeft,
    PanelRight,
    Plus,
    Search,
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
    activeSpaceId,
    onSelectSpace,
    onCreateSpace,
    searchQuery,
    onSearchQueryChange,
    onToggleSources,
    onToggleNotes,
}: TopBarProps) {
    const pathname = usePathname()
    const navItems = [
        { href: "/", label: "概览" },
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
                        <div>
                            <p className="text-xs font-semibold uppercase tracking-[0.28em] text-muted-foreground">
                                Taiyi Notebook
                            </p>
                            <h1 className="font-display text-xl text-foreground">
                                太一智库
                            </h1>
                        </div>
                    </div>
                </div>
                <nav className="hidden items-center gap-2 rounded-full border border-border/70 bg-background/70 px-2 py-1 text-xs font-semibold uppercase tracking-[0.2em] text-muted-foreground md:flex">
                    {navItems.map((item) => {
                        const active = pathname === item.href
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

            <div className="flex flex-wrap items-center gap-3">
                <div className="flex items-center gap-2 rounded-full border border-border/70 bg-background/80 px-3 py-2 text-sm text-muted-foreground shadow-inner">
                    <Search className="h-4 w-4" />
                    <input
                        className="h-6 w-44 flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground sm:w-64"
                        placeholder="搜索资料标题"
                        value={searchQuery}
                        onChange={(event) => onSearchQueryChange(event.target.value)}
                    />
                </div>
                <div className="flex items-center gap-2 rounded-full border border-border/70 bg-background/70 px-3 py-2 text-xs text-muted-foreground">
                    <span className="font-semibold uppercase tracking-[0.2em]">Space</span>
                    <select
                        className="bg-transparent text-xs font-semibold text-foreground outline-none"
                        value={
                            activeSpaceId ??
                            (searchSpaces.length > 0 ? searchSpaces[0].id : "")
                        }
                        onChange={(event) => onSelectSpace(Number(event.target.value))}
                    >
                        {searchSpaces.length === 0 && (
                            <option value="">暂无知识库</option>
                        )}
                        {searchSpaces.map((space) => (
                            <option key={space.id} value={space.id}>
                                {space.name}
                            </option>
                        ))}
                    </select>
                    <Button
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7 rounded-full"
                        onClick={onCreateSpace}
                        aria-label="创建知识库"
                    >
                        <Plus className="h-3.5 w-3.5" />
                    </Button>
                </div>
                <div
                    className={cn(
                        "rounded-full border border-border/70 bg-primary/10 px-3 py-1 text-xs font-semibold uppercase tracking-[0.2em] text-primary",
                        !searchSpaces.length && "opacity-0"
                    )}
                >
                    Workspace Online
                </div>
            </div>
        </header>
    )
}

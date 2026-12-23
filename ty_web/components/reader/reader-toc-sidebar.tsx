"use client"

import * as React from "react"
import {
    Bookmark,
    ChevronDown,
    ChevronRight,
    ListTree,
    Search,
    Trash2,
    X,
} from "lucide-react"
import type { ReaderBookmark, ReaderChapterNode } from "@/lib/api"
import { cn } from "@/lib/utils"

interface ReaderTocSidebarProps {
    chapters: ReaderChapterNode[]
    currentChapterId: number | null
    bookmarks: ReaderBookmark[]
    open: boolean
    onClose: () => void
    onSelectChapter: (chapterId: number) => void
    onSelectBookmark: (bookmark: ReaderBookmark) => void
    onDeleteBookmark: (bookmark: ReaderBookmark) => void
}

function flattenChapterTitles(
    nodes: ReaderChapterNode[],
    map: Map<number, string>,
): Map<number, string> {
    for (const node of nodes) {
        map.set(node.id, node.title)
        flattenChapterTitles(node.children ?? [], map)
    }
    return map
}

function collectAncestorIds(
    nodes: ReaderChapterNode[],
    targetId: number,
    trail: number[] = [],
): number[] | null {
    for (const node of nodes) {
        if (node.id === targetId) return trail
        const found = collectAncestorIds(
            node.children ?? [],
            targetId,
            [...trail, node.id],
        )
        if (found) return found
    }
    return null
}

function filterTree(
    nodes: ReaderChapterNode[],
    normalizedQuery: string,
): ReaderChapterNode[] {
    if (!normalizedQuery) return nodes
    const result: ReaderChapterNode[] = []
    for (const node of nodes) {
        const children = filterTree(node.children ?? [], normalizedQuery)
        if (node.title.toLowerCase().includes(normalizedQuery) || children.length) {
            result.push({ ...node, children })
        }
    }
    return result
}

function translationDotMeta(status?: string | null): {
    className: string
    title: string
} {
    if (status === "done") {
        return {
            className: "bg-emerald-500",
            title: "已译完",
        }
    }
    if (status === "partial") {
        return {
            className: "bg-amber-500",
            title: "部分已译",
        }
    }
    if (status === "none") {
        return {
            className: "border border-muted-foreground/40 bg-transparent",
            title: "未翻译",
        }
    }
    return {
        className: "border border-muted-foreground/30 bg-transparent",
        title: "切换至双语模式可查看翻译进度",
    }
}

export function ReaderTocSidebar({
    chapters,
    currentChapterId,
    bookmarks,
    open,
    onClose,
    onSelectChapter,
    onSelectBookmark,
    onDeleteBookmark,
}: ReaderTocSidebarProps) {
    const [tab, setTab] = React.useState<"toc" | "bookmarks">("toc")
    const [filterText, setFilterText] = React.useState("")
    const [collapsedIds, setCollapsedIds] = React.useState<Set<number>>(
        () => new Set(),
    )
    const chapterTitles = React.useMemo(
        () => flattenChapterTitles(chapters, new Map<number, string>()),
        [chapters],
    )

    React.useEffect(() => {
        if (currentChapterId === null) return
        const ancestors = collectAncestorIds(chapters, currentChapterId)
        if (!ancestors?.length) return
        setCollapsedIds((previous) => {
            const ancestorSet = new Set(ancestors)
            const next = new Set([...previous].filter((id) => !ancestorSet.has(id)))
            return next.size === previous.size ? previous : next
        })
    }, [chapters, currentChapterId])

    const normalizedQuery = filterText.trim().toLowerCase()
    const visibleChapters = React.useMemo(
        () => filterTree(chapters, normalizedQuery),
        [chapters, normalizedQuery],
    )
    const toggleCollapsed = (chapterId: number) => {
        setCollapsedIds((previous) => {
            const next = new Set(previous)
            if (next.has(chapterId)) {
                next.delete(chapterId)
            } else {
                next.add(chapterId)
            }
            return next
        })
    }

    return (
        <>
            {open && (
                <button
                    type="button"
                    aria-label="关闭目录遮罩"
                    className="fixed inset-0 z-30 bg-black/30 backdrop-blur-[1px] lg:hidden"
                    onClick={onClose}
                />
            )}
            {open && (
                <aside
                    aria-label="阅读目录与书签"
                    className="fixed inset-y-0 left-0 z-40 flex w-[280px] shrink-0 flex-col border-r border-border/70 bg-card/95 shadow-2xl backdrop-blur lg:relative lg:inset-auto lg:z-auto lg:h-full lg:shadow-none"
                >
                <div className="flex items-center justify-between gap-2 px-4 pb-2 pt-4 lg:hidden">
                    <span className="text-xs font-semibold uppercase tracking-[0.18em] text-primary/80">
                        阅读导航
                    </span>
                    <button
                        type="button"
                        onClick={onClose}
                        aria-label="关闭目录"
                        className="inline-flex h-8 w-8 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted hover:text-foreground"
                    >
                        <X className="h-4 w-4" />
                    </button>
                </div>

                <div className="px-4 pt-4 lg:pt-5">
                    <div className="flex rounded-full border border-border/70 bg-background/60 p-1">
                        <button
                            type="button"
                            onClick={() => setTab("toc")}
                            aria-pressed={tab === "toc"}
                            className={cn(
                                "inline-flex flex-1 items-center justify-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-semibold transition",
                                tab === "toc"
                                    ? "bg-primary text-primary-foreground shadow-sm"
                                    : "text-muted-foreground hover:text-foreground",
                            )}
                        >
                            <ListTree className="h-3.5 w-3.5" />
                            目录
                        </button>
                        <button
                            type="button"
                            onClick={() => setTab("bookmarks")}
                            aria-pressed={tab === "bookmarks"}
                            className={cn(
                                "inline-flex flex-1 items-center justify-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-semibold transition",
                                tab === "bookmarks"
                                    ? "bg-primary text-primary-foreground shadow-sm"
                                    : "text-muted-foreground hover:text-foreground",
                            )}
                        >
                            <Bookmark className="h-3.5 w-3.5" />
                            书签
                            {bookmarks.length > 0 && (
                                <span
                                    className={cn(
                                        "rounded-full px-1.5 text-[10px]",
                                        tab === "bookmarks"
                                            ? "bg-primary-foreground/20"
                                            : "bg-muted",
                                    )}
                                >
                                    {bookmarks.length}
                                </span>
                            )}
                        </button>
                    </div>
                </div>

                {tab === "toc" && (
                    <div className="px-4 pt-3">
                        <div className="flex items-center gap-2 rounded-full border border-border/70 bg-background/60 px-3 py-1.5 text-xs text-muted-foreground focus-within:border-primary/40 focus-within:ring-2 focus-within:ring-primary/10">
                            <Search className="h-3.5 w-3.5 shrink-0" />
                            <input
                                value={filterText}
                                onChange={(event) =>
                                    setFilterText(event.target.value)
                                }
                                placeholder="过滤章节标题…"
                                aria-label="过滤章节"
                                className="h-6 min-w-0 flex-1 bg-transparent text-xs text-foreground outline-none placeholder:text-muted-foreground"
                            />
                            {filterText && (
                                <button
                                    type="button"
                                    onClick={() => setFilterText("")}
                                    aria-label="清空章节过滤"
                                    className="rounded-full p-0.5 hover:bg-muted hover:text-foreground"
                                >
                                    <X className="h-3 w-3" />
                                </button>
                            )}
                        </div>
                    </div>
                )}

                <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-4 pt-3">
                    {tab === "toc" ? (
                        visibleChapters.length > 0 ? (
                            <div className="space-y-0.5">
                                <TocNodes
                                    nodes={visibleChapters}
                                    depth={0}
                                    collapsedIds={collapsedIds}
                                    currentChapterId={currentChapterId}
                                    onToggle={toggleCollapsed}
                                    onSelect={onSelectChapter}
                                />
                            </div>
                        ) : (
                            <div className="mx-1 mt-4 rounded-2xl border border-dashed border-border/70 bg-background/45 px-3 py-5 text-center text-xs leading-5 text-muted-foreground">
                                {normalizedQuery
                                    ? "没有标题包含这组关键词的章节。"
                                    : "这本书还没有生成目录。"}
                            </div>
                        )
                    ) : bookmarks.length > 0 ? (
                        <div className="space-y-2">
                            {bookmarks.map((bookmark, index) => {
                                const chapterTitle =
                                    chapterTitles.get(bookmark.chapter_id) ??
                                    `章节 ${bookmark.chapter_id}`
                                return (
                                    <div
                                        key={`${bookmark.chapter_id}-${bookmark.block_id}-${bookmark.created_at ?? index}`}
                                        className="group flex items-start gap-1 rounded-2xl border border-border/60 bg-background/55 p-1.5 transition hover:border-primary/30 hover:bg-primary/[0.035]"
                                    >
                                        <button
                                            type="button"
                                            onClick={() =>
                                                onSelectBookmark(bookmark)
                                            }
                                            className="min-w-0 flex-1 rounded-xl px-2 py-1.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                                        >
                                            <span className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wide text-primary/75">
                                                <Bookmark className="h-3 w-3 shrink-0" />
                                                <span className="truncate">
                                                    {chapterTitle}
                                                </span>
                                            </span>
                                            <span className="mt-1 line-clamp-2 block text-xs leading-5 text-foreground/85">
                                                {bookmark.label ||
                                                    bookmark.note ||
                                                    `段落 ${bookmark.block_id}`}
                                            </span>
                                        </button>
                                        <button
                                            type="button"
                                            onClick={() =>
                                                onDeleteBookmark(bookmark)
                                            }
                                            aria-label="删除书签"
                                            title="删除书签"
                                            className="mt-1 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-muted-foreground/60 transition hover:bg-destructive/10 hover:text-destructive"
                                        >
                                            <Trash2 className="h-3.5 w-3.5" />
                                        </button>
                                    </div>
                                )
                            })}
                        </div>
                    ) : (
                        <div className="mx-1 mt-4 flex flex-col items-center rounded-2xl border border-dashed border-border/70 bg-background/45 px-3 py-7 text-center">
                            <Bookmark className="h-5 w-5 text-muted-foreground/60" />
                            <p className="mt-2 text-xs font-medium text-foreground/80">
                                还没有书签
                            </p>
                            <p className="mt-1 text-[11px] leading-5 text-muted-foreground">
                                在阅读控制栏点击书签按钮，即可收藏当前段落。
                            </p>
                        </div>
                    )}
                </div>
                </aside>
            )}
        </>
    )
}

function TocNodes({
    nodes,
    depth,
    collapsedIds,
    currentChapterId,
    onToggle,
    onSelect,
}: {
    nodes: ReaderChapterNode[]
    depth: number
    collapsedIds: Set<number>
    currentChapterId: number | null
    onToggle: (chapterId: number) => void
    onSelect: (chapterId: number) => void
}) {
    return (
        <>
            {nodes.map((node) => {
                const hasChildren = (node.children ?? []).length > 0
                const collapsed = collapsedIds.has(node.id)
                const active = currentChapterId === node.id
                const translationDot = translationDotMeta(
                    node.translation_status,
                )
                return (
                    <div key={node.id}>
                        <div
                            className={cn(
                                "flex items-center gap-0.5 rounded-xl transition",
                                active
                                    ? "bg-primary/10 text-primary"
                                    : "text-foreground/80 hover:bg-background/70",
                            )}
                            style={{ paddingLeft: `${Math.min(depth, 7) * 12}px` }}
                        >
                            {hasChildren ? (
                                <button
                                    type="button"
                                    onClick={() => onToggle(node.id)}
                                    aria-label={
                                        collapsed
                                            ? `展开 ${node.title}`
                                            : `折叠 ${node.title}`
                                    }
                                    aria-expanded={!collapsed}
                                    className="inline-flex h-7 w-6 shrink-0 items-center justify-center rounded-lg text-muted-foreground/70 transition hover:bg-background/80 hover:text-foreground"
                                >
                                    {collapsed ? (
                                        <ChevronRight className="h-3.5 w-3.5" />
                                    ) : (
                                        <ChevronDown className="h-3.5 w-3.5" />
                                    )}
                                </button>
                            ) : (
                                <span className="h-7 w-6 shrink-0" />
                            )}
                            <button
                                type="button"
                                onClick={() => onSelect(node.id)}
                                aria-current={active ? "location" : undefined}
                                className="flex min-w-0 flex-1 items-center gap-2 rounded-lg py-1.5 pr-2 text-left text-[13px] leading-5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                            >
                                <span
                                    role="img"
                                    aria-label={`翻译状态：${translationDot.title}`}
                                    title={translationDot.title}
                                    className={cn(
                                        "h-1.5 w-1.5 shrink-0 rounded-full",
                                        translationDot.className,
                                    )}
                                />
                                <span
                                    className={cn(
                                        "min-w-0 flex-1 truncate",
                                        active && "font-semibold",
                                    )}
                                >
                                    {node.title}
                                </span>
                                {typeof node.block_count === "number" &&
                                    node.block_count > 0 && (
                                        <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground/60">
                                            {node.block_count}
                                        </span>
                                    )}
                            </button>
                        </div>
                        {hasChildren && !collapsed && (
                            <TocNodes
                                nodes={node.children}
                                depth={depth + 1}
                                collapsedIds={collapsedIds}
                                currentChapterId={currentChapterId}
                                onToggle={onToggle}
                                onSelect={onSelect}
                            />
                        )}
                    </div>
                )
            })}
        </>
    )
}

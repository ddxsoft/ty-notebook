"use client";

import * as React from "react";
import {
    AlignLeft,
    ArrowDown,
    ArrowUp,
    BookOpen,
    ChevronLeft,
    ChevronRight,
    FileText,
    Layers,
    Paperclip,
    Plus,
    Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type {
    BookRead,
    BookSourceRead,
    ChapterNodeKind,
    ChapterOutlineItem,
    ChapterReorderItem,
} from "@/lib/api/books";
import { chapterStatusMeta, nodeKindMeta } from "./book-meta";
import { BookBiblePanel } from "./book-bible-panel";
import { BookSourcesPanel } from "./book-sources-panel";

type Outline = ChapterOutlineItem[];

export interface BinderProps {
    book: BookRead;
    outline: Outline;
    activeChapterId: number | null;
    collapsed: boolean;
    onToggleCollapsed: () => void;
    onSelectChapter: (chapterId: number) => void;
    onCreateChapter: (nodeKind: ChapterNodeKind) => void;
    onReorder: (items: ChapterReorderItem[]) => void;
    onDeleteChapter: (chapter: ChapterOutlineItem) => void;
    busy?: boolean;
    /** v0.4.0 M2: 真相库 tab wiring (kept optional for M1 callers/tests). */
    onBookUpdated?: (book: BookRead) => void;
    onOpenStyleGuide?: () => void;
    onError?: (message: string) => void;
    /** v0.4.0 M3: 素材箱 wiring (optional for M1 callers/tests). */
    sourcesRefreshToken?: number;
    onInsertSourceCitation?: (source: BookSourceRead) => void;
    onOpenCitation?: (citationKey: string) => void;
}

type BinderTab = "outline" | "bible" | "sources";

function cloneOutline(nodes: Outline): Outline {
    return nodes.map((node) => ({
        ...node,
        children: cloneOutline(node.children ?? []),
    }));
}

function resyncLevels(
    nodes: Outline,
    level = 1,
    parentId: number | null = null,
): void {
    for (const node of nodes) {
        node.level = level;
        node.parent_id = parentId;
        resyncLevels(node.children ?? [], level + 1, node.id);
    }
}

interface LocatedNode {
    siblings: Outline;
    index: number;
    parent: ChapterOutlineItem | null;
}

function findNode(
    nodes: Outline,
    id: number,
    parent: ChapterOutlineItem | null = null,
): LocatedNode | null {
    for (let index = 0; index < nodes.length; index += 1) {
        const node = nodes[index];
        if (node.id === id) {
            return { siblings: nodes, index, parent };
        }
        const found = findNode(node.children ?? [], id, node);
        if (found) {
            return found;
        }
    }
    return null;
}

function subtreeHeight(node: ChapterOutlineItem): number {
    const children = node.children ?? [];
    if (children.length === 0) {
        return 1;
    }
    return 1 + Math.max(...children.map(subtreeHeight));
}

function containsNode(node: ChapterOutlineItem, targetId: number): boolean {
    if (node.id === targetId) {
        return true;
    }
    return (node.children ?? []).some((child) => containsNode(child, targetId));
}

function sameReorderPlan(
    before: ChapterReorderItem[],
    after: ChapterReorderItem[],
): boolean {
    if (before.length !== after.length) {
        return false;
    }
    return before.every(
        (item, index) =>
            item.id === after[index].id &&
            (item.parent_id ?? null) === (after[index].parent_id ?? null),
    );
}

export function flattenForReorder(nodes: Outline): ChapterReorderItem[] {
    const items: ChapterReorderItem[] = [];
    for (const node of nodes) {
        items.push({ id: node.id, parent_id: node.parent_id ?? null });
        items.push(...flattenForReorder(node.children ?? []));
    }
    return items;
}

export function applyOutlineMove(
    outline: Outline,
    chapterId: number,
    action: "up" | "down" | "promote" | "demote",
): Outline {
    const tree = cloneOutline(outline);
    resyncLevels(tree);
    const located = findNode(tree, chapterId);
    if (!located) {
        return tree;
    }
    const { siblings, index, parent } = located;
    const node = siblings[index];

    if (action === "up" && index > 0) {
        siblings.splice(index, 1);
        siblings.splice(index - 1, 0, node);
    } else if (action === "down" && index < siblings.length - 1) {
        siblings.splice(index, 1);
        siblings.splice(index + 1, 0, node);
    } else if (action === "promote" && parent) {
        const parentLocated = findNode(tree, parent.id);
        if (!parentLocated) {
            return tree;
        }
        siblings.splice(index, 1);
        parentLocated.siblings.splice(parentLocated.index + 1, 0, node);
    } else if (action === "demote" && index > 0) {
        const target = siblings[index - 1];
        if ((target.level ?? 1) + subtreeHeight(node) > 3) {
            return tree;
        }
        siblings.splice(index, 1);
        target.children = [...(target.children ?? []), node];
    } else {
        return tree;
    }

    resyncLevels(tree);
    return tree;
}

export function applyOutlineDragMove(
    outline: Outline,
    draggedId: number,
    targetId: number,
    position: "before" | "after" | "inside" = "before",
): Outline {
    if (draggedId === targetId) {
        return cloneOutline(outline);
    }
    const tree = cloneOutline(outline);
    resyncLevels(tree);
    const draggedLocated = findNode(tree, draggedId);
    if (!draggedLocated) {
        return tree;
    }
    const draggedNode = draggedLocated.siblings[draggedLocated.index];
    if (containsNode(draggedNode, targetId)) {
        return tree;
    }

    const targetBeforeRemoval = findNode(tree, targetId);
    if (!targetBeforeRemoval) {
        return tree;
    }
    const targetNode =
        targetBeforeRemoval.siblings[targetBeforeRemoval.index];
    const destParentLevel =
        position === "inside"
            ? (targetNode.level ?? 1)
            : (targetBeforeRemoval.parent?.level ?? 0);
    if (destParentLevel + subtreeHeight(draggedNode) > 3) {
        return tree;
    }

    draggedLocated.siblings.splice(draggedLocated.index, 1);
    const targetLocated = findNode(tree, targetId);
    if (!targetLocated) {
        return cloneOutline(outline);
    }

    if (position === "inside") {
        const host = targetLocated.siblings[targetLocated.index];
        host.children = [...(host.children ?? []), draggedNode];
    } else {
        const insertIndex =
            position === "after"
                ? targetLocated.index + 1
                : targetLocated.index;
        targetLocated.siblings.splice(insertIndex, 0, draggedNode);
    }

    resyncLevels(tree);
    return tree;
}

const NODE_ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
    frontmatter: BookOpen,
    part: Layers,
    chapter: FileText,
    section: AlignLeft,
    appendix: Paperclip,
};

interface BinderRowProps {
    node: ChapterOutlineItem;
    activeChapterId: number | null;
    draggedId: number | null;
    dragOverId: number | null;
    busy: boolean;
    onSelectChapter: (chapterId: number) => void;
    onMove: (chapterId: number, action: "up" | "down" | "promote" | "demote") => void;
    onDragStartNode: (chapterId: number) => void;
    onDragOverNode: (chapterId: number) => void;
    onDropOnNode: (targetId: number) => void;
    onDragEndNode: () => void;
    onDeleteChapter: (chapter: ChapterOutlineItem) => void;
    depth: number;
}

function BinderRow({
    node,
    activeChapterId,
    draggedId,
    dragOverId,
    busy,
    onSelectChapter,
    onMove,
    onDragStartNode,
    onDragOverNode,
    onDropOnNode,
    onDragEndNode,
    onDeleteChapter,
    depth,
}: BinderRowProps) {
    const statusMeta = chapterStatusMeta(node.status);
    const kindMeta = nodeKindMeta(node.node_kind);
    const Icon = NODE_ICONS[node.node_kind] ?? FileText;
    const active = node.id === activeChapterId;
    const isDropTarget = dragOverId === node.id && draggedId !== node.id;

    return (
        <li>
            <div
                draggable={!busy}
                onDragStart={(event) => {
                    event.dataTransfer.effectAllowed = "move";
                    event.dataTransfer.setData("text/plain", String(node.id));
                    onDragStartNode(node.id);
                }}
                onDragOver={(event) => {
                    event.preventDefault();
                    event.dataTransfer.dropEffect = "move";
                    onDragOverNode(node.id);
                }}
                onDrop={(event) => {
                    event.preventDefault();
                    onDropOnNode(node.id);
                }}
                onDragEnd={onDragEndNode}
                className={cn(
                    "group flex items-center gap-1 rounded-xl border px-1 py-1 transition",
                    isDropTarget
                        ? "border-primary bg-primary/15"
                        : active
                          ? "border-primary/40 bg-primary/10"
                          : "border-transparent hover:border-border/60 hover:bg-muted/40",
                )}
                style={{ marginLeft: `${Math.max(0, depth) * 10}px` }}
            >
                <button
                    type="button"
                    onClick={() => onSelectChapter(node.id)}
                    aria-current={active ? "true" : undefined}
                    className="flex min-w-0 flex-1 items-center gap-1.5 px-1 py-0.5 text-left"
                >
                    <Icon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                    <span
                        aria-hidden="true"
                        title={`${kindMeta.label} · ${statusMeta.label}`}
                        className={cn(
                            "h-1.5 w-1.5 shrink-0 rounded-full",
                            statusMeta.dotClass,
                        )}
                    />
                    <span
                        className={cn(
                            "truncate text-xs",
                            active
                                ? "font-semibold text-primary"
                                : "text-foreground",
                        )}
                    >
                        {node.title}
                    </span>
                </button>
                <span className="shrink-0 text-[10px] text-muted-foreground">
                    {node.word_count > 0
                        ? node.word_count.toLocaleString("zh-CN")
                        : ""}
                </span>
                <div className="flex shrink-0 items-center opacity-0 transition group-hover:opacity-100 group-focus-within:opacity-100">
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="h-5 w-5 rounded-full"
                        aria-label={`上移 ${node.title}`}
                        onClick={() => onMove(node.id, "up")}
                    >
                        <ArrowUp className="h-3 w-3" />
                    </Button>
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="h-5 w-5 rounded-full"
                        aria-label={`下移 ${node.title}`}
                        onClick={() => onMove(node.id, "down")}
                    >
                        <ArrowDown className="h-3 w-3" />
                    </Button>
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="h-5 w-5 rounded-full"
                        aria-label={`升级 ${node.title}`}
                        onClick={() => onMove(node.id, "promote")}
                    >
                        <ChevronLeft className="h-3 w-3" />
                    </Button>
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="h-5 w-5 rounded-full"
                        aria-label={`降级 ${node.title}`}
                        onClick={() => onMove(node.id, "demote")}
                    >
                        <ChevronRight className="h-3 w-3" />
                    </Button>
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="h-5 w-5 rounded-full text-muted-foreground hover:text-destructive"
                        aria-label={`删除 ${node.title}`}
                        onClick={() => onDeleteChapter(node)}
                    >
                        <Trash2 className="h-3 w-3" />
                    </Button>
                </div>
            </div>
            {(node.children ?? []).length > 0 ? (
                <ul className="mt-0.5 space-y-0.5">
                    {(node.children ?? []).map((child) => (
                        <BinderRow
                            key={child.id}
                            node={child}
                            activeChapterId={activeChapterId}
                            draggedId={draggedId}
                            dragOverId={dragOverId}
                            busy={busy}
                            onSelectChapter={onSelectChapter}
                            onMove={onMove}
                            onDragStartNode={onDragStartNode}
                            onDragOverNode={onDragOverNode}
                            onDropOnNode={onDropOnNode}
                            onDragEndNode={onDragEndNode}
                            onDeleteChapter={onDeleteChapter}
                            depth={depth + 1}
                        />
                    ))}
                </ul>
            ) : null}
        </li>
    );
}

export function BookBinderSidebar({
    book,
    outline,
    activeChapterId,
    collapsed,
    onToggleCollapsed,
    onSelectChapter,
    onCreateChapter,
    onReorder,
    onDeleteChapter,
    busy = false,
    onBookUpdated,
    onOpenStyleGuide,
    onError,
    sourcesRefreshToken,
    onInsertSourceCitation,
    onOpenCitation,
}: BinderProps) {
    const [draggedId, setDraggedId] = React.useState<number | null>(null);
    const [dragOverId, setDragOverId] = React.useState<number | null>(null);
    const [tab, setTab] = React.useState<BinderTab>("outline");

    const commitIfChanged = (next: Outline) => {
        const beforePlan = flattenForReorder(outline);
        const afterPlan = flattenForReorder(next);
        if (!sameReorderPlan(beforePlan, afterPlan)) {
            onReorder(afterPlan);
        }
    };

    const handleMove = (
        chapterId: number,
        action: "up" | "down" | "promote" | "demote",
    ) => {
        commitIfChanged(applyOutlineMove(outline, chapterId, action));
    };

    const handleDropOnNode = (targetId: number) => {
        if (draggedId != null && draggedId !== targetId) {
            commitIfChanged(
                applyOutlineDragMove(outline, draggedId, targetId, "before"),
            );
        }
        setDraggedId(null);
        setDragOverId(null);
    };

    const target = Number(book.target_word_count ?? 0);
    const total = Number(book.total_word_count ?? 0);
    const percent =
        target > 0 ? Math.max(0, Math.min(100, Math.round((total / target) * 100))) : 0;

    if (collapsed) {
        return (
            <aside className="flex w-10 shrink-0 flex-col items-center gap-2 rounded-2xl border border-border/70 bg-card/40 py-2">
                <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-7 w-7 rounded-full"
                    aria-label="展开大纲面板"
                    onClick={onToggleCollapsed}
                >
                    <ChevronRight className="h-4 w-4" />
                </Button>
                <span className="rotate-180 text-[10px] uppercase tracking-[0.2em] text-muted-foreground [writing-mode:vertical-rl]">
                    目录大纲
                </span>
            </aside>
        );
    }

    return (
        <aside className="flex w-[280px] shrink-0 flex-col gap-2 rounded-2xl border border-border/70 bg-card/40 p-2.5">
            <div className="flex items-center justify-between gap-2 px-1">
                <div className="flex gap-1 rounded-full border border-border/60 bg-background/60 p-0.5">
                    <button
                        type="button"
                        aria-pressed={tab === "outline"}
                        onClick={() => setTab("outline")}
                        className={cn(
                            "rounded-full px-2.5 py-0.5 text-[11px] transition",
                            tab === "outline"
                                ? "bg-primary/10 font-semibold text-primary"
                                : "text-muted-foreground",
                        )}
                    >
                        目录大纲
                    </button>
                    <button
                        type="button"
                        aria-pressed={tab === "bible"}
                        onClick={() => setTab("bible")}
                        className={cn(
                            "rounded-full px-2.5 py-0.5 text-[11px] transition",
                            tab === "bible"
                                ? "bg-primary/10 font-semibold text-primary"
                                : "text-muted-foreground",
                        )}
                    >
                        真相库
                    </button>
                    <button
                        type="button"
                        aria-pressed={tab === "sources"}
                        onClick={() => setTab("sources")}
                        className={cn(
                            "rounded-full px-2.5 py-0.5 text-[11px] transition",
                            tab === "sources"
                                ? "bg-primary/10 font-semibold text-primary"
                                : "text-muted-foreground",
                        )}
                    >
                        素材箱
                    </button>
                </div>
                <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-6 w-6 rounded-full"
                    aria-label={
                        tab === "outline"
                            ? "收起大纲面板"
                            : tab === "bible"
                              ? "收起真相库面板"
                              : "收起素材箱面板"
                    }
                    onClick={onToggleCollapsed}
                >
                    <ChevronLeft className="h-3.5 w-3.5" />
                </Button>
            </div>

            {tab === "bible" ? (
                <BookBiblePanel
                    book={book}
                    onBookUpdated={onBookUpdated ?? (() => {})}
                    onOpenStyleGuide={onOpenStyleGuide ?? (() => {})}
                    onError={onError}
                />
            ) : tab === "sources" ? (
                <BookSourcesPanel
                    bookId={book.id}
                    searchSpaceId={book.search_space_id}
                    chapterId={activeChapterId}
                    refreshToken={sourcesRefreshToken}
                    onInsertSourceCitation={onInsertSourceCitation}
                    onOpenCitation={onOpenCitation}
                    onError={onError}
                />
            ) : (
                <>
            <div className="flex items-center gap-1 px-0.5">
                <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-7 flex-1 gap-1 rounded-full px-2 text-[11px]"
                    disabled={busy}
                    onClick={() => onCreateChapter("part")}
                >
                    <Plus className="h-3 w-3" />
                    新建卷
                </Button>
                <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-7 flex-1 gap-1 rounded-full px-2 text-[11px]"
                    disabled={busy}
                    onClick={() => onCreateChapter("chapter")}
                >
                    <Plus className="h-3 w-3" />
                    新建章
                </Button>
                <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-7 flex-1 gap-1 rounded-full px-2 text-[11px]"
                    disabled={busy}
                    onClick={() => onCreateChapter("section")}
                >
                    <Plus className="h-3 w-3" />
                    新建节
                </Button>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
                {outline.length === 0 ? (
                    <p className="rounded-xl border border-dashed border-border/70 bg-background/40 p-3 text-[11px] leading-5 text-muted-foreground">
                        还没有大纲。先「新建卷」搭结构，再在卷下新建章。
                    </p>
                ) : (
                    <ul className="space-y-0.5">
                        {outline.map((node) => (
                            <BinderRow
                                key={node.id}
                                node={node}
                                activeChapterId={activeChapterId}
                                draggedId={draggedId}
                                dragOverId={dragOverId}
                                busy={busy}
                                onSelectChapter={onSelectChapter}
                                onMove={handleMove}
                                onDragStartNode={setDraggedId}
                                onDragOverNode={setDragOverId}
                                onDropOnNode={handleDropOnNode}
                                onDragEndNode={() => {
                                    setDraggedId(null);
                                    setDragOverId(null);
                                }}
                                onDeleteChapter={onDeleteChapter}
                                depth={0}
                            />
                        ))}
                    </ul>
                )}
            </div>

            <div className="space-y-1 rounded-xl border border-border/60 bg-background/40 px-2.5 py-2">
                <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                    <span>全书进度</span>
                    <span>
                        {total.toLocaleString("zh-CN")} /{" "}
                        {target.toLocaleString("zh-CN")} 字
                    </span>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
                    <div
                        className="h-full rounded-full bg-primary"
                        style={{ width: `${percent}%` }}
                        aria-hidden="true"
                    />
                </div>
                <p className="text-[10px] text-muted-foreground">
                    {book.total_chapters} 章 · 已完成 {percent}%
                </p>
            </div>
                </>
            )}
        </aside>
    );
}

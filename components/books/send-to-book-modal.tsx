"use client";

import * as React from "react";
import Link from "next/link";
import { BookPlus, ChevronDown, Loader2, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
    createBookSource,
    getBookChapters,
    getBooks,
    type BookRead,
    type BookSourceDraftInput,
    type BookSourceRead,
    type ChapterOutlineItem,
    type SourceUsageRole,
} from "@/lib/api";

export type SendToBookInitialSource = BookSourceDraftInput;

export interface SendToBookModalProps {
    open: boolean;
    searchSpaceId: number | null;
    initialSource: SendToBookInitialSource;
    onClose: () => void;
    onSaved?: (source: BookSourceRead) => void;
}

const USAGE_ROLES: Array<{ value: SourceUsageRole; label: string }> = [
    { value: "evidence", label: "论据 / 证据" },
    { value: "quote", label: "直接引用" },
    { value: "background", label: "背景资料" },
    { value: "counterpoint", label: "反方观点" },
];

function flattenChapters(
    nodes: ChapterOutlineItem[],
    depth = 0,
): Array<{ node: ChapterOutlineItem; depth: number }> {
    const items: Array<{ node: ChapterOutlineItem; depth: number }> = [];
    for (const node of nodes) {
        items.push({ node, depth });
        items.push(...flattenChapters(node.children ?? [], depth + 1));
    }
    return items;
}

export function SendToBookModal({
    open,
    searchSpaceId,
    initialSource,
    onClose,
    onSaved,
}: SendToBookModalProps) {
    const {
        source_type,
        source_ref_id,
        citation_key,
        title: initialTitle,
        excerpt: initialExcerpt,
        locator,
        author_note,
    } = initialSource;

    const [books, setBooks] = React.useState<BookRead[]>([]);
    const [bookId, setBookId] = React.useState<number | null>(null);
    const [chapters, setChapters] = React.useState<ChapterOutlineItem[]>([]);
    const [chapterId, setChapterId] = React.useState<string>("");
    const [title, setTitle] = React.useState(initialTitle);
    const [excerpt, setExcerpt] = React.useState(initialExcerpt);
    const [usageRole, setUsageRole] =
        React.useState<SourceUsageRole>("evidence");
    const [note, setNote] = React.useState(author_note ?? "");
    const [loadingBooks, setLoadingBooks] = React.useState(false);
    const [saving, setSaving] = React.useState(false);
    const [error, setError] = React.useState<string | null>(null);

    React.useEffect(() => {
        if (!open) {
            return;
        }
        setTitle(initialTitle);
        setExcerpt(initialExcerpt);
        setNote(author_note ?? "");
        setUsageRole("evidence");
        setChapterId("");
        setError(null);
    }, [open, initialTitle, initialExcerpt, author_note]);

    React.useEffect(() => {
        if (!open || !searchSpaceId) {
            setBooks([]);
            setBookId(null);
            return;
        }
        let cancelled = false;
        setLoadingBooks(true);
        setError(null);
        getBooks(searchSpaceId)
            .then((result) => {
                if (cancelled) {
                    return;
                }
                setBooks(result.items);
                setBookId((current) => current ?? result.items[0]?.id ?? null);
            })
            .catch((err: unknown) => {
                if (!cancelled) {
                    setError(
                        err instanceof Error
                            ? err.message
                            : "无法读取当前空间的书目",
                    );
                }
            })
            .finally(() => {
                if (!cancelled) {
                    setLoadingBooks(false);
                }
            });
        return () => {
            cancelled = true;
        };
    }, [open, searchSpaceId]);

    React.useEffect(() => {
        if (!open || bookId == null) {
            setChapters([]);
            return;
        }
        let cancelled = false;
        getBookChapters(bookId)
            .then((tree) => {
                if (!cancelled) {
                    setChapters(tree);
                }
            })
            .catch(() => {
                if (!cancelled) {
                    setChapters([]);
                }
            });
        return () => {
            cancelled = true;
        };
    }, [open, bookId]);

    if (!open) {
        return null;
    }

    const flatChapters = flattenChapters(chapters);

    const submit = async (event: React.FormEvent) => {
        event.preventDefault();
        if (bookId == null) {
            setError("请先选择一本文稿。");
            return;
        }
        if (!title.trim()) {
            setError("素材标题不能为空。");
            return;
        }
        setSaving(true);
        setError(null);
        try {
            const saved = await createBookSource(bookId, {
                chapter_id: chapterId ? Number(chapterId) : null,
                source_type,
                source_ref_id: source_ref_id ?? null,
                citation_key: citation_key ?? null,
                title: title.trim(),
                excerpt: excerpt.trim(),
                locator: locator ?? null,
                usage_role: usageRole,
                author_note: note.trim() || null,
            });
            onSaved?.(saved);
            onClose();
        } catch (err: unknown) {
            setError(
                err instanceof Error ? err.message : "加入书稿素材失败，请重试。",
            );
        } finally {
            setSaving(false);
        }
    };

    return (
        <div
            className="fixed inset-0 z-[60] flex items-center justify-center bg-black/45 p-4 backdrop-blur-sm"
            onClick={onClose}
        >
            <form
                role="dialog"
                aria-modal="true"
                aria-label="加入书稿素材"
                onClick={(event) => event.stopPropagation()}
                onSubmit={(event) => void submit(event)}
                className="max-h-[90vh] w-full max-w-lg space-y-3 overflow-y-auto rounded-3xl border border-border/70 bg-background p-5 shadow-2xl"
            >
                <div className="flex items-start justify-between gap-2">
                    <div>
                        <h2 className="flex items-center gap-1.5 font-display text-lg text-foreground">
                            <BookPlus className="h-4 w-4 text-primary" />
                            加入书稿素材
                        </h2>
                        <p className="mt-0.5 text-[11px] text-muted-foreground">
                            素材会进入所选章节或全书公共素材箱，随时可引用与验签。
                        </p>
                    </div>
                    <button
                        type="button"
                        aria-label="关闭加入素材"
                        onClick={onClose}
                        className="rounded-full p-1 text-muted-foreground transition hover:text-foreground"
                    >
                        <X className="h-3.5 w-3.5" />
                    </button>
                </div>

                <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-muted-foreground">
                    <span className="rounded-full border border-border/70 bg-muted/40 px-2 py-0.5">
                        素材类型 {source_type}
                    </span>
                    <span className="rounded-full border border-border/70 bg-muted/40 px-2 py-0.5">
                        引用键 {citation_key ?? "保存后自动生成"}
                    </span>
                </div>

                {loadingBooks ? (
                    <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        正在读取书目…
                    </p>
                ) : books.length === 0 ? (
                    <div className="space-y-2 rounded-2xl border border-dashed border-border/70 bg-muted/20 p-3 text-xs text-muted-foreground">
                        <p>当前空间还没有书稿，先创建一本再收藏素材。</p>
                        <Link
                            href="/books"
                            className="inline-flex h-8 items-center rounded-full bg-primary px-3 text-[11px] font-semibold text-primary-foreground"
                        >
                            前往书架创建
                        </Link>
                    </div>
                ) : (
                    <>
                        <label className="block space-y-1">
                            <span className="text-[11px] font-semibold text-muted-foreground">
                                书目
                            </span>
                            <select
                                aria-label="选择书目"
                                value={bookId ?? ""}
                                onChange={(event) =>
                                    setBookId(Number(event.target.value))
                                }
                                className="h-9 w-full rounded-xl border border-border/70 bg-background px-2 text-xs"
                            >
                                {books.map((book) => (
                                    <option key={book.id} value={book.id}>
                                        {book.title}
                                    </option>
                                ))}
                            </select>
                        </label>

                        <label className="block space-y-1">
                            <span className="text-[11px] font-semibold text-muted-foreground">
                                章节
                            </span>
                            <select
                                aria-label="选择章节"
                                value={chapterId}
                                onChange={(event) =>
                                    setChapterId(event.target.value)
                                }
                                className="h-9 w-full rounded-xl border border-border/70 bg-background px-2 text-xs"
                            >
                                <option value="">全书公共素材箱</option>
                                {flatChapters.map(({ node, depth }) => (
                                    <option key={node.id} value={node.id}>
                                        {"　".repeat(depth)}
                                        {node.title}
                                    </option>
                                ))}
                            </select>
                        </label>

                        <label className="block space-y-1">
                            <span className="text-[11px] font-semibold text-muted-foreground">
                                标题
                            </span>
                            <input
                                aria-label="素材标题"
                                value={title}
                                onChange={(event) => setTitle(event.target.value)}
                                className="h-9 w-full rounded-xl border border-border/70 bg-background px-2.5 text-xs"
                            />
                        </label>

                        <label className="block space-y-1">
                            <span className="text-[11px] font-semibold text-muted-foreground">
                                摘录
                            </span>
                            <textarea
                                aria-label="素材摘录"
                                value={excerpt}
                                onChange={(event) => setExcerpt(event.target.value)}
                                rows={4}
                                className="w-full resize-y rounded-xl border border-border/70 bg-background px-2.5 py-2 text-xs leading-5"
                            />
                        </label>

                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                            <label className="block space-y-1">
                                <span className="text-[11px] font-semibold text-muted-foreground">
                                    用途
                                </span>
                                <select
                                    aria-label="素材用途"
                                    value={usageRole}
                                    onChange={(event) =>
                                        setUsageRole(
                                            event.target.value as SourceUsageRole,
                                        )
                                    }
                                    className="h-9 w-full rounded-xl border border-border/70 bg-background px-2 text-xs"
                                >
                                    {USAGE_ROLES.map((role) => (
                                        <option key={role.value} value={role.value}>
                                            {role.label}
                                        </option>
                                    ))}
                                </select>
                            </label>
                            <label className="block space-y-1">
                                <span className="text-[11px] font-semibold text-muted-foreground">
                                    作者批注
                                </span>
                                <input
                                    aria-label="作者批注"
                                    value={note}
                                    onChange={(event) => setNote(event.target.value)}
                                    className="h-9 w-full rounded-xl border border-border/70 bg-background px-2.5 text-xs"
                                />
                            </label>
                        </div>
                    </>
                )}

                {error ? (
                    <p role="alert" className="text-[11px] text-destructive">
                        {error}
                    </p>
                ) : null}

                <div className="flex items-center justify-end gap-2 pt-1">
                    <Button
                        type="button"
                        variant="outline"
                        className="h-8 rounded-full text-xs"
                        onClick={onClose}
                    >
                        取消
                    </Button>
                    <Button
                        type="submit"
                        className="h-8 gap-1 rounded-full text-xs"
                        disabled={saving || bookId == null || books.length === 0}
                    >
                        {saving ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                            <ChevronDown className="h-3.5 w-3.5 -rotate-90" />
                        )}
                        加入素材
                    </Button>
                </div>
            </form>
        </div>
    );
}

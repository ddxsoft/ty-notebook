"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import {
    BookOpen,
    Loader2,
    Pencil,
    PenTool,
    Plus,
    Search,
    Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
    deleteBook,
    getBooks,
    getBookTemplates,
    getWritingStatus,
    updateBook,
    type BookRead,
    type BookTemplate,
    type BookType,
    type WritingStatusResponse,
} from "@/lib/api";
import { CreateBookModal } from "./create-book-modal";
import {
    BOOK_TYPE_META,
    BOOK_TYPE_ORDER,
    bookStatusMeta,
    bookTypeMeta,
} from "./book-meta";

interface BooksShelfProps {
    searchSpaceId: number | null;
}

type TypeFilter = BookType | "all";

const TYPE_FILTERS: Array<{ key: TypeFilter; label: string }> = [
    { key: "all", label: "全部" },
    ...BOOK_TYPE_ORDER.map((key) => ({
        key,
        label: BOOK_TYPE_META[key].shortLabel,
    })),
];

function formatNumber(value: number | null | undefined): string {
    return Number(value ?? 0).toLocaleString("zh-CN");
}

function progressPercent(book: BookRead): number {
    const target = Number(book.target_word_count ?? 0);
    if (!Number.isFinite(target) || target <= 0) {
        return 0;
    }
    const total = Number(book.total_word_count ?? 0);
    return Math.max(0, Math.min(100, Math.round((total / target) * 100)));
}

function updatedLabel(book: BookRead): string {
    const raw = book.updated_at ?? book.created_at;
    if (!raw) {
        return "尚无编辑记录";
    }
    const date = new Date(raw);
    if (Number.isNaN(date.getTime())) {
        return "尚无编辑记录";
    }
    return `更新于 ${date.toLocaleDateString("zh-CN")}`;
}

interface EditState {
    book: BookRead;
    title: string;
    subtitle: string;
    author: string;
    targetWordCount: string;
}

export function BooksShelf({ searchSpaceId }: BooksShelfProps) {
    const router = useRouter();
    const [status, setStatus] = React.useState<WritingStatusResponse | null>(
        null,
    );
    const [statusError, setStatusError] = React.useState<string | null>(null);
    const [books, setBooks] = React.useState<BookRead[]>([]);
    const [loading, setLoading] = React.useState(false);
    const [loadError, setLoadError] = React.useState<string | null>(null);
    const [typeFilter, setTypeFilter] = React.useState<TypeFilter>("all");
    const [query, setQuery] = React.useState("");
    const [templates, setTemplates] = React.useState<BookTemplate[]>([]);
    const [createOpen, setCreateOpen] = React.useState(false);
    const [edit, setEdit] = React.useState<EditState | null>(null);
    const [editSaving, setEditSaving] = React.useState(false);
    const [editError, setEditError] = React.useState<string | null>(null);
    const [deleteTarget, setDeleteTarget] = React.useState<BookRead | null>(
        null,
    );
    const [deleting, setDeleting] = React.useState(false);

    React.useEffect(() => {
        let cancelled = false;
        setStatusError(null);
        void getWritingStatus()
            .then((next) => {
                if (!cancelled) {
                    setStatus(next);
                }
            })
            .catch(() => {
                if (!cancelled) {
                    setStatusError("无法读取书籍写作引擎状态");
                    setStatus(null);
                }
            });
        return () => {
            cancelled = true;
        };
    }, []);

    const enabled = Boolean(status?.enabled);

    React.useEffect(() => {
        if (!enabled || searchSpaceId === null) {
            return;
        }
        let cancelled = false;
        setLoading(true);
        setLoadError(null);
        void getBooks(searchSpaceId)
            .then((response) => {
                if (!cancelled) {
                    setBooks(response.items ?? []);
                }
            })
            .catch((error: unknown) => {
                if (!cancelled) {
                    setBooks([]);
                    setLoadError(
                        error instanceof Error
                            ? error.message
                            : "书架加载失败",
                    );
                }
            })
            .finally(() => {
                if (!cancelled) {
                    setLoading(false);
                }
            });
        return () => {
            cancelled = true;
        };
    }, [enabled, searchSpaceId]);

    const loadTemplates = React.useCallback(async () => {
        if (templates.length > 0) {
            return;
        }
        try {
            const specs = await getBookTemplates();
            setTemplates(specs);
        } catch {
            setTemplates([]);
        }
    }, [templates.length]);

    const openCreate = () => {
        setCreateOpen(true);
        void loadTemplates();
    };

    const handleCreated = (book: BookRead) => {
        setCreateOpen(false);
        setBooks((current) => [book, ...current]);
        router.push(`/books/${book.id}`);
    };

    const openEdit = (book: BookRead) => {
        setEditError(null);
        setEdit({
            book,
            title: book.title,
            subtitle: book.subtitle ?? "",
            author: book.author ?? "",
            targetWordCount: String(book.target_word_count ?? 50000),
        });
    };

    const handleSaveEdit = async (event: React.FormEvent<HTMLFormElement>) => {
        event.preventDefault();
        if (!edit || editSaving) {
            return;
        }
        const title = edit.title.trim();
        if (!title) {
            setEditError("书名不能为空");
            return;
        }
        const words = Number.parseInt(edit.targetWordCount, 10);
        if (!Number.isFinite(words) || words <= 0) {
            setEditError("目标字数必须是正整数");
            return;
        }
        setEditSaving(true);
        setEditError(null);
        try {
            const updated = await updateBook(edit.book.id, {
                title,
                subtitle: edit.subtitle.trim() || null,
                author: edit.author.trim() || null,
                target_word_count: words,
            });
            setBooks((current) =>
                current.map((item) =>
                    item.id === updated.id ? updated : item,
                ),
            );
            setEdit(null);
        } catch (error) {
            setEditError(
                error instanceof Error ? error.message : "更新书籍失败",
            );
        } finally {
            setEditSaving(false);
        }
    };

    const handleDelete = async () => {
        if (!deleteTarget || deleting) {
            return;
        }
        setDeleting(true);
        try {
            await deleteBook(deleteTarget.id);
            setBooks((current) =>
                current.filter((book) => book.id !== deleteTarget.id),
            );
            setDeleteTarget(null);
        } catch (error) {
            setLoadError(
                error instanceof Error ? error.message : "删除书籍失败",
            );
        } finally {
            setDeleting(false);
        }
    };

    const visibleBooks = React.useMemo(() => {
        const keyword = query.trim().toLowerCase();
        return books.filter((book) => {
            if (typeFilter !== "all" && book.book_type !== typeFilter) {
                return false;
            }
            if (keyword && !book.title.toLowerCase().includes(keyword)) {
                return false;
            }
            return true;
        });
    }, [books, query, typeFilter]);

    if (statusError) {
        return (
            <div className="flex min-h-0 flex-1 items-center justify-center">
                <div className="max-w-md rounded-3xl border border-amber-500/30 bg-amber-500/10 p-8 text-center">
                    <p className="font-display text-lg text-foreground">
                        无法连接写作引擎
                    </p>
                    <p className="mt-2 text-sm text-muted-foreground">
                        {statusError}
                    </p>
                </div>
            </div>
        );
    }

    if (!status) {
        return (
            <div className="flex min-h-0 flex-1 items-center justify-center gap-2 text-sm text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin text-primary" />
                正在连接写作引擎…
            </div>
        );
    }

    if (!status.enabled) {
        return (
            <div className="flex min-h-0 flex-1 items-center justify-center px-4">
                <div className="max-w-lg rounded-3xl border border-border/70 bg-card/70 p-8 text-center shadow-sm">
                    <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-muted text-muted-foreground">
                        <BookOpen className="h-6 w-6" />
                    </div>
                    <p className="mt-4 font-display text-lg text-foreground">
                        书籍写作模块已关闭
                    </p>
                    <p className="mt-2 text-sm leading-6 text-muted-foreground">
                        管理员已通过 WRITING_ENABLED 关闭书籍写作。既有的书稿数据不会被删除，
                        重新开启后即可继续写作；阅读器、问答与知识库功能不受影响。
                    </p>
                </div>
            </div>
        );
    }

    return (
        <div className="flex min-h-0 flex-1 flex-col gap-4">
            <div className="flex flex-wrap items-end justify-between gap-3">
                <div>
                    <p className="text-[10px] font-semibold uppercase tracking-[0.24em] text-primary">
                        Writing Studio
                    </p>
                    <h1 className="mt-0.5 flex items-center gap-2 font-display text-2xl text-foreground">
                        <PenTool className="h-5 w-5 text-primary" />
                        我的书架
                    </h1>
                    <p className="mt-1 text-xs text-muted-foreground">
                        共 {books.length} 本书 · 累计{" "}
                        {formatNumber(
                            books.reduce(
                                (sum, book) =>
                                    sum + Number(book.total_word_count ?? 0),
                                0,
                            ),
                        )}{" "}
                        字
                    </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                    <div className="relative">
                        <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                        <input
                            value={query}
                            onChange={(event) => setQuery(event.target.value)}
                            placeholder="搜索书名"
                            aria-label="搜索书名"
                            className="h-9 w-44 rounded-full border border-border/70 bg-background pl-8 pr-3 text-xs outline-none focus:border-primary/60"
                        />
                    </div>
                    <Button
                        type="button"
                        className="h-9 gap-1.5 rounded-full px-4 text-xs"
                        onClick={openCreate}
                    >
                        <Plus className="h-3.5 w-3.5" />
                        新建书籍
                    </Button>
                </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
                {TYPE_FILTERS.map((item) => {
                    const active = typeFilter === item.key;
                    return (
                        <button
                            key={item.key}
                            type="button"
                            aria-pressed={active}
                            onClick={() => setTypeFilter(item.key)}
                            className={cn(
                                "rounded-full border px-3 py-1 text-xs font-semibold transition",
                                active
                                    ? "border-primary/40 bg-primary/10 text-primary"
                                    : "border-border/70 bg-card/50 text-muted-foreground hover:text-foreground",
                            )}
                        >
                            {item.label}
                        </button>
                    );
                })}
            </div>

            {loadError ? (
                <p
                    role="alert"
                    className="rounded-2xl border border-destructive/30 bg-destructive/10 px-4 py-3 text-xs text-destructive"
                >
                    {loadError}
                </p>
            ) : null}

            {loading ? (
                <div className="flex flex-1 items-center justify-center gap-2 text-sm text-muted-foreground">
                    <Loader2 className="h-4 w-4 animate-spin text-primary" />
                    正在加载书架…
                </div>
            ) : visibleBooks.length === 0 ? (
                <div className="flex flex-1 items-center justify-center">
                    <div className="max-w-md rounded-3xl border border-dashed border-border/70 bg-card/50 p-8 text-center">
                        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-primary/10 text-primary">
                            <BookOpen className="h-6 w-6" />
                        </div>
                        <p className="mt-4 font-display text-lg text-foreground">
                            {books.length === 0
                                ? "书架还空着"
                                : "没有符合条件的书籍"}
                        </p>
                        <p className="mt-2 text-sm leading-6 text-muted-foreground">
                            {books.length === 0
                                ? "从非虚构专著、技术书、学术教材或小说模板开始，建立第一卷与第一章。"
                                : "换个书型筛选或清空搜索关键词再试。"}
                        </p>
                        {books.length === 0 ? (
                            <Button
                                type="button"
                                className="mt-4 gap-1.5 rounded-full"
                                onClick={openCreate}
                            >
                                <Plus className="h-3.5 w-3.5" />
                                创建第一本书
                            </Button>
                        ) : null}
                    </div>
                </div>
            ) : (
                <div className="grid min-h-0 flex-1 content-start gap-3 overflow-y-auto pb-2 sm:grid-cols-2 xl:grid-cols-3">
                    {visibleBooks.map((book) => {
                        const typeMeta = bookTypeMeta(book.book_type);
                        const statusMeta = bookStatusMeta(book.status);
                        const percent = progressPercent(book);
                        return (
                            <article
                                key={book.id}
                                aria-label={`书籍 ${book.title}`}
                                className="group flex flex-col gap-3 rounded-3xl border border-border/70 bg-card/60 p-4 shadow-sm transition hover:border-primary/40 hover:shadow-md"
                            >
                                <div className="flex items-start justify-between gap-2">
                                    <div className="min-w-0">
                                        <span
                                            className={cn(
                                                "inline-flex rounded-full border px-2 py-0.5 text-[10px] font-semibold",
                                                typeMeta.badgeClass,
                                            )}
                                        >
                                            {typeMeta.label}
                                        </span>
                                        <h2 className="mt-2 truncate font-display text-lg text-foreground">
                                            {book.title}
                                        </h2>
                                        {book.subtitle ? (
                                            <p className="truncate text-xs text-muted-foreground">
                                                {book.subtitle}
                                            </p>
                                        ) : null}
                                    </div>
                                    <span
                                        className={cn(
                                            "shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold",
                                            statusMeta.badgeClass,
                                        )}
                                    >
                                        {statusMeta.label}
                                    </span>
                                </div>

                                <div>
                                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
                                        <div
                                            className="h-full rounded-full bg-primary"
                                            style={{ width: `${percent}%` }}
                                            aria-hidden="true"
                                        />
                                    </div>
                                    <div className="mt-1.5 flex items-center justify-between text-[11px] text-muted-foreground">
                                        <span>
                                            {formatNumber(book.total_word_count)}{" "}
                                            /{" "}
                                            {formatNumber(
                                                book.target_word_count,
                                            )}{" "}
                                            字
                                        </span>
                                        <span>{percent}%</span>
                                    </div>
                                </div>

                                <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                                    <span>{book.total_chapters} 章</span>
                                    <span>{updatedLabel(book)}</span>
                                </div>

                                <div className="mt-auto flex items-center gap-1.5 border-t border-border/60 pt-2.5">
                                    <Button
                                        type="button"
                                        size="sm"
                                        className="h-8 flex-1 rounded-full text-xs"
                                        onClick={() =>
                                            router.push(`/books/${book.id}`)
                                        }
                                    >
                                        进入写作
                                    </Button>
                                    <Button
                                        type="button"
                                        variant="ghost"
                                        size="icon"
                                        className="h-8 w-8 rounded-full"
                                        aria-label={`编辑 ${book.title} 的信息`}
                                        onClick={() => openEdit(book)}
                                    >
                                        <Pencil className="h-3.5 w-3.5" />
                                    </Button>
                                    <Button
                                        type="button"
                                        variant="ghost"
                                        size="icon"
                                        className="h-8 w-8 rounded-full text-destructive hover:text-destructive"
                                        aria-label={`删除 ${book.title}`}
                                        onClick={() => setDeleteTarget(book)}
                                    >
                                        <Trash2 className="h-3.5 w-3.5" />
                                    </Button>
                                </div>
                            </article>
                        );
                    })}
                </div>
            )}

            <CreateBookModal
                open={createOpen}
                searchSpaceId={searchSpaceId}
                templates={templates}
                onClose={() => setCreateOpen(false)}
                onCreated={handleCreated}
            />

            {edit ? (
                <div
                    className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm"
                    onClick={() => setEdit(null)}
                >
                    <form
                        role="dialog"
                        aria-modal="true"
                        aria-label="编辑书籍信息"
                        onSubmit={handleSaveEdit}
                        className="w-full max-w-md space-y-3 rounded-3xl border border-border/70 bg-background p-6 shadow-2xl"
                        onClick={(event) => event.stopPropagation()}
                    >
                        <h2 className="font-display text-lg text-foreground">
                            编辑书籍信息
                        </h2>
                        <div className="space-y-3 text-sm">
                            <div className="space-y-1.5">
                                <label
                                    htmlFor="edit-book-title"
                                    className="text-xs font-semibold text-muted-foreground"
                                >
                                    书名
                                </label>
                                <input
                                    id="edit-book-title"
                                    value={edit.title}
                                    onChange={(event) =>
                                        setEdit({
                                            ...edit,
                                            title: event.target.value,
                                        })
                                    }
                                    className="w-full rounded-2xl border border-border/70 bg-background px-3.5 py-2"
                                />
                            </div>
                            <div className="space-y-1.5">
                                <label
                                    htmlFor="edit-book-subtitle"
                                    className="text-xs font-semibold text-muted-foreground"
                                >
                                    副标题
                                </label>
                                <input
                                    id="edit-book-subtitle"
                                    value={edit.subtitle}
                                    onChange={(event) =>
                                        setEdit({
                                            ...edit,
                                            subtitle: event.target.value,
                                        })
                                    }
                                    className="w-full rounded-2xl border border-border/70 bg-background px-3.5 py-2"
                                />
                            </div>
                            <div className="space-y-1.5">
                                <label
                                    htmlFor="edit-book-author"
                                    className="text-xs font-semibold text-muted-foreground"
                                >
                                    作者署名
                                </label>
                                <input
                                    id="edit-book-author"
                                    value={edit.author}
                                    onChange={(event) =>
                                        setEdit({
                                            ...edit,
                                            author: event.target.value,
                                        })
                                    }
                                    className="w-full rounded-2xl border border-border/70 bg-background px-3.5 py-2"
                                />
                            </div>
                            <div className="space-y-1.5">
                                <label
                                    htmlFor="edit-book-words"
                                    className="text-xs font-semibold text-muted-foreground"
                                >
                                    目标字数
                                </label>
                                <input
                                    id="edit-book-words"
                                    type="number"
                                    min={1000}
                                    step={1000}
                                    value={edit.targetWordCount}
                                    onChange={(event) =>
                                        setEdit({
                                            ...edit,
                                            targetWordCount: event.target.value,
                                        })
                                    }
                                    className="w-full rounded-2xl border border-border/70 bg-background px-3.5 py-2"
                                />
                            </div>
                        </div>
                        {editError ? (
                            <p
                                role="alert"
                                className="text-xs text-destructive"
                            >
                                {editError}
                            </p>
                        ) : null}
                        <div className="flex justify-end gap-2 pt-1">
                            <Button
                                type="button"
                                variant="outline"
                                className="rounded-full"
                                onClick={() => setEdit(null)}
                            >
                                取消
                            </Button>
                            <Button
                                type="submit"
                                className="rounded-full"
                                disabled={editSaving}
                            >
                                {editSaving ? "保存中…" : "保存"}
                            </Button>
                        </div>
                    </form>
                </div>
            ) : null}

            {deleteTarget ? (
                <div
                    className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm"
                    onClick={() => setDeleteTarget(null)}
                >
                    <div
                        role="dialog"
                        aria-modal="true"
                        aria-label="删除书籍确认"
                        className="w-full max-w-sm space-y-3 rounded-3xl border border-border/70 bg-background p-6 text-center shadow-2xl"
                        onClick={(event) => event.stopPropagation()}
                    >
                        <p className="font-display text-lg text-foreground">
                            删除《{deleteTarget.title}》？
                        </p>
                        <p className="text-xs leading-5 text-muted-foreground">
                            该书目的全部章节、快照与设定将一并删除，且无法恢复。
                        </p>
                        <div className="flex justify-center gap-2 pt-1">
                            <Button
                                type="button"
                                variant="outline"
                                className="rounded-full"
                                onClick={() => setDeleteTarget(null)}
                            >
                                取消
                            </Button>
                            <Button
                                type="button"
                                variant="destructive"
                                className="rounded-full"
                                disabled={deleting}
                                onClick={handleDelete}
                            >
                                {deleting ? "删除中…" : "确认删除"}
                            </Button>
                        </div>
                    </div>
                </div>
            ) : null}
        </div>
    );
}

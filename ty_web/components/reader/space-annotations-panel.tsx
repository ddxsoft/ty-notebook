"use client";

import * as React from "react";
import Link from "next/link";
import {
    AlertTriangle,
    BookOpen,
    BookPlus,
    Highlighter,
    Loader2,
    Search,
    Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { SendToBookModal } from "@/components/books/send-to-book-modal";
import { cn } from "@/lib/utils";
import {
    deleteReaderAnnotation,
    getSpaceAnnotations,
    type BookSourceDraftInput,
    type ReaderAnnotationRead,
} from "@/lib/api";
import {
    ANNOTATION_COLOR_META,
    ANNOTATION_KIND_LIST,
    ANNOTATION_KIND_MAP,
    annotationToBookSource,
} from "./annotation-meta";

export interface SpaceAnnotationsPanelProps {
    searchSpaceId: number | null;
}

const PAGE_SIZE = 30;

function readerAnnotationHref(ann: ReaderAnnotationRead): string {
    const params = new URLSearchParams();
    if (ann.chapter_id !== null) params.set("chapter", String(ann.chapter_id));
    if (ann.block_id !== null) params.set("block", String(ann.block_id));
    params.set("annotation", String(ann.id));
    return `/reader/${ann.reader_item_id}?${params.toString()}`;
}

export function SpaceAnnotationsPanel({
    searchSpaceId,
}: SpaceAnnotationsPanelProps) {
    const [items, setItems] = React.useState<ReaderAnnotationRead[]>([]);
    const [total, setTotal] = React.useState(0);
    const [loading, setLoading] = React.useState(false);
    const [error, setError] = React.useState<string | null>(null);
    const [kind, setKind] = React.useState("");
    const [tag, setTag] = React.useState("");
    const [query, setQuery] = React.useState("");
    const [offset, setOffset] = React.useState(0);
    const [sendToBook, setSendToBook] =
        React.useState<BookSourceDraftInput | null>(null);

    React.useEffect(() => {
        if (!searchSpaceId) {
            setItems([]);
            setTotal(0);
            return;
        }
        let cancelled = false;
        setLoading(true);
        setError(null);
        void getSpaceAnnotations(searchSpaceId, {
            kind: kind || undefined,
            tag: tag.trim() || undefined,
            q: query.trim() || undefined,
            limit: PAGE_SIZE,
            offset,
        })
            .then((res) => {
                if (cancelled) return;
                setItems(res.items);
                setTotal(res.total);
            })
            .catch((err: unknown) => {
                if (!cancelled) {
                    setError(
                        err instanceof Error
                            ? err.message
                            : "加载空间批注卡片失败",
                    );
                }
            })
            .finally(() => {
                if (!cancelled) setLoading(false);
            });
        return () => {
            cancelled = true;
        };
    }, [searchSpaceId, kind, tag, query, offset]);

    const handleDelete = async (annotationId: number) => {
        try {
            await deleteReaderAnnotation(annotationId);
            setItems((prev) => prev.filter((item) => item.id !== annotationId));
            setTotal((prev) => Math.max(0, prev - 1));
        } catch (err) {
            setError(err instanceof Error ? err.message : "删除批注失败");
        }
    };

    const hasPrev = offset > 0;
    const hasNext = offset + PAGE_SIZE < total;

    return (
        <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-border/70 bg-card/80 p-3">
                <div className="relative min-w-[200px] flex-1">
                    <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                    <input
                        type="search"
                        value={query}
                        onChange={(e) => {
                            setOffset(0);
                            setQuery(e.target.value);
                        }}
                        placeholder="跨书搜索批注、摘录或标签…"
                        className="w-full rounded-xl border border-border/70 bg-background py-1.5 pl-8 pr-3 text-xs text-foreground focus:border-primary focus:outline-none"
                    />
                </div>
                <select
                    aria-label="按分类筛选"
                    value={kind}
                    onChange={(e) => {
                        setOffset(0);
                        setKind(e.target.value);
                    }}
                    className="rounded-xl border border-border/70 bg-background px-2.5 py-1.5 text-xs text-foreground"
                >
                    <option value="">全部分类</option>
                    {ANNOTATION_KIND_LIST.map((item) => (
                        <option key={item.key} value={item.key}>
                            {item.label}
                        </option>
                    ))}
                </select>
                <input
                    type="text"
                    value={tag}
                    onChange={(e) => {
                        setOffset(0);
                        setTag(e.target.value);
                    }}
                    placeholder="按标签筛选"
                    className="w-32 rounded-xl border border-border/70 bg-background px-2.5 py-1.5 text-xs text-foreground focus:border-primary focus:outline-none"
                />
                <span className="ml-auto text-xs text-muted-foreground">
                    共 {total} 条批注
                </span>
            </div>

            {error && (
                <p className="rounded-xl border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
                    {error}
                </p>
            )}

            {loading ? (
                <div className="flex items-center justify-center py-12 text-xs text-muted-foreground">
                    <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                    正在加载空间批注卡片…
                </div>
            ) : items.length === 0 ? (
                <div className="rounded-2xl border border-dashed border-border/80 bg-card/50 p-10 text-center text-sm text-muted-foreground">
                    <Highlighter className="mx-auto mb-2 h-6 w-6 opacity-60" />
                    暂无符合条件的跨书批注卡片。打开任意书籍划词或点击「高亮批注」即可沉淀。
                </div>
            ) : (
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                    {items.map((ann) => {
                        const colorMeta =
                            ANNOTATION_COLOR_META[ann.color] ??
                            ANNOTATION_COLOR_META.amber;
                        const kindMeta =
                            ANNOTATION_KIND_MAP[ann.kind] ??
                            ANNOTATION_KIND_MAP.note;
                        return (
                            <article
                                key={ann.id}
                                className={cn(
                                    "flex flex-col justify-between rounded-2xl border border-border/70 border-l-4 bg-card/90 p-4 shadow-sm",
                                    colorMeta.borderClass,
                                )}
                            >
                                <div>
                                    <div className="mb-2 flex flex-wrap items-center gap-1.5">
                                        <span
                                            className={cn(
                                                "rounded-full border px-2 py-0.5 text-[10px] font-medium",
                                                kindMeta.badgeClass,
                                            )}
                                        >
                                            {kindMeta.label}
                                        </span>
                                        <span className="text-[10px] text-muted-foreground">
                                            {ann.target_side === "translation"
                                                ? "译文"
                                                : "原文"}
                                        </span>
                                        {ann.is_orphaned && (
                                            <span className="inline-flex items-center gap-0.5 rounded-full border border-amber-400/60 bg-amber-50 px-1.5 py-0.5 text-[10px] text-amber-800">
                                                <AlertTriangle className="h-2.5 w-2.5" />
                                                修订孤立
                                            </span>
                                        )}
                                    </div>

                                    <blockquote className="mb-2 line-clamp-3 border-l-2 border-border/70 pl-2.5 text-xs italic text-foreground/85">
                                        {ann.quote_text}
                                    </blockquote>

                                    {ann.note_text && (
                                        <p className="mb-2 whitespace-pre-wrap text-xs leading-relaxed text-foreground">
                                            {ann.note_text}
                                        </p>
                                    )}

                                    {ann.tags.length > 0 && (
                                        <div className="mb-2 flex flex-wrap gap-1">
                                            {ann.tags.map((t) => (
                                                <span
                                                    key={t}
                                                    className="rounded-full bg-muted px-2 py-0.5 text-[10px] text-muted-foreground"
                                                >
                                                    #{t}
                                                </span>
                                            ))}
                                        </div>
                                    )}
                                </div>

                                <div className="mt-2 flex items-center justify-between gap-2 border-t border-border/50 pt-2.5">
                                    <Link
                                        href={readerAnnotationHref(ann)}
                                        className="inline-flex min-w-0 items-center gap-1 truncate text-xs font-medium text-primary hover:underline"
                                    >
                                        <BookOpen className="h-3.5 w-3.5 shrink-0" />
                                        <span className="truncate">
                                            {ann.item_title || `书目 #${ann.reader_item_id}`}
                                            {ann.chapter_title
                                                ? ` · ${ann.chapter_title}`
                                                : ""}
                                        </span>
                                    </Link>

                                    <div className="flex shrink-0 items-center gap-1">
                                        <button
                                            type="button"
                                            onClick={() =>
                                                setSendToBook(
                                                    annotationToBookSource(ann),
                                                )
                                            }
                                            className="inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-[11px] font-medium text-muted-foreground hover:bg-primary/10 hover:text-primary"
                                        >
                                            <BookPlus className="h-3.5 w-3.5" />
                                            入书稿
                                        </button>
                                        <button
                                            type="button"
                                            aria-label="删除批注"
                                            onClick={() =>
                                                void handleDelete(ann.id)
                                            }
                                            className="inline-flex h-7 w-7 items-center justify-center rounded-full text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                                        >
                                            <Trash2 className="h-3.5 w-3.5" />
                                        </button>
                                    </div>
                                </div>
                            </article>
                        );
                    })}
                </div>
            )}

            {(hasPrev || hasNext) && (
                <div className="flex items-center justify-end gap-2">
                    <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={!hasPrev}
                        onClick={() =>
                            setOffset((prev) => Math.max(0, prev - PAGE_SIZE))
                        }
                    >
                        上一页
                    </Button>
                    <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={!hasNext}
                        onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
                    >
                        下一页
                    </Button>
                </div>
            )}

            {searchSpaceId && (
                <SendToBookModal
                    open={sendToBook !== null}
                    searchSpaceId={searchSpaceId}
                    initialSource={
                        sendToBook ?? {
                            source_type: "reader_annotation",
                            title: "",
                            excerpt: "",
                        }
                    }
                    onClose={() => setSendToBook(null)}
                />
            )}
        </div>
    );
}

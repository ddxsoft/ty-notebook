"use client";

import * as React from "react";
import {
    AlertTriangle,
    BookPlus,
    Highlighter,
    MapPin,
    Pencil,
    Search,
    Trash2,
} from "lucide-react";
import { cn } from "@/lib/utils";
import {
    deleteReaderAnnotation,
    updateReaderAnnotation,
    type BookSourceDraftInput,
    type ReaderAnnotationColor,
    type ReaderAnnotationKind,
    type ReaderAnnotationRead,
    type ReaderItem,
} from "@/lib/api";
import {
    ANNOTATION_COLOR_META,
    ANNOTATION_KIND_LIST,
    ANNOTATION_KIND_MAP,
    annotationToBookSource,
} from "../annotation-meta";
import {
    AnnotationEditorPopover,
    type AnnotationDraftContext,
} from "../annotation-editor-popover";

export interface CompanionAnnotationsTabProps {
    item: ReaderItem;
    currentChapterId: number | null;
    annotations: ReaderAnnotationRead[];
    loading: boolean;
    onJumpToBlock: (chapterId: number | null, blockId: number | null) => void;
    onAnnotationUpdated: (updated: ReaderAnnotationRead) => void;
    onAnnotationDeleted: (annotationId: number) => void;
    onSendToBook?: (source: BookSourceDraftInput) => void;
}

export function CompanionAnnotationsTab({
    item,
    currentChapterId,
    annotations,
    loading,
    onJumpToBlock,
    onAnnotationUpdated,
    onAnnotationDeleted,
    onSendToBook,
}: CompanionAnnotationsTabProps) {
    const [scope, setScope] = React.useState<"book" | "chapter">("book");
    const [kindFilter, setKindFilter] = React.useState<string>("");
    const [query, setQuery] = React.useState("");
    const [editing, setEditing] = React.useState<ReaderAnnotationRead | null>(
        null,
    );
    const [saving, setSaving] = React.useState(false);
    const [error, setError] = React.useState<string | null>(null);

    const filtered = React.useMemo(() => {
        const needle = query.trim().toLowerCase();
        return annotations.filter((ann) => {
            if (
                scope === "chapter" &&
                currentChapterId !== null &&
                ann.chapter_id !== currentChapterId
            ) {
                return false;
            }
            if (kindFilter && ann.kind !== kindFilter) {
                return false;
            }
            if (needle) {
                const hay = [
                    ann.quote_text,
                    ann.note_text,
                    ann.chapter_title ?? "",
                    ...(ann.tags ?? []),
                ]
                    .join(" ")
                    .toLowerCase();
                if (!hay.includes(needle)) return false;
            }
            return true;
        });
    }, [annotations, scope, currentChapterId, kindFilter, query]);

    const handleSaveEdit = async (values: {
        quoteText: string;
        color: ReaderAnnotationColor;
        kind: ReaderAnnotationKind;
        noteText: string;
        tags: string[];
    }) => {
        if (!editing) return;
        setSaving(true);
        setError(null);
        try {
            const updated = await updateReaderAnnotation(editing.id, {
                quote_text: values.quoteText,
                color: values.color,
                kind: values.kind,
                note_text: values.noteText,
                tags: values.tags,
            });
            onAnnotationUpdated(updated);
            setEditing(null);
        } catch (err) {
            setError(err instanceof Error ? err.message : "保存批注失败");
        } finally {
            setSaving(false);
        }
    };

    const handleDelete = async (annotationId: number) => {
        try {
            await deleteReaderAnnotation(annotationId);
            onAnnotationDeleted(annotationId);
        } catch (err) {
            setError(err instanceof Error ? err.message : "删除批注失败");
        }
    };

    const editDraft: AnnotationDraftContext | null = editing
        ? {
              blockId: editing.block_id ?? 0,
              targetSide: editing.target_side,
              targetLang: editing.target_lang,
              translationStyle: editing.translation_style,
              quoteText: editing.quote_text,
              editingAnnotation: editing,
          }
        : null;

    return (
        <div className="flex min-h-0 flex-1 flex-col gap-3">
            <div className="space-y-2">
                <div className="flex items-center gap-1.5">
                    <button
                        type="button"
                        onClick={() => setScope("book")}
                        className={cn(
                            "rounded-full px-2.5 py-1 text-[11px] font-medium transition",
                            scope === "book"
                                ? "bg-primary/15 text-primary"
                                : "text-muted-foreground hover:bg-muted",
                        )}
                    >
                        全书 ({annotations.length})
                    </button>
                    <button
                        type="button"
                        onClick={() => setScope("chapter")}
                        disabled={currentChapterId === null}
                        className={cn(
                            "rounded-full px-2.5 py-1 text-[11px] font-medium transition",
                            scope === "chapter"
                                ? "bg-primary/15 text-primary"
                                : "text-muted-foreground hover:bg-muted",
                        )}
                    >
                        本章
                    </button>
                    <select
                        aria-label="按分类筛选"
                        value={kindFilter}
                        onChange={(e) => setKindFilter(e.target.value)}
                        className="ml-auto rounded-lg border border-border/70 bg-background px-2 py-1 text-[11px] text-foreground"
                    >
                        <option value="">全部分类</option>
                        {ANNOTATION_KIND_LIST.map((k) => (
                            <option key={k.key} value={k.key}>
                                {k.label}
                            </option>
                        ))}
                    </select>
                </div>

                <div className="relative">
                    <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                    <input
                        type="search"
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                        placeholder="搜索批注、摘录或标签…"
                        className="w-full rounded-xl border border-border/70 bg-background/70 py-1.5 pl-8 pr-3 text-xs text-foreground focus:border-primary focus:outline-none"
                    />
                </div>
            </div>

            {error && (
                <p className="rounded-lg border border-destructive/30 bg-destructive/10 px-2.5 py-1.5 text-[11px] text-destructive">
                    {error}
                </p>
            )}

            <div className="min-h-0 flex-1 space-y-2.5 overflow-y-auto pr-0.5">
                {loading ? (
                    <p className="py-6 text-center text-xs text-muted-foreground">
                        正在加载批注卡片…
                    </p>
                ) : filtered.length === 0 ? (
                    <div className="rounded-2xl border border-dashed border-border/80 p-5 text-center text-xs text-muted-foreground">
                        <Highlighter className="mx-auto mb-2 h-5 w-5 opacity-60" />
                        暂无匹配的批注卡片。可在正文中划词或点击段落工具条「高亮批注」创建。
                    </div>
                ) : (
                    filtered.map((ann) => {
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
                                    "rounded-xl border border-border/70 border-l-4 bg-background/80 p-3 text-xs shadow-sm",
                                    colorMeta.borderClass,
                                )}
                            >
                                <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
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

                                <blockquote className="mb-1.5 line-clamp-3 border-l-2 border-border/70 pl-2 text-[11px] italic text-foreground/85">
                                    {ann.quote_text}
                                </blockquote>

                                {ann.note_text && (
                                    <p className="mb-2 whitespace-pre-wrap text-xs text-foreground">
                                        {ann.note_text}
                                    </p>
                                )}

                                {ann.tags.length > 0 && (
                                    <div className="mb-2 flex flex-wrap gap-1">
                                        {ann.tags.map((tag) => (
                                            <span
                                                key={tag}
                                                className="rounded-full bg-muted px-2 py-0.5 text-[10px] text-muted-foreground"
                                            >
                                                #{tag}
                                            </span>
                                        ))}
                                    </div>
                                )}

                                <div className="flex items-center justify-between gap-1 border-t border-border/50 pt-2">
                                    {!ann.is_orphaned && ann.block_id !== null ? (
                                        <button
                                            type="button"
                                            onClick={() =>
                                                onJumpToBlock(
                                                    ann.chapter_id,
                                                    ann.block_id,
                                                )
                                            }
                                            className="inline-flex items-center gap-1 text-[10px] font-medium text-primary hover:underline"
                                        >
                                            <MapPin className="h-3 w-3" />
                                            {ann.chapter_title || "定位段落"}
                                        </button>
                                    ) : (
                                        <span className="text-[10px] text-muted-foreground">
                                            原段落已变更
                                        </span>
                                    )}

                                    <div className="flex items-center gap-1">
                                        {onSendToBook && (
                                            <button
                                                type="button"
                                                aria-label="收入书稿素材"
                                                title="收入书稿素材"
                                                onClick={() =>
                                                    onSendToBook(
                                                        annotationToBookSource(
                                                            ann,
                                                            item.title,
                                                        ),
                                                    )
                                                }
                                                className="inline-flex h-6 items-center gap-1 rounded-full px-2 text-[10px] font-medium text-muted-foreground hover:bg-primary/10 hover:text-primary"
                                            >
                                                <BookPlus className="h-3 w-3" />
                                                入书稿
                                            </button>
                                        )}
                                        <button
                                            type="button"
                                            aria-label="编辑批注"
                                            onClick={() => setEditing(ann)}
                                            className="inline-flex h-6 w-6 items-center justify-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground"
                                        >
                                            <Pencil className="h-3 w-3" />
                                        </button>
                                        <button
                                            type="button"
                                            aria-label="删除批注"
                                            onClick={() =>
                                                void handleDelete(ann.id)
                                            }
                                            className="inline-flex h-6 w-6 items-center justify-center rounded-full text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                                        >
                                            <Trash2 className="h-3 w-3" />
                                        </button>
                                    </div>
                                </div>
                            </article>
                        );
                    })
                )}
            </div>

            <AnnotationEditorPopover
                open={editing !== null}
                draft={editDraft}
                submitting={saving}
                error={error}
                onClose={() => setEditing(null)}
                onSubmit={handleSaveEdit}
            />
        </div>
    );
}

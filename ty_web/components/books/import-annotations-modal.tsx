"use client";

import * as React from "react";
import { Highlighter, Loader2, Search, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
    createBookSource,
    getSpaceAnnotations,
    type ReaderAnnotationRead,
    type SourceUsageRole,
} from "@/lib/api";
import {
    ANNOTATION_KIND_LIST,
    ANNOTATION_KIND_MAP,
    annotationToBookSource,
} from "@/components/reader/annotation-meta";

export interface ImportAnnotationsModalProps {
    open: boolean;
    searchSpaceId: number;
    bookId: number;
    chapterId: number | null;
    onClose: () => void;
    onImported: () => void;
}

export function ImportAnnotationsModal({
    open,
    searchSpaceId,
    bookId,
    chapterId,
    onClose,
    onImported,
}: ImportAnnotationsModalProps) {
    const [items, setItems] = React.useState<ReaderAnnotationRead[]>([]);
    const [loading, setLoading] = React.useState(false);
    const [kind, setKind] = React.useState("");
    const [query, setQuery] = React.useState("");
    const [selectedIds, setSelectedIds] = React.useState<Set<number>>(
        new Set(),
    );
    const [usageRole, setUsageRole] =
        React.useState<SourceUsageRole>("evidence");
    const [bindToChapter, setBindToChapter] = React.useState(true);
    const [importing, setImporting] = React.useState(false);
    const [error, setError] = React.useState<string | null>(null);

    React.useEffect(() => {
        if (!open) return;
        setSelectedIds(new Set());
        setError(null);
        let cancelled = false;
        setLoading(true);
        void getSpaceAnnotations(searchSpaceId, {
            kind: kind || undefined,
            q: query.trim() || undefined,
            limit: 60,
        })
            .then((res) => {
                if (!cancelled) setItems(res.items);
            })
            .catch((err: unknown) => {
                if (!cancelled) {
                    setError(
                        err instanceof Error ? err.message : "加载阅读批注失败",
                    );
                }
            })
            .finally(() => {
                if (!cancelled) setLoading(false);
            });
        return () => {
            cancelled = true;
        };
    }, [open, searchSpaceId, kind, query]);

    if (!open) return null;

    const toggleId = (id: number) => {
        setSelectedIds((prev) => {
            const next = new Set(prev);
            if (next.has(id)) next.delete(id);
            else next.add(id);
            return next;
        });
    };

    const handleImport = async () => {
        const chosen = items.filter((item) => selectedIds.has(item.id));
        if (chosen.length === 0) return;
        setImporting(true);
        setError(null);
        try {
            for (const ann of chosen) {
                const draft = annotationToBookSource(ann);
                await createBookSource(bookId, {
                    ...draft,
                    chapter_id: bindToChapter ? chapterId : null,
                    usage_role: usageRole,
                });
            }
            onImported();
            onClose();
        } catch (err) {
            setError(err instanceof Error ? err.message : "导入批注素材失败");
        } finally {
            setImporting(false);
        }
    };

    return (
        <div
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-[1px]"
            role="dialog"
            aria-modal="true"
            aria-label="从阅读批注导入素材"
        >
            <div className="flex max-h-[82vh] w-full max-w-2xl flex-col rounded-2xl border border-border/80 bg-card p-5 shadow-2xl">
                <div className="mb-3 flex items-center justify-between">
                    <div className="flex items-center gap-2">
                        <Highlighter className="h-4 w-4 text-primary" />
                        <h3 className="font-display text-base font-semibold text-foreground">
                            从阅读批注导入素材
                        </h3>
                    </div>
                    <button
                        type="button"
                        onClick={onClose}
                        aria-label="关闭导入弹窗"
                        className="inline-flex h-7 w-7 items-center justify-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground"
                    >
                        <X className="h-4 w-4" />
                    </button>
                </div>

                <div className="mb-3 flex flex-wrap items-center gap-2">
                    <div className="relative min-w-[180px] flex-1">
                        <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                        <input
                            type="search"
                            value={query}
                            onChange={(e) => setQuery(e.target.value)}
                            placeholder="搜索批注、摘录或标签…"
                            className="w-full rounded-xl border border-border/70 bg-background py-1.5 pl-8 pr-3 text-xs text-foreground"
                        />
                    </div>
                    <select
                        aria-label="批注分类筛选"
                        value={kind}
                        onChange={(e) => setKind(e.target.value)}
                        className="rounded-xl border border-border/70 bg-background px-2.5 py-1.5 text-xs text-foreground"
                    >
                        <option value="">全部分类</option>
                        {ANNOTATION_KIND_LIST.map((k) => (
                            <option key={k.key} value={k.key}>
                                {k.label}
                            </option>
                        ))}
                    </select>
                    <select
                        aria-label="导入用途"
                        value={usageRole}
                        onChange={(e) =>
                            setUsageRole(e.target.value as SourceUsageRole)
                        }
                        className="rounded-xl border border-border/70 bg-background px-2.5 py-1.5 text-xs text-foreground"
                    >
                        <option value="evidence">论据 / 证据</option>
                        <option value="quote">直接引用</option>
                        <option value="background">背景资料</option>
                        <option value="counterpoint">反方观点</option>
                    </select>
                </div>

                {error && (
                    <p className="mb-2 rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-1.5 text-xs text-destructive">
                        {error}
                    </p>
                )}

                <div className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
                    {loading ? (
                        <div className="flex items-center justify-center py-10 text-xs text-muted-foreground">
                            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                            正在加载空间阅读批注…
                        </div>
                    ) : items.length === 0 ? (
                        <p className="py-10 text-center text-xs text-muted-foreground">
                            当前空间暂无可导入的阅读批注卡片。
                        </p>
                    ) : (
                        items.map((ann) => {
                            const checked = selectedIds.has(ann.id);
                            const kindMeta =
                                ANNOTATION_KIND_MAP[ann.kind] ??
                                ANNOTATION_KIND_MAP.note;
                            return (
                                <label
                                    key={ann.id}
                                    className={cn(
                                        "flex cursor-pointer items-start gap-3 rounded-xl border p-3 text-xs transition",
                                        checked
                                            ? "border-primary bg-primary/5"
                                            : "border-border/70 bg-background/70 hover:border-primary/40",
                                    )}
                                >
                                    <input
                                        type="checkbox"
                                        checked={checked}
                                        onChange={() => toggleId(ann.id)}
                                        className="mt-0.5 h-4 w-4 rounded border-border accent-primary"
                                    />
                                    <div className="min-w-0 flex-1">
                                        <div className="mb-1 flex flex-wrap items-center gap-1.5">
                                            <span className="font-medium text-foreground">
                                                {ann.item_title ||
                                                    `书目 #${ann.reader_item_id}`}
                                            </span>
                                            {ann.chapter_title && (
                                                <span className="text-[11px] text-muted-foreground">
                                                    · {ann.chapter_title}
                                                </span>
                                            )}
                                            <span
                                                className={cn(
                                                    "rounded-full border px-1.5 py-0.5 text-[10px]",
                                                    kindMeta.badgeClass,
                                                )}
                                            >
                                                {kindMeta.label}
                                            </span>
                                        </div>
                                        <p className="line-clamp-2 italic text-foreground/80">
                                            {ann.quote_text}
                                        </p>
                                        {ann.note_text && (
                                            <p className="mt-1 text-foreground">
                                                {ann.note_text}
                                            </p>
                                        )}
                                    </div>
                                </label>
                            );
                        })
                    )}
                </div>

                <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-border/60 pt-3">
                    {chapterId !== null ? (
                        <label className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                            <input
                                type="checkbox"
                                checked={bindToChapter}
                                onChange={(e) =>
                                    setBindToChapter(e.target.checked)
                                }
                                className="h-3.5 w-3.5 accent-primary"
                            />
                            绑定到当前章节（取消勾选则存为全书公共素材）
                        </label>
                    ) : (
                        <span className="text-xs text-muted-foreground">
                            将存入全书公共素材箱
                        </span>
                    )}
                    <div className="flex items-center gap-2">
                        <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={onClose}
                            disabled={importing}
                        >
                            取消
                        </Button>
                        <Button
                            type="button"
                            size="sm"
                            disabled={importing || selectedIds.size === 0}
                            onClick={() => void handleImport()}
                        >
                            {importing && (
                                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                            )}
                            导入已选 ({selectedIds.size})
                        </Button>
                    </div>
                </div>
            </div>
        </div>
    );
}

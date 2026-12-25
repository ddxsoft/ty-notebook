"use client";

import * as React from "react";
import {
    AlertTriangle,
    CheckCircle2,
    Loader2,
    MapPin,
    Plus,
    RefreshCw,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
    getBookCitationAudit,
    updateBookSource,
    type BookCitationAuditResponse,
} from "@/lib/api";

export interface CitationAuditPanelProps {
    bookId: number;
    chapterId?: number | null;
    refreshToken?: number;
    onJumpToChapterLine?: (chapterId: number, lineNumber: number) => void;
    onInsertCitationKey?: (citationKey: string) => void;
    onSummaryChange?: (summary: BookCitationAuditResponse["summary"]) => void;
}

export function CitationAuditPanel({
    bookId,
    chapterId = null,
    refreshToken = 0,
    onJumpToChapterLine,
    onInsertCitationKey,
    onSummaryChange,
}: CitationAuditPanelProps) {
    const [report, setReport] =
        React.useState<BookCitationAuditResponse | null>(null);
    const [loading, setLoading] = React.useState(false);
    const [error, setError] = React.useState<string | null>(null);
    const [editingSourceId, setEditingSourceId] = React.useState<number | null>(
        null,
    );
    const [pageInput, setPageInput] = React.useState("");
    const [chapterInput, setChapterInput] = React.useState("");
    const [savingLocator, setSavingLocator] = React.useState(false);

    const reload = React.useCallback(async () => {
        setLoading(true);
        setError(null);
        try {
            const data = await getBookCitationAudit(bookId, chapterId);
            setReport(data);
            onSummaryChange?.(data.summary);
        } catch (err) {
            setError(err instanceof Error ? err.message : "加载引用体检失败");
        } finally {
            setLoading(false);
        }
    }, [bookId, chapterId, onSummaryChange]);

    React.useEffect(() => {
        void reload();
    }, [reload, refreshToken]);

    const handleSaveLocator = async (sourceId: number) => {
        const locator: Record<string, unknown> = {};
        const parsedPage = Number(pageInput.trim());
        if (pageInput.trim() && Number.isInteger(parsedPage) && parsedPage > 0) {
            locator.page_start = parsedPage;
        }
        if (chapterInput.trim()) {
            locator.chapter_title = chapterInput.trim();
        }
        if (Object.keys(locator).length === 0) return;
        setSavingLocator(true);
        try {
            await updateBookSource(bookId, sourceId, { locator });
            setEditingSourceId(null);
            setPageInput("");
            setChapterInput("");
            await reload();
        } catch (err) {
            setError(err instanceof Error ? err.message : "保存定位失败");
        } finally {
            setSavingLocator(false);
        }
    };

    const summary = report?.summary;
    const allClean =
        summary &&
        summary.unresolved_count === 0 &&
        summary.missing_locator_count === 0;

    return (
        <section className="space-y-2.5 rounded-2xl border border-border/70 bg-card/80 p-3 text-xs">
            <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5">
                    {allClean ? (
                        <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                    ) : (
                        <AlertTriangle className="h-3.5 w-3.5 text-amber-600" />
                    )}
                    <h4 className="font-semibold text-foreground">
                        引用与证据链体检
                    </h4>
                </div>
                <Button
                    type="button"
                    size="icon"
                    variant="ghost"
                    className="h-6 w-6"
                    aria-label="刷新引用体检"
                    onClick={() => void reload()}
                    disabled={loading}
                >
                    <RefreshCw
                        className={`h-3 w-3 ${loading ? "animate-spin" : ""}`}
                    />
                </Button>
            </div>

            {error && (
                <p className="rounded-lg bg-destructive/10 px-2 py-1 text-[11px] text-destructive">
                    {error}
                </p>
            )}

            {loading && !report ? (
                <p className="flex items-center gap-1.5 py-2 text-[11px] text-muted-foreground">
                    <Loader2 className="h-3 w-3 animate-spin" />
                    正在体检全书引用…
                </p>
            ) : report ? (
                <div className="space-y-2.5">
                    <div className="flex flex-wrap gap-1.5 text-[10px]">
                        <span className="rounded-full bg-muted px-2 py-0.5 text-muted-foreground">
                            已引用 {report.summary.total_citations} 处
                        </span>
                        <span className="rounded-full bg-amber-500/15 px-2 py-0.5 font-medium text-amber-800 dark:text-amber-200">
                            断链 {report.summary.unresolved_count}
                        </span>
                        <span className="rounded-full bg-sky-500/15 px-2 py-0.5 text-sky-800 dark:text-sky-200">
                            未用素材 {report.summary.unused_sources_count}
                        </span>
                        <span className="rounded-full bg-rose-500/15 px-2 py-0.5 text-rose-800 dark:text-rose-200">
                            缺定位 {report.summary.missing_locator_count}
                        </span>
                    </div>

                    {report.unresolved_handles.length > 0 && (
                        <div className="space-y-1">
                            <p className="text-[10px] font-semibold text-amber-700">
                                断链引用
                            </p>
                            {report.unresolved_handles.map((item, idx) => (
                                <div
                                    key={`${item.key}-${item.chapter_id}-${idx}`}
                                    className="flex items-center justify-between gap-2 rounded-lg border border-amber-400/40 bg-amber-50/60 px-2 py-1.5 dark:bg-amber-500/10"
                                >
                                    <div className="min-w-0">
                                        <span className="font-mono font-semibold text-amber-900 dark:text-amber-200">
                                            {item.key}
                                        </span>
                                        <span className="ml-1.5 text-[10px] text-muted-foreground">
                                            {item.chapter_title} · 第{" "}
                                            {item.line_number} 行
                                        </span>
                                    </div>
                                    {onJumpToChapterLine && (
                                        <Button
                                            type="button"
                                            size="sm"
                                            variant="ghost"
                                            className="h-6 px-2 text-[10px]"
                                            onClick={() =>
                                                onJumpToChapterLine(
                                                    item.chapter_id,
                                                    item.line_number,
                                                )
                                            }
                                        >
                                            跳转修复
                                        </Button>
                                    )}
                                </div>
                            ))}
                        </div>
                    )}

                    {report.unused_sources.length > 0 && (
                        <div className="space-y-1">
                            <p className="text-[10px] font-semibold text-muted-foreground">
                                已绑定但未引用素材
                            </p>
                            {report.unused_sources.slice(0, 6).map((src) => (
                                <div
                                    key={src.source_id}
                                    className="flex items-center justify-between gap-2 rounded-lg border border-border/60 bg-background/70 px-2 py-1.5"
                                >
                                    <span className="truncate text-[11px] text-foreground">
                                        {src.title}
                                    </span>
                                    {onInsertCitationKey && src.citation_key && (
                                        <Button
                                            type="button"
                                            size="sm"
                                            variant="outline"
                                            className="h-6 gap-1 px-2 text-[10px]"
                                            onClick={() =>
                                                onInsertCitationKey(
                                                    src.citation_key,
                                                )
                                            }
                                        >
                                            <Plus className="h-2.5 w-2.5" />
                                            插入引用
                                        </Button>
                                    )}
                                </div>
                            ))}
                        </div>
                    )}

                    {report.missing_locator_citations.length > 0 && (
                        <div className="space-y-1.5">
                            <p className="text-[10px] font-semibold text-rose-700">
                                缺少出处定位
                            </p>
                            {report.missing_locator_citations.map((item) => (
                                <div
                                    key={item.key}
                                    className="space-y-1.5 rounded-lg border border-border/60 bg-background/70 px-2 py-1.5"
                                >
                                    <div className="flex items-center justify-between gap-2">
                                        <span className="truncate text-[11px] text-foreground">
                                            {item.title} ({item.key})
                                        </span>
                                        {item.source_id !== null && (
                                            <Button
                                                type="button"
                                                size="sm"
                                                variant="ghost"
                                                className="h-6 gap-1 px-2 text-[10px]"
                                                onClick={() => {
                                                    setEditingSourceId(
                                                        item.source_id,
                                                    );
                                                    setPageInput("");
                                                    setChapterInput("");
                                                }}
                                            >
                                                <MapPin className="h-2.5 w-2.5" />
                                                补填定位
                                            </Button>
                                        )}
                                    </div>
                                    {editingSourceId === item.source_id &&
                                        item.source_id !== null && (
                                            <div className="flex flex-wrap items-center gap-1.5 pt-1">
                                                <input
                                                    type="number"
                                                    min={1}
                                                    value={pageInput}
                                                    onChange={(e) =>
                                                        setPageInput(
                                                            e.target.value,
                                                        )
                                                    }
                                                    placeholder="页码（如 12）"
                                                    className="w-28 rounded-lg border border-border/70 bg-background px-2 py-1 text-[11px]"
                                                />
                                                <input
                                                    type="text"
                                                    value={chapterInput}
                                                    onChange={(e) =>
                                                        setChapterInput(
                                                            e.target.value,
                                                        )
                                                    }
                                                    placeholder="或章节名"
                                                    className="min-w-[100px] flex-1 rounded-lg border border-border/70 bg-background px-2 py-1 text-[11px]"
                                                />
                                                <Button
                                                    type="button"
                                                    size="sm"
                                                    className="h-6 px-2 text-[10px]"
                                                    disabled={savingLocator}
                                                    onClick={() =>
                                                        void handleSaveLocator(
                                                            item.source_id!,
                                                        )
                                                    }
                                                >
                                                    保存定位
                                                </Button>
                                            </div>
                                        )}
                                </div>
                            ))}
                        </div>
                    )}
                </div>
            ) : null}
        </section>
    );
}

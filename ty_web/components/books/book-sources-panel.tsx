"use client";

import * as React from "react";
import {
    ExternalLink,
    Highlighter,
    Loader2,
    Plus,
    Search,
    ShieldCheck,
    Trash2,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { ImportAnnotationsModal } from "./import-annotations-modal";
import {
    createBookSource,
    deleteBookSource,
    getBookSources,
    type BookSourceRead,
    type SourceUsageRole,
} from "@/lib/api";

export interface BookSourcesPanelProps {
    bookId: number;
    searchSpaceId?: number;
    chapterId: number | null;
    refreshToken?: number;
    onInsertSourceCitation?: (source: BookSourceRead) => void;
    onOpenCitation?: (citationKey: string) => void;
    onError?: (message: string) => void;
}

const USAGE_META: Record<string, { label: string; className: string }> = {
    evidence: {
        label: "论据",
        className: "border-primary/25 bg-primary/10 text-primary",
    },
    quote: {
        label: "引用",
        className: "border-emerald-500/25 bg-emerald-500/10 text-emerald-700",
    },
    background: {
        label: "背景",
        className: "border-border/70 bg-muted/40 text-muted-foreground",
    },
    counterpoint: {
        label: "反方",
        className: "border-amber-500/25 bg-amber-500/10 text-amber-700",
    },
};

export function BookSourcesPanel({
    bookId,
    searchSpaceId,
    chapterId,
    refreshToken = 0,
    onInsertSourceCitation,
    onOpenCitation,
    onError,
}: BookSourcesPanelProps) {
    const [sources, setSources] = React.useState<BookSourceRead[]>([]);
    const [loading, setLoading] = React.useState(false);
    const [query, setQuery] = React.useState("");
    const [scope, setScope] = React.useState<"chapter" | "all">("chapter");
    const [manualOpen, setManualOpen] = React.useState(false);
    const [importAnnotationsOpen, setImportAnnotationsOpen] =
        React.useState(false);
    const [manualTitle, setManualTitle] = React.useState("");
    const [manualExcerpt, setManualExcerpt] = React.useState("");
    const [manualRole, setManualRole] =
        React.useState<SourceUsageRole>("evidence");
    const [saving, setSaving] = React.useState(false);
    const [localError, setLocalError] = React.useState<string | null>(null);

    const reportError = React.useCallback(
        (message: string) => {
            setLocalError(message);
            onError?.(message);
        },
        [onError],
    );

    const reload = React.useCallback(async () => {
        setLoading(true);
        setLocalError(null);
        try {
            const items = await getBookSources(bookId, {
                chapterId: scope === "chapter" ? chapterId : undefined,
                includeBookWide: true,
            });
            setSources(items);
        } catch (err: unknown) {
            const message =
                err instanceof Error ? err.message : "无法读取素材箱";
            reportError(message);
        } finally {
            setLoading(false);
        }
    }, [bookId, chapterId, reportError, scope]);

    React.useEffect(() => {
        void reload();
    }, [reload, refreshToken]);

    const needle = query.trim().toLowerCase();
    const filtered = needle
        ? sources.filter((source) =>
              [source.title, source.excerpt, source.citation_key ?? ""]
                  .join(" ")
                  .toLowerCase()
                  .includes(needle),
          )
        : sources;
    const chapterSources = filtered.filter(
        (source) => source.chapter_id != null,
    );
    const bookWideSources = filtered.filter(
        (source) => source.chapter_id == null,
    );

    const handleDelete = async (source: BookSourceRead) => {
        try {
            await deleteBookSource(bookId, source.id);
            setSources((current) =>
                current.filter((item) => item.id !== source.id),
            );
        } catch (err: unknown) {
            reportError(err instanceof Error ? err.message : "删除素材失败");
        }
    };

    const handleManualSave = async (event: React.FormEvent) => {
        event.preventDefault();
        if (!manualTitle.trim()) {
            reportError("素材标题不能为空。");
            return;
        }
        setSaving(true);
        try {
            const created = await createBookSource(bookId, {
                chapter_id: chapterId,
                source_type: "manual_snippet",
                title: manualTitle.trim(),
                excerpt: manualExcerpt.trim(),
                usage_role: manualRole,
            });
            setSources((current) => [created, ...current]);
            setManualOpen(false);
            setManualTitle("");
            setManualExcerpt("");
            setManualRole("evidence");
        } catch (err: unknown) {
            reportError(err instanceof Error ? err.message : "手动录入失败");
        } finally {
            setSaving(false);
        }
    };

    const renderSource = (source: BookSourceRead) => {
        const meta = USAGE_META[source.usage_role] ?? USAGE_META.background;
        return (
            <li
                key={source.id}
                className="space-y-1.5 rounded-xl border border-border/60 bg-background/60 p-2"
            >
                <div className="flex items-start justify-between gap-1">
                    <p className="min-w-0 flex-1 truncate text-[11px] font-semibold text-foreground">
                        {source.title}
                    </p>
                    <span
                        className={cn(
                            "shrink-0 rounded-full border px-1.5 py-0.5 text-[9px] font-semibold",
                            meta.className,
                        )}
                    >
                        {meta.label}
                    </span>
                </div>
                <p className="line-clamp-2 text-[10px] leading-4 text-muted-foreground">
                    {source.excerpt || "（无摘录）"}
                </p>
                {source.citation_key ? (
                    <p className="truncate font-mono text-[9px] text-muted-foreground">
                        引用键 {source.citation_key}
                    </p>
                ) : null}
                <div className="flex flex-wrap items-center gap-1">
                    <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="h-6 gap-1 rounded-full px-2 text-[10px]"
                        aria-label={`插入引用 ${source.title}`}
                        disabled={!source.citation_key || !onInsertSourceCitation}
                        onClick={() => {
                            if (source.citation_key) {
                                onInsertSourceCitation?.(source);
                            }
                        }}
                    >
                        <Plus className="h-2.5 w-2.5" />
                        插入引用
                    </Button>
                    {onOpenCitation && source.citation_key ? (
                        <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            className="h-6 gap-1 rounded-full px-2 text-[10px]"
                            aria-label={`验签素材 ${source.title}`}
                            onClick={() =>
                                onOpenCitation(String(source.citation_key))
                            }
                        >
                            <ShieldCheck className="h-2.5 w-2.5" />
                            验签
                        </Button>
                    ) : null}
                    {source.locator ? (
                        <span className="inline-flex items-center gap-0.5 text-[9px] text-muted-foreground">
                            <ExternalLink className="h-2.5 w-2.5" />
                            已有定位
                        </span>
                    ) : null}
                    <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        className="ml-auto h-6 w-6 rounded-full text-muted-foreground hover:text-destructive"
                        aria-label={`删除素材 ${source.title}`}
                        onClick={() => void handleDelete(source)}
                    >
                        <Trash2 className="h-2.5 w-2.5" />
                    </Button>
                </div>
            </li>
        );
    };

    return (
        <div className="flex min-h-0 flex-1 flex-col gap-2">
            <div className="relative">
                <Search className="pointer-events-none absolute left-2 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                <input
                    aria-label="搜索素材"
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    placeholder="搜索标题、摘录或引用键"
                    className="h-7 w-full rounded-full border border-border/60 bg-background/70 pl-7 pr-2 text-[10px] outline-none focus:border-primary/40"
                />
            </div>

            <div className="flex items-center gap-1">
                <div className="flex flex-1 rounded-full border border-border/60 bg-background/60 p-0.5">
                    <button
                        type="button"
                        aria-pressed={scope === "chapter"}
                        onClick={() => setScope("chapter")}
                        className={cn(
                            "flex-1 rounded-full px-2 py-0.5 text-[10px] transition",
                            scope === "chapter"
                                ? "bg-primary/10 font-semibold text-primary"
                                : "text-muted-foreground",
                        )}
                    >
                        本章
                    </button>
                    <button
                        type="button"
                        aria-pressed={scope === "all"}
                        onClick={() => setScope("all")}
                        className={cn(
                            "flex-1 rounded-full px-2 py-0.5 text-[10px] transition",
                            scope === "all"
                                ? "bg-primary/10 font-semibold text-primary"
                                : "text-muted-foreground",
                        )}
                    >
                        全书
                    </button>
                </div>
                {typeof searchSpaceId === "number" && (
                    <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="h-7 gap-1 rounded-full px-2 text-[10px]"
                        aria-label="从阅读批注导入"
                        title="从空间阅读批注卡片批量导入"
                        onClick={() => setImportAnnotationsOpen(true)}
                    >
                        <Highlighter className="h-3 w-3" />
                        批注
                    </Button>
                )}
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-7 gap-1 rounded-full px-2 text-[10px]"
                    aria-label="手动录入素材"
                    onClick={() => setManualOpen((value) => !value)}
                >
                    <Plus className="h-3 w-3" />
                    录入
                </Button>
            </div>

            {manualOpen ? (
                <form
                    onSubmit={(event) => void handleManualSave(event)}
                    className="space-y-1.5 rounded-xl border border-border/60 bg-background/60 p-2"
                >
                    <input
                        aria-label="手动素材标题"
                        value={manualTitle}
                        onChange={(event) => setManualTitle(event.target.value)}
                        placeholder="素材标题"
                        className="h-7 w-full rounded-lg border border-border/60 bg-background px-2 text-[10px]"
                    />
                    <textarea
                        aria-label="手动素材摘录"
                        value={manualExcerpt}
                        onChange={(event) => setManualExcerpt(event.target.value)}
                        rows={2}
                        placeholder="摘录内容"
                        className="w-full resize-none rounded-lg border border-border/60 bg-background px-2 py-1 text-[10px]"
                    />
                    <div className="flex items-center gap-1">
                        <select
                            aria-label="手动素材用途"
                            value={manualRole}
                            onChange={(event) =>
                                setManualRole(
                                    event.target.value as SourceUsageRole,
                                )
                            }
                            className="h-6 flex-1 rounded-lg border border-border/60 bg-background px-1 text-[10px]"
                        >
                            <option value="evidence">论据</option>
                            <option value="quote">引用</option>
                            <option value="background">背景</option>
                            <option value="counterpoint">反方</option>
                        </select>
                        <Button
                            type="submit"
                            size="sm"
                            className="h-6 rounded-full px-2 text-[10px]"
                            disabled={saving}
                        >
                            {saving ? "保存中…" : "保存素材"}
                        </Button>
                    </div>
                </form>
            ) : null}

            {localError ? (
                <p role="alert" className="text-[10px] text-destructive">
                    {localError}
                </p>
            ) : null}

            <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
                {loading ? (
                    <p className="flex items-center gap-1.5 p-2 text-[10px] text-muted-foreground">
                        <Loader2 className="h-3 w-3 animate-spin" />
                        正在读取素材…
                    </p>
                ) : filtered.length === 0 ? (
                    <p className="rounded-xl border border-dashed border-border/70 bg-background/40 p-3 text-[10px] leading-5 text-muted-foreground">
                        还没有素材。可在阅读器、笔记或引用抽屉里「加入书稿素材」。
                    </p>
                ) : (
                    <div className="space-y-2">
                        {chapterSources.length > 0 ? (
                            <section className="space-y-1">
                                <h3 className="px-0.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-muted-foreground">
                                    本章
                                </h3>
                                <ul className="space-y-1">
                                    {chapterSources.map(renderSource)}
                                </ul>
                            </section>
                        ) : null}
                        {bookWideSources.length > 0 ? (
                            <section className="space-y-1">
                                <h3 className="px-0.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-muted-foreground">
                                    全书公共
                                </h3>
                                <ul className="space-y-1">
                                    {bookWideSources.map(renderSource)}
                                </ul>
                            </section>
                        ) : null}
                    </div>
                )}
            </div>
            {typeof searchSpaceId === "number" && (
                <ImportAnnotationsModal
                    open={importAnnotationsOpen}
                    searchSpaceId={searchSpaceId}
                    bookId={bookId}
                    chapterId={chapterId}
                    onClose={() => setImportAnnotationsOpen(false)}
                    onImported={() => void reload()}
                />
            )}
        </div>
    );
}

"use client";

import * as React from "react";
import { Camera, History, Loader2, RotateCcw, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
    createChapterSnapshot,
    getChapterSnapshotDiff,
    getChapterSnapshots,
    restoreChapterSnapshot,
    type ChapterRead,
    type SnapshotDiffResponse,
    type SnapshotRead,
} from "@/lib/api";

interface SnapshotDiffModalProps {
    open: boolean;
    bookId: number;
    chapterId: number;
    chapterTitle: string;
    onClose: () => void;
    onRestored: (chapter: ChapterRead) => void;
}

const TRIGGER_META: Record<string, { label: string; badgeClass: string }> = {
    manual: {
        label: "手动存档",
        badgeClass: "border-primary/30 bg-primary/10 text-primary",
    },
    autosave: {
        label: "自动保护",
        badgeClass: "border-border/70 bg-muted text-muted-foreground",
    },
    ai_pre_apply: {
        label: "AI 写入前",
        badgeClass:
            "border-violet-500/30 bg-violet-500/10 text-violet-700 dark:text-violet-300",
    },
    pre_rollback: {
        label: "回滚前",
        badgeClass:
            "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    },
    export: {
        label: "导出封存",
        badgeClass:
            "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
    },
};

function triggerMeta(trigger: string) {
    return (
        TRIGGER_META[trigger] ?? {
            label: trigger,
            badgeClass: "border-border/70 bg-muted text-muted-foreground",
        }
    );
}

function formatTime(value: string | null | undefined): string {
    if (!value) {
        return "";
    }
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) {
        return "";
    }
    return date.toLocaleString("zh-CN", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
    });
}

export function SnapshotDiffModal({
    open,
    bookId,
    chapterId,
    chapterTitle,
    onClose,
    onRestored,
}: SnapshotDiffModalProps) {
    const [snapshots, setSnapshots] = React.useState<SnapshotRead[]>([]);
    const [selectedId, setSelectedId] = React.useState<number | null>(null);
    const [diff, setDiff] = React.useState<SnapshotDiffResponse | null>(null);
    const [label, setLabel] = React.useState("");
    const [loading, setLoading] = React.useState(false);
    const [diffLoading, setDiffLoading] = React.useState(false);
    const [creating, setCreating] = React.useState(false);
    const [restoring, setRestoring] = React.useState(false);
    const [error, setError] = React.useState<string | null>(null);

    const loadSnapshots = React.useCallback(
        async (preferredId?: number) => {
            setLoading(true);
            setError(null);
            try {
                const rows = await getChapterSnapshots(bookId, chapterId);
                setSnapshots(rows);
                setSelectedId((current) => {
                    if (preferredId && rows.some((row) => row.id === preferredId)) {
                        return preferredId;
                    }
                    if (current && rows.some((row) => row.id === current)) {
                        return current;
                    }
                    return rows[0]?.id ?? null;
                });
            } catch (err) {
                setError(
                    err instanceof Error ? err.message : "无法读取快照历史",
                );
            } finally {
                setLoading(false);
            }
        },
        [bookId, chapterId],
    );

    React.useEffect(() => {
        if (!open) {
            return;
        }
        setDiff(null);
        setLabel("");
        setError(null);
        void loadSnapshots();
    }, [open, loadSnapshots]);

    React.useEffect(() => {
        if (!open || selectedId == null) {
            setDiff(null);
            return;
        }
        let cancelled = false;
        setDiffLoading(true);
        setDiff(null);
        void getChapterSnapshotDiff(bookId, chapterId, selectedId)
            .then((response) => {
                if (!cancelled) {
                    setDiff(response);
                }
            })
            .catch((err: unknown) => {
                if (!cancelled) {
                    setError(
                        err instanceof Error ? err.message : "无法读取快照差异",
                    );
                }
            })
            .finally(() => {
                if (!cancelled) {
                    setDiffLoading(false);
                }
            });
        return () => {
            cancelled = true;
        };
    }, [open, selectedId, bookId, chapterId]);

    React.useEffect(() => {
        if (!open) {
            return;
        }
        const handleKeyDown = (event: KeyboardEvent) => {
            if (event.key === "Escape") {
                onClose();
            }
        };
        window.addEventListener("keydown", handleKeyDown);
        return () => window.removeEventListener("keydown", handleKeyDown);
    }, [open, onClose]);

    if (!open) {
        return null;
    }

    const handleCreate = async () => {
        if (creating) {
            return;
        }
        setCreating(true);
        setError(null);
        try {
            const created = await createChapterSnapshot(
                bookId,
                chapterId,
                label.trim() || undefined,
            );
            setLabel("");
            await loadSnapshots(created.id);
        } catch (err) {
            setError(err instanceof Error ? err.message : "创建快照失败");
        } finally {
            setCreating(false);
        }
    };

    const handleRestore = async () => {
        if (selectedId == null || restoring) {
            return;
        }
        setRestoring(true);
        setError(null);
        try {
            const response = await restoreChapterSnapshot(
                bookId,
                chapterId,
                selectedId,
            );
            onRestored(response.chapter);
            onClose();
        } catch (err) {
            setError(err instanceof Error ? err.message : "恢复快照失败");
        } finally {
            setRestoring(false);
        }
    };

    const selected = snapshots.find((row) => row.id === selectedId) ?? null;

    return (
        <div
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-3 backdrop-blur-sm"
            onClick={onClose}
        >
            <div
                role="dialog"
                aria-modal="true"
                aria-label="快照历史"
                className="flex max-h-[88vh] w-full max-w-4xl flex-col overflow-hidden rounded-3xl border border-border/70 bg-background shadow-2xl"
                onClick={(event) => event.stopPropagation()}
            >
                <div className="flex items-start justify-between gap-3 border-b border-border/70 px-5 py-3">
                    <div className="min-w-0">
                        <p className="text-[10px] font-semibold uppercase tracking-[0.2em] text-primary">
                            Snapshot Timeline
                        </p>
                        <h2 className="mt-0.5 flex items-center gap-2 font-display text-lg text-foreground">
                            <History className="h-4 w-4 text-primary" />
                            快照历史
                        </h2>
                        <p className="truncate text-[11px] text-muted-foreground">
                            {chapterTitle}
                        </p>
                    </div>
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8 rounded-full"
                        aria-label="关闭快照历史"
                        onClick={onClose}
                    >
                        <X className="h-4 w-4" />
                    </Button>
                </div>

                <div className="grid min-h-0 flex-1 grid-cols-1 gap-0 md:grid-cols-[minmax(0,15rem)_minmax(0,1fr)]">
                    <div className="flex min-h-0 flex-col gap-2 border-b border-border/60 p-3 md:border-b-0 md:border-r">
                        <div className="flex items-center gap-1">
                            <input
                                value={label}
                                onChange={(event) => setLabel(event.target.value)}
                                aria-label="快照备注"
                                placeholder="为这次存档写个备注"
                                className="h-8 min-w-0 flex-1 rounded-full border border-border/70 bg-background px-3 text-[11px] outline-none focus:border-primary/60"
                            />
                            <Button
                                type="button"
                                size="sm"
                                className="h-8 gap-1 rounded-full px-2.5 text-[11px]"
                                aria-label="立即创建快照"
                                disabled={creating}
                                onClick={handleCreate}
                            >
                                {creating ? (
                                    <Loader2 className="h-3 w-3 animate-spin" />
                                ) : (
                                    <Camera className="h-3 w-3" />
                                )}
                                存档
                            </Button>
                        </div>

                        <div className="min-h-0 flex-1 space-y-1.5 overflow-y-auto pr-0.5">
                            {loading ? (
                                <p className="flex items-center gap-2 px-1 text-[11px] text-muted-foreground">
                                    <Loader2 className="h-3 w-3 animate-spin" />
                                    正在读取快照…
                                </p>
                            ) : snapshots.length === 0 ? (
                                <p className="rounded-xl border border-dashed border-border/70 p-2.5 text-[11px] text-muted-foreground">
                                    还没有快照。先创建一次手动存档，之后就能随时回滚。
                                </p>
                            ) : (
                                snapshots.map((snapshot) => {
                                    const meta = triggerMeta(snapshot.trigger);
                                    const active = snapshot.id === selectedId;
                                    return (
                                        <button
                                            key={snapshot.id}
                                            type="button"
                                            aria-pressed={active}
                                            onClick={() => setSelectedId(snapshot.id)}
                                            className={cn(
                                                "w-full rounded-xl border px-2.5 py-2 text-left transition",
                                                active
                                                    ? "border-primary/40 bg-primary/10"
                                                    : "border-border/70 bg-card/50 hover:bg-muted/40",
                                            )}
                                        >
                                            <div className="flex items-center justify-between gap-2">
                                                <span
                                                    className={cn(
                                                        "rounded-full border px-1.5 py-0.5 text-[10px] font-semibold",
                                                        meta.badgeClass,
                                                    )}
                                                >
                                                    {meta.label}
                                                </span>
                                                <span className="text-[10px] text-muted-foreground">
                                                    v{snapshot.version}
                                                </span>
                                            </div>
                                            {snapshot.label ? (
                                                <p className="mt-1 truncate text-[11px] text-foreground">
                                                    {snapshot.label}
                                                </p>
                                            ) : null}
                                            <p className="mt-0.5 text-[10px] text-muted-foreground">
                                                {snapshot.word_count.toLocaleString(
                                                    "zh-CN",
                                                )}{" "}
                                                字 · {formatTime(snapshot.created_at)}
                                            </p>
                                        </button>
                                    );
                                })
                            )}
                        </div>
                    </div>

                    <div className="flex min-h-0 flex-col">
                        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 px-3 py-2 text-[11px]">
                            <div className="flex items-center gap-2">
                                <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-semibold text-emerald-700 dark:text-emerald-300">
                                    +{diff?.added_lines ?? 0} 行
                                </span>
                                <span className="rounded-full border border-destructive/30 bg-destructive/10 px-2 py-0.5 font-semibold text-destructive">
                                    -{diff?.removed_lines ?? 0} 行
                                </span>
                                <span className="text-muted-foreground">
                                    字数变化{" "}
                                    {(diff?.word_delta ?? 0) > 0 ? "+" : ""}
                                    {diff?.word_delta ?? 0}
                                </span>
                            </div>
                            {selected ? (
                                <span className="text-muted-foreground">
                                    快照 v{selected.version} → 当前 v
                                    {diff?.current_version ?? "-"}
                                </span>
                            ) : null}
                        </div>

                        <div className="min-h-0 flex-1 overflow-auto px-3 py-2">
                            {diffLoading ? (
                                <p className="flex items-center gap-2 text-[11px] text-muted-foreground">
                                    <Loader2 className="h-3 w-3 animate-spin" />
                                    正在计算行级差异…
                                </p>
                            ) : !diff ? (
                                <p className="text-[11px] text-muted-foreground">
                                    选择一个快照查看行级差异。
                                </p>
                            ) : (
                                <ol className="space-y-0.5 font-mono text-[11px] leading-5">
                                    {diff.lines.map((line, index) => (
                                        <li
                                            key={`${index}-${line.op}`}
                                            className={cn(
                                                "flex items-start gap-1.5 rounded px-1.5",
                                                line.op === "insert" &&
                                                    "bg-emerald-500/10 text-emerald-800 dark:text-emerald-200",
                                                line.op === "delete" &&
                                                    "bg-destructive/10 text-destructive",
                                                line.op === "equal" &&
                                                    "text-muted-foreground",
                                            )}
                                        >
                                            <span className="w-4 shrink-0 select-none opacity-70">
                                                {line.op === "insert"
                                                    ? "+"
                                                    : line.op === "delete"
                                                      ? "-"
                                                      : " "}
                                            </span>
                                            <span className="w-9 shrink-0 select-none text-right opacity-50">
                                                {line.op === "delete"
                                                    ? line.old_line
                                                    : line.new_line}
                                            </span>
                                            <span className="whitespace-pre-wrap break-words">
                                                {line.text}
                                            </span>
                                        </li>
                                    ))}
                                </ol>
                            )}
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border/60 px-3 py-2">
                            <p className="text-[10px] text-muted-foreground">
                                恢复前会自动为当前正文写一条「回滚前」保护快照。
                            </p>
                            <Button
                                type="button"
                                size="sm"
                                className="h-8 gap-1 rounded-full px-3 text-[11px]"
                                aria-label="恢复此快照"
                                disabled={selectedId == null || restoring}
                                onClick={handleRestore}
                            >
                                {restoring ? (
                                    <Loader2 className="h-3 w-3 animate-spin" />
                                ) : (
                                    <RotateCcw className="h-3 w-3" />
                                )}
                                恢复此快照
                            </Button>
                        </div>
                    </div>
                </div>

                {error ? (
                    <p
                        role="alert"
                        className="border-t border-destructive/30 bg-destructive/10 px-5 py-2 text-[11px] text-destructive"
                    >
                        {error}
                    </p>
                ) : null}
            </div>
        </div>
    );
}

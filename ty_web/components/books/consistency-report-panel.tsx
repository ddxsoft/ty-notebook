"use client";

import * as React from "react";
import {
    AlertTriangle,
    Check,
    Loader2,
    RefreshCw,
    ScanSearch,
    ShieldCheck,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
    createBookJob,
    getConsistencyReports,
    updateConsistencyIssue,
    type BookJobRead,
    type ConsistencyIssue,
    type ConsistencyReportRead,
} from "@/lib/api";

export interface ConsistencyReportPanelProps {
    bookId: number;
    chapterId: number | null;
    aiEnabled: boolean;
    refreshToken?: number;
    onLocateIssue?: (chapterId: number, excerpt: string) => void;
    onJobCreated?: (job: BookJobRead) => void;
    onError?: (message: string) => void;
}

type SeverityFilter = "all" | "error" | "warning" | "info";

const FILTERS: Array<{ key: SeverityFilter; label: string }> = [
    { key: "all", label: "全部" },
    { key: "error", label: "错误" },
    { key: "warning", label: "警告" },
    { key: "info", label: "提示" },
];

const SEVERITY_META: Record<
    string,
    { label: string; className: string; dot: string }
> = {
    error: {
        label: "错误",
        className:
            "border-destructive/30 bg-destructive/10 text-destructive",
        dot: "bg-destructive",
    },
    warning: {
        label: "警告",
        className:
            "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-200",
        dot: "bg-amber-500",
    },
    info: {
        label: "提示",
        className: "border-border/70 bg-muted/40 text-muted-foreground",
        dot: "bg-muted-foreground",
    },
};

export function ConsistencyReportPanel({
    bookId,
    chapterId,
    aiEnabled,
    refreshToken = 0,
    onLocateIssue,
    onJobCreated,
    onError,
}: ConsistencyReportPanelProps) {
    const [reports, setReports] = React.useState<ConsistencyReportRead[]>([]);
    const [loading, setLoading] = React.useState(false);
    const [starting, setStarting] = React.useState<string | null>(null);
    const [filter, setFilter] = React.useState<SeverityFilter>("all");
    const [error, setError] = React.useState<string | null>(null);

    const load = React.useCallback(async () => {
        setLoading(true);
        try {
            const result = await getConsistencyReports(bookId);
            setReports(result);
        } catch (err: unknown) {
            const message =
                err instanceof Error ? err.message : "无法读取一致性报告";
            setError(message);
            onError?.(message);
        } finally {
            setLoading(false);
        }
    }, [bookId, onError]);

    React.useEffect(() => {
        void load();
    }, [load, refreshToken]);

    const startJob = async (
        key: "chapter" | "book" | "bible",
        label: string,
    ) => {
        setStarting(key);
        setError(null);
        try {
            const job =
                key === "bible"
                    ? await createBookJob(bookId, {
                          job_type: "bible_sync",
                          chapter_id: chapterId,
                          params: {},
                      })
                    : await createBookJob(bookId, {
                          job_type: "consistency_check",
                          chapter_id: key === "chapter" ? chapterId : null,
                          params: {
                              scope: key === "chapter" ? "chapter" : "book",
                          },
                      })
            onJobCreated?.(job)
        } catch (err: unknown) {
            const message =
                err instanceof Error ? err.message : `${label}启动失败`;
            setError(message);
            onError?.(message);
        } finally {
            setStarting(null);
        }
    };

    const latest = reports[0] ?? null;

    const handleResolve = async (report: ConsistencyReportRead, issue: ConsistencyIssue) => {
        try {
            const updated = await updateConsistencyIssue(
                bookId,
                report.id,
                issue.id,
                !issue.resolved,
            )
            setReports((current) =>
                current.map((item) => (item.id === updated.id ? updated : item)),
            )
        } catch (err: unknown) {
            const message =
                err instanceof Error ? err.message : "更新问题状态失败";
            setError(message);
            onError?.(message);
        }
    };

    const visibleIssues =
        latest && filter !== "all"
            ? latest.issues.filter((issue) => issue.severity === filter)
            : (latest?.issues ?? []);

    return (
        <div className="flex min-h-0 flex-1 flex-col gap-2">
            <div className="flex flex-wrap items-center gap-1">
                <Button
                    type="button"
                    size="sm"
                    className="h-7 gap-1 rounded-full px-2 text-[10px]"
                    aria-label="体检本章"
                    disabled={!aiEnabled || chapterId == null || starting !== null}
                    title={!aiEnabled ? "写作 AI 已关闭" : undefined}
                    onClick={() => void startJob("chapter", "体检本章")}
                >
                    <ScanSearch className="h-3 w-3" />
                    体检本章
                </Button>
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-7 gap-1 rounded-full px-2 text-[10px]"
                    aria-label="体检全书"
                    disabled={!aiEnabled || starting !== null}
                    title={!aiEnabled ? "写作 AI 已关闭" : undefined}
                    onClick={() => void startJob("book", "体检全书")}
                >
                    体检全书
                </Button>
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-7 gap-1 rounded-full px-2 text-[10px]"
                    aria-label="同步真相库"
                    disabled={!aiEnabled || chapterId == null || starting !== null}
                    title={!aiEnabled ? "写作 AI 已关闭" : undefined}
                    onClick={() => void startJob("bible", "同步真相库")}
                >
                    <ShieldCheck className="h-3 w-3" />
                    同步真相库
                </Button>
                <Button
                    type="button"
                    size="icon"
                    variant="ghost"
                    className="ml-auto h-7 w-7 rounded-full"
                    aria-label="刷新技术报告"
                    disabled={loading}
                    onClick={() => void load()}
                >
                    {loading ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                        <RefreshCw className="h-3 w-3" />
                    )}
                </Button>
            </div>

            {!aiEnabled ? (
                <p
                    role="status"
                    className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-[10px] leading-4 text-amber-800 dark:text-amber-200"
                >
                    写作 AI 已关闭（WRITING_AI_ENABLED=FALSE）。历史报告与手动标记仍可用，后台体检/同步已禁用。
                </p>
            ) : null}

            {error ? (
                <p role="alert" className="text-[10px] text-destructive">
                    {error}
                </p>
            ) : null}

            <div className="flex items-center gap-1">
                {FILTERS.map((item) => (
                    <button
                        key={item.key}
                        type="button"
                        aria-pressed={filter === item.key}
                        onClick={() => setFilter(item.key)}
                        className={cn(
                            "rounded-full border px-1.5 py-0.5 text-[9px] transition",
                            filter === item.key
                                ? "border-primary/30 bg-primary/10 text-primary"
                                : "border-border/60 text-muted-foreground",
                        )}
                    >
                        {item.label}
                    </button>
                ))}
            </div>

            {latest ? (
                <>
                    <div className="rounded-xl border border-border/60 bg-background/40 px-2 py-1.5">
                        <div className="flex items-center justify-between text-[10px]">
                            <span className="font-semibold text-foreground">
                                {latest.summary}
                            </span>
                            <span className="text-muted-foreground">
                                {latest.error_count} 错误 · {latest.warning_count} 警告
                            </span>
                        </div>
                    </div>
                    <div className="min-h-0 flex-1 space-y-1 overflow-y-auto pr-0.5">
                        {visibleIssues.length === 0 ? (
                            <p className="rounded-xl border border-dashed border-border/70 bg-background/40 p-3 text-[10px] text-muted-foreground">
                                当前筛选下没有问题。
                            </p>
                        ) : (
                            visibleIssues.map((issue) => {
                                const meta =
                                    SEVERITY_META[issue.severity] ??
                                    SEVERITY_META.info;
                                return (
                                    <div
                                        key={issue.id}
                                        className="space-y-1 rounded-xl border border-border/60 bg-background/60 p-2"
                                    >
                                        <button
                                            type="button"
                                            aria-label={`定位问题 ${issue.description}`}
                                            onClick={() =>
                                                onLocateIssue?.(
                                                    Number(issue.chapter_id ?? 0),
                                                    issue.excerpt,
                                                )
                                            }
                                            className="flex w-full items-start gap-1.5 text-left"
                                        >
                                            <span
                                                className={cn(
                                                    "mt-1 h-1.5 w-1.5 shrink-0 rounded-full",
                                                    meta.dot,
                                                )}
                                            />
                                            <span className="min-w-0 flex-1">
                                                <span className="block text-[10px] font-semibold text-foreground">
                                                    {issue.description}
                                                </span>
                                                <span className="block truncate text-[9px] text-muted-foreground">
                                                    {issue.excerpt}
                                                </span>
                                            </span>
                                            <span
                                                className={cn(
                                                    "shrink-0 rounded-full border px-1.5 py-0.5 text-[8px] font-semibold",
                                                    meta.className,
                                                )}
                                            >
                                                {meta.label}
                                            </span>
                                        </button>
                                        <div className="flex items-center justify-between gap-1">
                                            <p className="line-clamp-1 text-[9px] text-muted-foreground">
                                                {issue.suggested_fix}
                                            </p>
                                            {issue.resolved ? (
                                                <span className="inline-flex items-center gap-0.5 text-[9px] text-emerald-700">
                                                    <Check className="h-2.5 w-2.5" />
                                                    已解决
                                                </span>
                                            ) : (
                                                <button
                                                    type="button"
                                                    aria-label={`标记已解决 ${issue.id}`}
                                                    onClick={() =>
                                                        void handleResolve(
                                                            latest,
                                                            issue,
                                                        )
                                                    }
                                                    className="shrink-0 rounded-full border border-border/60 px-1.5 py-0.5 text-[9px] text-muted-foreground transition hover:text-primary"
                                                >
                                                    标记已解决
                                                </button>
                                            )}
                                        </div>
                                    </div>
                                );
                            })
                        )}
                    </div>
                </>
            ) : (
                <p className="rounded-xl border border-dashed border-border/70 bg-background/40 p-3 text-[10px] text-muted-foreground">
                    还没有一致性报告。运行「体检本章」或「体检全书」开始检查。
                </p>
            )}

            {!latest && loading ? (
                <p className="flex items-center gap-1.5 text-[10px] text-muted-foreground">
                    <AlertTriangle className="h-3 w-3" />
                    正在读取报告…
                </p>
            ) : null}
        </div>
    );
}

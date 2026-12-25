"use client";

import { PaidRetry } from "@/components/paid-retry";
import * as React from "react";
import { Loader2, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
    cancelBookJob,
    retryBookJob,
    getBookJobs,
    type BookJobRead,
} from "@/lib/api";
import { canRetryPaid, classifyTaskRecovery } from "@/lib/task-recovery";

export interface BookJobsBadgeProps {
    bookId: number;
    refreshToken?: number;
    onJobsSettled?: () => void;
    onError?: (message: string) => void;
}

const POLL_INTERVAL_MS = 3000;

function jobLabel(job: BookJobRead): string {
    switch (job.job_type) {
        case "draft_chapter":
            return "AI 正在起草";
        case "consistency_check":
            return "一致性体检中";
        case "bible_sync":
            return "同步真相库中";
        case "export_book":
            return "正在导出";
        default:
            return "后台任务运行中";
    }
}

const jobView = (job: BookJobRead) =>
    classifyTaskRecovery({
        status: job.status,
        createdAt: job.updated_at ?? job.created_at,
        hasReceipt: job.error_message !== "Dispatch confirmation pending",
        executionId: job.celery_task_id,
        errorMessage: job.status === "failed" ? null : job.error_message,
    });

export function BookJobsBadge({
    bookId,
    refreshToken = 0,
    onJobsSettled,
    onError,
}: BookJobsBadgeProps) {
    const [jobs, setJobs] = React.useState<BookJobRead[]>([]);
    const [busyId, setBusyId] = React.useState<number | null>(null);
    const settledRef = React.useRef(false);

    const visible = jobs.filter((job) => jobView(job).visible);
    const active = jobs.filter((job) => jobView(job).shouldPoll);

    const reload = React.useCallback(
        async (notifySettled: boolean) => {
            try {
                const items = await getBookJobs(bookId, { limit: 20 });
                setJobs(items);
                const stillActive = items.some((job) => jobView(job).shouldPoll);
                if (!stillActive && notifySettled && !settledRef.current) {
                    settledRef.current = true;
                    onJobsSettled?.();
                }
                if (stillActive) {
                    settledRef.current = false;
                }
            } catch (err: unknown) {
                onError?.(
                    err instanceof Error
                        ? err.message
                        : "无法读取后台任务状态",
                );
            }
        },
        [bookId, onError, onJobsSettled],
    );

    React.useEffect(() => {
        void reload(false);
    }, [reload, refreshToken]);

    React.useEffect(() => {
        if (active.length === 0) {
            return;
        }
        const timer = window.setInterval(() => {
            void reload(true);
        }, POLL_INTERVAL_MS);
        return () => window.clearInterval(timer);
    }, [active.length, reload]);

    const changeJob = async (job: BookJobRead, retry = false) => {
        setBusyId(job.id);
        try {
            await (retry ? retryBookJob : cancelBookJob)(bookId, job.id);
            await reload(true);
        } catch (err: unknown) {
            onError?.(
                err instanceof Error ? err.message : "更新后台任务失败",
            );
        } finally {
            setBusyId(null);
        }
    };

    if (visible.length === 0) {
        return null;
    }
    const shown =
        visible.find((job) => canRetryPaid(job)) ?? active[0] ?? visible[0];
    const shownView = jobView(shown);

    return (
        <div
            role="status"
            aria-label="后台写作任务"
            className="flex max-w-[22rem] items-center gap-1.5 rounded-full border border-primary/25 bg-primary/[0.07] px-2 py-1 text-[10px] text-primary"
        >
            {shownView.shouldPoll ? (
                <Loader2 className="h-3 w-3 shrink-0 animate-spin" />
            ) : null}
            <span className="min-w-0 truncate">
                {shownView.shouldPoll ? jobLabel(shown) : shownView.label}
                {shownView.shouldPoll && shown.progress_message
                    ? ` · ${shown.progress_message}`
                    : ""}
                {shown.progress_total > 0
                    ? ` (${shown.progress_current}/${shown.progress_total})`
                    : ""}
            </span>
            <PaidRetry task={shown} path={`/books/${bookId}/jobs/${shown.id}/retry`}
                refresh={() => reload(true)} />
            {shown.status === "retryable" && (
                <Button type="button" size="sm" variant="ghost" aria-label="重试任务"
                    disabled={busyId !== null} onClick={() => void changeJob(shown, true)}>
                    重试
                </Button>
            )}
            {shownView.state === "pending_reconcile" && (
                <Button type="button" size="sm" variant="ghost" onClick={() => void reload(true)}>
                    核对
                </Button>
            )}
            {shownView.shouldPoll || (shownView.state === "pending_reconcile" && shown.status !== "pending_reconcile") ? <Button
                type="button"
                size="sm"
                variant="ghost"
                className="h-5 shrink-0 rounded-full px-1.5 text-[9px] text-primary hover:bg-primary/10"
                aria-label="取消任务"
                disabled={busyId === shown.id}
                onClick={() => void changeJob(shown)}
            >
                <X className="h-2.5 w-2.5" />
                取消
            </Button> : null}
        </div>
    );
}

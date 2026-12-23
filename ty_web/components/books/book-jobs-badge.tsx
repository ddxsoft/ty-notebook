"use client";

import * as React from "react";
import { Loader2, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
    cancelBookJob,
    getBookJobs,
    type BookJobRead,
} from "@/lib/api";

export interface BookJobsBadgeProps {
    bookId: number;
    refreshToken?: number;
    onJobsSettled?: () => void;
    onError?: (message: string) => void;
}

const ACTIVE_STATUSES = new Set(["queued", "running"]);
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

export function BookJobsBadge({
    bookId,
    refreshToken = 0,
    onJobsSettled,
    onError,
}: BookJobsBadgeProps) {
    const [jobs, setJobs] = React.useState<BookJobRead[]>([]);
    const [busyId, setBusyId] = React.useState<number | null>(null);
    const settledRef = React.useRef(false);

    const active = jobs.filter((job) => ACTIVE_STATUSES.has(job.status));

    const reload = React.useCallback(
        async (notifySettled: boolean) => {
            try {
                const items = await getBookJobs(bookId, { limit: 20 });
                setJobs(items);
                const stillActive = items.some((job) =>
                    ACTIVE_STATUSES.has(job.status),
                );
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

    const cancel = async (job: BookJobRead) => {
        setBusyId(job.id);
        try {
            await cancelBookJob(bookId, job.id);
            await reload(true);
        } catch (err: unknown) {
            onError?.(
                err instanceof Error ? err.message : "取消后台任务失败",
            );
        } finally {
            setBusyId(null);
        }
    };

    if (active.length === 0) {
        return null;
    }

    return (
        <div
            role="status"
            aria-label="后台写作任务"
            className="flex max-w-[22rem] items-center gap-1.5 rounded-full border border-primary/25 bg-primary/[0.07] px-2 py-1 text-[10px] text-primary"
        >
            <Loader2 className="h-3 w-3 shrink-0 animate-spin" />
            <span className="min-w-0 truncate">
                {jobLabel(active[0])}
                {active[0].progress_message
                    ? ` · ${active[0].progress_message}`
                    : ""}
                {active[0].progress_total > 0
                    ? ` (${active[0].progress_current}/${active[0].progress_total})`
                    : ""}
            </span>
            <Button
                type="button"
                size="sm"
                variant="ghost"
                className="h-5 shrink-0 rounded-full px-1.5 text-[9px] text-primary hover:bg-primary/10"
                aria-label="取消任务"
                disabled={busyId === active[0].id}
                onClick={() => void cancel(active[0])}
            >
                <X className="h-2.5 w-2.5" />
                取消
            </Button>
        </div>
    );
}

"use client"

import * as React from "react"
import { AlertTriangle, Check, Loader2, RefreshCw, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

export function ReaderSyncBanners({
    stale,
    syncError,
    syncNotice,
    syncingRevision,
    latestRevisionId,
    onSyncRevision,
    onDismissNotice,
}: {
    stale: boolean
    syncError: string | null
    syncNotice: string | null
    syncingRevision: boolean
    latestRevisionId: string | null
    onSyncRevision: () => void
    onDismissNotice: () => void
}) {
    return (
        <>
            {(stale || syncError) && (
                <div className="shrink-0 border-b border-amber-400/60 bg-amber-50 px-3 py-2.5 text-amber-900 dark:bg-amber-500/10 dark:text-amber-100 sm:px-5">
                    {stale && (
                        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center gap-2 sm:gap-3">
                            <AlertTriangle className="h-4 w-4 shrink-0 text-amber-700 dark:text-amber-300" />
                            <p className="min-w-[220px] flex-1 text-xs font-medium leading-5">
                                检测到 ZenKB 源文档已发布新修订版本，可同步最新正文（未修改段落的译文与人工校对将自动保留）
                            </p>
                            <button
                                type="button"
                                onClick={onSyncRevision}
                                disabled={syncingRevision}
                                title={
                                    latestRevisionId
                                        ? `最新修订：${latestRevisionId}`
                                        : undefined
                                }
                                className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border border-amber-500/40 bg-background/75 px-3.5 text-[11px] font-semibold text-amber-900 shadow-sm transition hover:bg-background disabled:cursor-not-allowed disabled:opacity-60 dark:text-amber-100"
                            >
                                {syncingRevision ? (
                                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                    <RefreshCw className="h-3.5 w-3.5" />
                                )}
                                {syncingRevision
                                    ? "正在同步…"
                                    : "同步最新修订"}
                            </button>
                        </div>
                    )}
                    {syncError && (
                        <p
                            className={cn(
                                "mx-auto max-w-[1440px] text-[11px] font-medium text-destructive",
                                stale && "mt-1.5",
                            )}
                        >
                            {syncError}
                        </p>
                    )}
                </div>
            )}

            {syncNotice && (
                <div className="shrink-0 border-b border-emerald-500/30 bg-emerald-50 px-3 py-2.5 text-emerald-800 dark:bg-emerald-500/10 dark:text-emerald-200 sm:px-5">
                    <div className="mx-auto flex max-w-[1440px] items-center gap-2">
                        <Check className="h-4 w-4 shrink-0" />
                        <p className="min-w-0 flex-1 text-xs font-medium leading-5">
                            {syncNotice}
                        </p>
                        <button
                            type="button"
                            onClick={onDismissNotice}
                            aria-label="关闭同步提示"
                            className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full transition hover:bg-emerald-500/10"
                        >
                            <X className="h-3.5 w-3.5" />
                        </button>
                    </div>
                </div>
            )}
        </>
    )
}

export function ReaderInlineLoading({ label }: { label: string }) {
    return (
        <div className="mx-auto flex min-h-[50vh] max-w-3xl items-center justify-center gap-2 rounded-[2rem] border border-dashed border-border/70 bg-card/45 px-6 py-14 text-sm text-muted-foreground">
            <Loader2 className="h-5 w-5 animate-spin text-primary" />
            {label}
        </div>
    )
}

export function ReaderInlineError({
    message,
    onRetry,
}: {
    message: string
    onRetry: () => void
}) {
    return (
        <div className="mx-auto flex min-h-[40vh] max-w-3xl flex-col items-center justify-center rounded-[2rem] border border-destructive/25 bg-destructive/[0.035] px-6 py-12 text-center">
            <AlertTriangle className="h-7 w-7 text-destructive" />
            <p className="mt-3 max-w-lg text-sm leading-6 text-foreground/85">
                {message}
            </p>
            <Button
                type="button"
                variant="outline"
                className="mt-4 gap-2 rounded-full bg-background/70"
                onClick={onRetry}
            >
                <RefreshCw className="h-4 w-4" />
                重试
            </Button>
        </div>
    )
}

export function ReaderInlineEmpty({ message }: { message: string }) {
    return (
        <div className="mx-auto flex min-h-[32vh] max-w-3xl items-center justify-center rounded-[2rem] border border-dashed border-border/70 bg-card/45 px-6 py-12 text-center text-sm text-muted-foreground">
            {message}
        </div>
    )
}

export function ReaderStateCard({
    icon,
    title,
    description,
    tone = "default",
    children,
}: {
    icon: React.ReactNode
    title: string
    description: string
    tone?: "default" | "error"
    children?: React.ReactNode
}) {
    return (
        <div className="flex min-h-0 flex-1 items-center justify-center overflow-y-auto px-4 py-8">
            <div
                className={cn(
                    "w-full max-w-xl rounded-[2.5rem] border bg-card/85 p-8 text-center shadow-[0_24px_70px_rgba(54,42,30,0.12)] backdrop-blur sm:p-10",
                    tone === "error"
                        ? "border-destructive/25"
                        : "border-border/70",
                )}
            >
                <div
                    className={cn(
                        "mx-auto flex h-16 w-16 items-center justify-center rounded-2xl",
                        tone === "error"
                            ? "bg-destructive/10 text-destructive"
                            : "bg-primary/10 text-primary",
                    )}
                >
                    {icon}
                </div>
                <h2 className="mt-5 font-display text-2xl text-foreground">
                    {title}
                </h2>
                <p className="mx-auto mt-3 max-w-md whitespace-pre-wrap break-words text-sm leading-7 text-muted-foreground">
                    {description}
                </p>
                {children && (
                    <div className="mt-6 flex flex-wrap items-center justify-center gap-2">
                        {children}
                    </div>
                )}
            </div>
        </div>
    )
}

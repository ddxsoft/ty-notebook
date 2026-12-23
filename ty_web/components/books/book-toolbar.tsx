"use client";

import * as React from "react";
import {
    ArrowLeft,
    Camera,
    Check,
    Download,
    History,
    Maximize2,
    Minimize2,
    Pencil,
    RefreshCw,
    ScanSearch,
    Sparkles,
    PanelRight,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { bookTypeMeta } from "./book-meta";

export type EditorViewMode = "edit" | "split" | "preview";
export type SaveState =
    | "idle"
    | "saving"
    | "saved"
    | "dirty"
    | "conflict"
    | "error";

interface BookToolbarProps {
    bookTitle: string;
    bookType: string;
    chapterLabel: string | null;
    viewMode: EditorViewMode;
    onViewModeChange: (mode: EditorViewMode) => void;
    saveState: SaveState;
    version: number | null;
    wordCount: number;
    bookWordCount: number;
    onBack: () => void;
    onEditBook: () => void;
    onCreateSnapshot: () => void;
    onOpenSnapshots: () => void;
    onToggleZenMode: () => void;
    zenMode: boolean;
    snapshotting?: boolean;
    snapshotSaved?: boolean;
    /** v0.4.0 M2 additions (optional so existing callers keep compiling). */
    companionOpen?: boolean;
    onToggleCompanion?: () => void;
    onOpenStyleGuide?: () => void;
    /** v0.4.0 M3: background jobs and review actions. */
    aiEnabled?: boolean;
    onRunConsistencyCheck?: () => void;
    onSyncBible?: () => void;
    jobsBadge?: React.ReactNode;
    /** v0.4.0 M4: open the export tab directly from the top bar. */
    exportEnabled?: boolean;
    onOpenExport?: () => void;
}

const VIEW_MODES: Array<{ key: EditorViewMode; label: string }> = [
    { key: "edit", label: "编辑" },
    { key: "split", label: "分屏" },
    { key: "preview", label: "预览" },
];

function saveIndicator(state: SaveState, version: number | null): string {
    switch (state) {
        case "saving":
            return "保存中…";
        case "dirty":
            return "未保存";
        case "conflict":
            return "冲突";
        case "error":
            return "保存失败";
        case "saved":
        case "idle":
        default:
            return `已保存 v${version ?? 1}`;
    }
}

export function BookToolbar({
    bookTitle,
    bookType,
    chapterLabel,
    viewMode,
    onViewModeChange,
    saveState,
    version,
    wordCount,
    bookWordCount,
    onBack,
    onEditBook,
    onCreateSnapshot,
    onOpenSnapshots,
    onToggleZenMode,
    zenMode,
    snapshotting = false,
    snapshotSaved = false,
    companionOpen = false,
    onToggleCompanion,
    onOpenStyleGuide,
    aiEnabled = true,
    onRunConsistencyCheck,
    onSyncBible,
    jobsBadge,
    exportEnabled = true,
    onOpenExport,
}: BookToolbarProps) {
    const typeMeta = bookTypeMeta(bookType);
    return (
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-border/70 bg-background/70 px-3 py-2 backdrop-blur">
            <div className="flex min-w-0 items-center gap-2">
                <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-8 w-8 shrink-0 rounded-full"
                    aria-label="返回书架"
                    title="返回书架"
                    onClick={onBack}
                >
                    <ArrowLeft className="h-4 w-4" />
                </Button>
                <span
                    className={cn(
                        "hidden shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold sm:inline-flex",
                        typeMeta.badgeClass,
                    )}
                >
                    {typeMeta.label}
                </span>
                <button
                    type="button"
                    onClick={onEditBook}
                    aria-label="编辑书籍信息"
                    className="group flex min-w-0 items-center gap-1 rounded-full px-1.5 py-0.5 text-left transition hover:bg-muted/60"
                >
                    <span className="max-w-[10rem] truncate font-display text-sm text-foreground sm:max-w-[16rem] sm:text-base">
                        {bookTitle}
                    </span>
                    <Pencil className="h-3 w-3 shrink-0 text-muted-foreground opacity-0 transition group-hover:opacity-100" />
                </button>
                {chapterLabel ? (
                    <span className="hidden min-w-0 items-center gap-1 text-xs text-muted-foreground md:flex">
                        <span className="text-muted-foreground/50">/</span>
                        <span className="max-w-[14rem] truncate">
                            {chapterLabel}
                        </span>
                    </span>
                ) : null}
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
                <div
                    role="group"
                    aria-label="视图模式"
                    className="flex items-center rounded-full border border-border/70 bg-card/60 p-0.5"
                >
                    {VIEW_MODES.map((mode) => (
                        <button
                            key={mode.key}
                            type="button"
                            aria-pressed={viewMode === mode.key}
                            onClick={() => onViewModeChange(mode.key)}
                            className={cn(
                                "rounded-full px-2.5 py-1 text-[11px] font-semibold transition",
                                viewMode === mode.key
                                    ? "bg-primary/15 text-primary"
                                    : "text-muted-foreground hover:text-foreground",
                            )}
                        >
                            {mode.label}
                        </button>
                    ))}
                </div>

                <span
                    className={cn(
                        "rounded-full border px-2 py-1 text-[11px] font-semibold",
                        saveState === "conflict" || saveState === "error"
                            ? "border-destructive/30 bg-destructive/10 text-destructive"
                            : saveState === "dirty"
                              ? "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                              : "border-border/70 bg-muted text-muted-foreground",
                    )}
                >
                    {saveIndicator(saveState, version)}
                </span>

                <span className="hidden rounded-full border border-border/70 bg-card/60 px-2 py-1 text-[11px] text-muted-foreground lg:inline-flex">
                    本章 {wordCount.toLocaleString("zh-CN")} 字 · 全书{" "}
                    {bookWordCount.toLocaleString("zh-CN")} 字
                </span>

                {jobsBadge}

                <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className={cn(
                        "h-8 gap-1 rounded-full px-2.5 text-[11px]",
                        snapshotSaved &&
                            "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
                    )}
                    aria-label="手动快照"
                    disabled={snapshotting}
                    onClick={onCreateSnapshot}
                >
                    {snapshotSaved ? (
                        <Check className="h-3.5 w-3.5" />
                    ) : (
                        <Camera className="h-3.5 w-3.5" />
                    )}
                    <span className="hidden sm:inline">
                        {snapshotSaved ? "已存档" : "手动快照"}
                    </span>
                </Button>
                <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-8 gap-1 rounded-full px-2.5 text-[11px]"
                    aria-label="快照历史"
                    onClick={onOpenSnapshots}
                >
                    <History className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">快照历史</span>
                </Button>
                {onOpenStyleGuide ? (
                    <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-8 gap-1 rounded-full px-2.5 text-[11px]"
                        aria-label="打开文风指南"
                        onClick={onOpenStyleGuide}
                    >
                        <Sparkles className="h-3.5 w-3.5" />
                        <span className="hidden sm:inline">文风指南</span>
                    </Button>
                ) : null}
                {onRunConsistencyCheck ? (
                    <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-8 gap-1 rounded-full px-2.5 text-[11px]"
                        aria-label="一致性体检"
                        disabled={!aiEnabled}
                        title={!aiEnabled ? "写作 AI 已关闭" : undefined}
                        onClick={onRunConsistencyCheck}
                    >
                        <ScanSearch className="h-3.5 w-3.5" />
                        <span className="hidden sm:inline">一致性体检</span>
                    </Button>
                ) : null}
                {onSyncBible ? (
                    <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-8 gap-1 rounded-full px-2.5 text-[11px]"
                        aria-label="同步真相库"
                        disabled={!aiEnabled}
                        title={!aiEnabled ? "写作 AI 已关闭" : undefined}
                        onClick={onSyncBible}
                    >
                        <RefreshCw className="h-3.5 w-3.5" />
                        <span className="hidden sm:inline">同步真相库</span>
                    </Button>
                ) : null}
                {onOpenExport ? (
                    <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className={cn(
                            "h-8 gap-1 rounded-full px-2.5 text-[11px]",
                            !exportEnabled &&
                                "border-amber-500/30 text-amber-700 dark:text-amber-300",
                        )}
                        aria-label="版本与导出"
                        title={
                            exportEnabled
                                ? "打开版本与导出"
                                : "导出已关闭（WRITING_EXPORT_ENABLED=FALSE）"
                        }
                        onClick={onOpenExport}
                    >
                        <Download className="h-3.5 w-3.5" />
                        <span className="hidden sm:inline">导出</span>
                    </Button>
                ) : null}
                {onToggleCompanion ? (
                    <Button
                        type="button"
                        variant={companionOpen ? "default" : "outline"}
                        size="sm"
                        className="h-8 gap-1 rounded-full px-2.5 text-[11px]"
                        aria-label={companionOpen ? "关闭 AI 伴写" : "AI 伴写"}
                        aria-pressed={companionOpen}
                        onClick={onToggleCompanion}
                    >
                        <PanelRight className="h-3.5 w-3.5" />
                        <span className="hidden sm:inline">AI 伴写</span>
                    </Button>
                ) : null}
                <Button
                    type="button"
                    variant={zenMode ? "default" : "outline"}
                    size="sm"
                    className="h-8 gap-1 rounded-full px-2.5 text-[11px]"
                    aria-label={zenMode ? "退出专注模式" : "专注模式"}
                    onClick={onToggleZenMode}
                >
                    {zenMode ? (
                        <Minimize2 className="h-3.5 w-3.5" />
                    ) : (
                        <Maximize2 className="h-3.5 w-3.5" />
                    )}
                    <span className="hidden sm:inline">
                        {zenMode ? "退出专注" : "专注模式"}
                    </span>
                </Button>
            </div>
        </header>
    );
}

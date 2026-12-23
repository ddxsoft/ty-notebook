"use client"

import * as React from "react"
import Link from "next/link"
import {
    Bookmark,
    BookmarkCheck,
    ChevronLeft,
    Maximize2,
    Minimize2,
    PanelLeftClose,
    PanelLeftOpen,
    Sparkles,
} from "lucide-react"
import { TranslationSettingsPopover } from "@/components/reader/translation-settings-popover"
import type {
    ReaderChapterNode,
    ReaderItem,
    ReaderViewMode,
    TranslationStatusResponse,
    TranslationStyle,
} from "@/lib/api"
import { cn } from "@/lib/utils"

export type ReaderFontSize = "S" | "M" | "L"

const VIEW_MODE_OPTIONS: Array<{
    value: ReaderViewMode
    label: string
    title: string
}> = [
    { value: "original", label: "原文", title: "仅显示原文" },
    {
        value: "side-by-side",
        label: "左右对照",
        title: "原文与译文逐段左右对齐",
    },
    {
        value: "interleaved",
        label: "段间交错",
        title: "原文在上，译文紧贴其下",
    },
    {
        value: "translation-only",
        label: "仅译文",
        title: "单栏仅显示译文，代码与公式保留原文",
    },
]

function stringMeta(
    metadata: Record<string, unknown> | null | undefined,
    key: string,
): string | null {
    const value = metadata?.[key]
    return typeof value === "string" && value.trim() ? value : null
}

function sourceBadge(item: ReaderItem): string {
    if (item.source_type === "zenkb") {
        const collection = stringMeta(item.item_metadata, "collection_title")
        return collection ? `ZenKB · ${collection}` : "ZenKB"
    }
    if (item.source_type === "web_url" || item.format === "html") {
        return "网页文章"
    }
    if (item.source_type === "local_document") return "本地文档"
    switch (item.format.toLowerCase()) {
        case "epub":
            return "EPUB"
        case "pdf":
            return "PDF"
        case "markdown":
            return "Markdown"
        default:
            return item.format.toUpperCase()
    }
}

export interface ReaderToolbarProps {
    item: ReaderItem
    currentChapter: ReaderChapterNode | null
    currentChapterId: number | null
    effectiveMode: ReaderViewMode
    translationReady: boolean
    targetLang: string
    translationStyle: TranslationStyle
    translationStatus: TranslationStatusResponse | null
    fontSize: ReaderFontSize
    activeBlockId: number | null
    isCurrentBlockBookmarked: boolean
    tocOpen: boolean
    companionOpen: boolean
    focusMode: boolean
    onViewModeChange: (mode: ReaderViewMode) => void
    onTargetLangChange: (lang: string) => void
    onStyleChange: (style: TranslationStyle) => void
    onFontSizeChange: (size: ReaderFontSize) => void
    onToggleBookmark: () => void
    onToggleToc: () => void
    onToggleCompanion: () => void
    onFocusModeChange: (value: boolean) => void
    onRefreshAfterJob: () => void
}

export function ReaderToolbar({
    item,
    currentChapter,
    currentChapterId,
    effectiveMode,
    translationReady,
    targetLang,
    translationStyle,
    translationStatus,
    fontSize,
    activeBlockId,
    isCurrentBlockBookmarked,
    tocOpen,
    companionOpen,
    focusMode,
    onViewModeChange,
    onTargetLangChange,
    onStyleChange,
    onFontSizeChange,
    onToggleBookmark,
    onToggleToc,
    onToggleCompanion,
    onFocusModeChange,
    onRefreshAfterJob,
}: ReaderToolbarProps) {
    return (
        <div className="shrink-0 border-b border-border/50 bg-background/45 px-3 py-3 backdrop-blur sm:px-5">
            <div className="mx-auto flex max-w-[1440px] flex-wrap items-center gap-2 rounded-[1.75rem] border border-border/70 bg-card/90 px-3 py-2 shadow-[0_10px_28px_rgba(44,35,26,0.08)] sm:rounded-full">
                <Link
                    href="/reader"
                    className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full bg-background/70 px-3 text-xs font-semibold text-muted-foreground transition hover:text-foreground"
                >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    书库
                </Link>
                <div className="min-w-0 flex-1 basis-40">
                    <div className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
                        <span className="truncate font-medium text-foreground/85">
                            {item.title}
                        </span>
                        {currentChapter && (
                            <>
                                <span className="text-border">/</span>
                                <span className="truncate text-primary/80">
                                    {currentChapter.title}
                                </span>
                            </>
                        )}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                        <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-semibold text-primary">
                            {sourceBadge(item)}
                        </span>
                        {item.author && (
                            <span className="max-w-[150px] truncate text-[10px] text-muted-foreground">
                                {item.author}
                            </span>
                        )}
                    </div>
                </div>

                <div
                    role="group"
                    aria-label="阅读视图模式"
                    className="flex max-w-full items-center gap-0.5 overflow-x-auto rounded-full border border-border/60 bg-background/55 p-1"
                >
                    {VIEW_MODE_OPTIONS.map((option) => {
                        const disabled =
                            option.value !== "original" && !translationReady
                        return (
                            <button
                                key={option.value}
                                type="button"
                                onClick={() => onViewModeChange(option.value)}
                                disabled={disabled}
                                aria-pressed={effectiveMode === option.value}
                                title={
                                    disabled
                                        ? "翻译引擎未就绪，当前保持原文模式"
                                        : option.title
                                }
                                className={cn(
                                    "shrink-0 whitespace-nowrap rounded-full px-2.5 py-1 text-[11px] font-semibold transition",
                                    effectiveMode === option.value
                                        ? "bg-primary text-primary-foreground shadow-sm"
                                        : disabled
                                          ? "cursor-not-allowed text-muted-foreground/45"
                                          : "text-muted-foreground hover:text-foreground",
                                )}
                            >
                                {option.label}
                            </button>
                        )
                    })}
                </div>

                <div className="ml-auto flex flex-wrap items-center justify-end gap-1.5">
                    <button
                        type="button"
                        onClick={onToggleCompanion}
                        aria-label={
                            companionOpen ? "收起伴读抽屉" : "展开伴读抽屉"
                        }
                        aria-pressed={companionOpen}
                        title={
                            companionOpen
                                ? "收起伴读抽屉"
                                : "展开伴读：AI 伴读、阅读笔记、术语与任务"
                        }
                        className={cn(
                            "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-[11px] font-semibold transition",
                            companionOpen
                                ? "border-primary/40 bg-primary/15 text-primary"
                                : "border-border/60 bg-background/55 text-muted-foreground hover:text-foreground",
                        )}
                    >
                        <Sparkles className="h-3.5 w-3.5" />
                        <span className="hidden sm:inline">伴读</span>
                    </button>
                    <TranslationSettingsPopover
                        itemId={item.id}
                        chapterId={currentChapterId}
                        targetLang={targetLang}
                        style={translationStyle}
                        onTargetLangChange={onTargetLangChange}
                        onStyleChange={onStyleChange}
                        translationStatus={translationStatus}
                        isPdf={item.format.toLowerCase() === "pdf"}
                        onJobCompleted={onRefreshAfterJob}
                        onJobCancelled={onRefreshAfterJob}
                    />
                    <div className="flex items-center rounded-full border border-border/60 bg-background/55 p-0.5">
                        {(["S", "M", "L"] as const).map((size) => (
                            <button
                                key={size}
                                type="button"
                                onClick={() => onFontSizeChange(size)}
                                aria-pressed={fontSize === size}
                                title={`字号 ${size}`}
                                className={cn(
                                    "h-7 min-w-7 rounded-full px-1.5 text-[11px] font-bold transition",
                                    fontSize === size
                                        ? "bg-primary text-primary-foreground shadow-sm"
                                        : "text-muted-foreground hover:text-foreground",
                                )}
                            >
                                {size}
                            </button>
                        ))}
                    </div>
                    <button
                        type="button"
                        onClick={onToggleBookmark}
                        disabled={activeBlockId === null}
                        aria-label={
                            isCurrentBlockBookmarked
                                ? "取消当前段书签"
                                : "添加当前段书签"
                        }
                        title={
                            isCurrentBlockBookmarked
                                ? "取消当前段书签"
                                : "添加当前段书签"
                        }
                        className={cn(
                            "inline-flex h-8 w-8 items-center justify-center rounded-full border transition disabled:cursor-not-allowed disabled:opacity-40",
                            isCurrentBlockBookmarked
                                ? "border-primary/40 bg-primary/15 text-primary"
                                : "border-border/60 bg-background/55 text-muted-foreground hover:text-foreground",
                        )}
                    >
                        {isCurrentBlockBookmarked ? (
                            <BookmarkCheck className="h-4 w-4" />
                        ) : (
                            <Bookmark className="h-4 w-4" />
                        )}
                    </button>
                    <button
                        type="button"
                        onClick={onToggleToc}
                        aria-label={tocOpen ? "收起目录" : "展开目录"}
                        aria-pressed={tocOpen}
                        title={tocOpen ? "收起目录" : "展开目录"}
                        className="inline-flex h-8 w-8 items-center justify-center rounded-full border border-border/60 bg-background/55 text-muted-foreground transition hover:text-foreground"
                    >
                        {tocOpen ? (
                            <PanelLeftClose className="h-4 w-4" />
                        ) : (
                            <PanelLeftOpen className="h-4 w-4" />
                        )}
                    </button>
                    <button
                        type="button"
                        onClick={() => onFocusModeChange(!focusMode)}
                        aria-label={focusMode ? "退出专注模式" : "进入专注模式"}
                        aria-pressed={focusMode}
                        title={focusMode ? "退出专注模式" : "专注模式：隐藏顶栏"}
                        className={cn(
                            "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-[11px] font-semibold transition",
                            focusMode
                                ? "border-primary/40 bg-primary/15 text-primary"
                                : "border-border/60 bg-background/55 text-muted-foreground hover:text-foreground",
                        )}
                    >
                        {focusMode ? (
                            <Minimize2 className="h-3.5 w-3.5" />
                        ) : (
                            <Maximize2 className="h-3.5 w-3.5" />
                        )}
                        <span className="hidden sm:inline">
                            {focusMode ? "退出专注" : "专注"}
                        </span>
                    </button>
                </div>
            </div>
        </div>
    )
}

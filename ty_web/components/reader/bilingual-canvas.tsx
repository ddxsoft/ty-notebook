"use client"

import * as React from "react"
import { ArrowLeft, ArrowRight } from "lucide-react"
import { BilingualBlockRow } from "@/components/reader/bilingual-block-row"
import type {
    BlockTranslationRead,
    ReaderAnnotationRead,
    ReaderBlockRead,
    ReaderViewMode,
    TranslationStyle,
} from "@/lib/api"
import type { AnnotationDraftContext } from "@/components/reader/annotation-editor-popover"
import {
    useViewportTranslation,
    type BlockTranslationStateMap,
} from "@/lib/use-viewport-translation"

export interface BilingualCanvasProps {
    itemId: number
    chapterId: number
    blocks: ReaderBlockRead[]
    mode: ReaderViewMode
    translationReady: boolean
    targetLang: string
    style: TranslationStyle
    fontClassName?: string
    highlightBlockId: number | null
    annotationsByBlockId?: Record<number, ReaderAnnotationRead[]>
    scrollContainerRef: React.RefObject<HTMLDivElement | null>
    prevChapterId: number | null
    nextChapterId: number | null
    prevChapterTitle: string | null
    nextChapterTitle: string | null
    onNavigate: (chapterId: number | null) => void
    onBlockTranslated?: (
        blockId: number,
        translation: BlockTranslationRead,
    ) => void
    onAskAI?: (block: ReaderBlockRead, translation?: BlockTranslationRead) => void
    onExcerptToNote?: (
        block: ReaderBlockRead,
        translation?: BlockTranslationRead,
    ) => void
    onSendToBook?: (
        block: ReaderBlockRead,
        translation?: BlockTranslationRead,
    ) => void
    onAnnotate?: (draft: AnnotationDraftContext) => void
}

export function BilingualCanvas({
    itemId,
    chapterId,
    blocks,
    mode,
    translationReady,
    targetLang,
    style,
    fontClassName,
    highlightBlockId,
    annotationsByBlockId,
    scrollContainerRef,
    prevChapterId,
    nextChapterId,
    prevChapterTitle,
    nextChapterTitle,
    onNavigate,
    onBlockTranslated,
    onAskAI,
    onExcerptToNote,
    onSendToBook,
    onAnnotate,
}: BilingualCanvasProps) {
    const {
        translations,
        retranslateBlock,
        retryBlock,
        applyEditedTranslation,
    } = useViewportTranslation<HTMLDivElement>({
        itemId,
        chapterId,
        blocks,
        enabled: mode !== "original" && translationReady,
        targetLang,
        style,
        scrollContainerRef,
        onBlockTranslated,
    })

    const handleEditSaved = React.useCallback(
        (blockId: number, saved: BlockTranslationRead) => {
            applyEditedTranslation(blockId, saved)
            onBlockTranslated?.(blockId, saved)
        },
        [applyEditedTranslation, onBlockTranslated],
    )

    const virtualize = blocks.length > 150
    const stateMap: BlockTranslationStateMap = translations

    return (
        <>
            <div className="space-y-6">
                {blocks.map((block) => (
                    <BilingualBlockRow
                        key={block.id}
                        block={block}
                        mode={mode}
                        targetLang={targetLang}
                        style={style}
                        fontClassName={fontClassName}
                        highlighted={highlightBlockId === block.id}
                        virtualized={virtualize}
                        annotations={annotationsByBlockId?.[block.id]}
                        translationState={stateMap[block.id]}
                        onRetranslate={retranslateBlock}
                        onRetry={retryBlock}
                        onEditSaved={handleEditSaved}
                        onAskAI={onAskAI}
                        onExcerptToNote={onExcerptToNote}
                        onSendToBook={onSendToBook}
                        onAnnotate={onAnnotate}
                    />
                ))}
            </div>
            <ReaderChapterNavigation
                prevChapterId={prevChapterId}
                nextChapterId={nextChapterId}
                prevChapterTitle={prevChapterTitle}
                nextChapterTitle={nextChapterTitle}
                onNavigate={onNavigate}
            />
        </>
    )
}

export function ReaderChapterNavigation({
    prevChapterId,
    nextChapterId,
    prevChapterTitle,
    nextChapterTitle,
    onNavigate,
}: {
    prevChapterId: number | null
    nextChapterId: number | null
    prevChapterTitle: string | null
    nextChapterTitle: string | null
    onNavigate: (chapterId: number | null) => void
}) {
    return (
        <div className="mt-12 flex flex-col gap-3 border-t border-border/60 pt-6 sm:flex-row sm:items-stretch sm:justify-between">
            <button
                type="button"
                disabled={prevChapterId === null}
                onClick={() => onNavigate(prevChapterId)}
                className="flex min-w-0 flex-1 items-center gap-2 rounded-2xl border border-border/65 bg-background/55 px-4 py-3 text-left transition hover:border-primary/35 hover:bg-primary/[0.04] disabled:cursor-not-allowed disabled:opacity-35"
            >
                <ArrowLeft className="h-4 w-4 shrink-0 text-primary" />
                <span className="min-w-0">
                    <span className="block text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                        上一章
                    </span>
                    <span className="mt-0.5 block truncate text-sm font-medium text-foreground">
                        {prevChapterTitle ||
                            (prevChapterId !== null ? "上一章" : "已是第一章")}
                    </span>
                </span>
            </button>
            <button
                type="button"
                disabled={nextChapterId === null}
                onClick={() => onNavigate(nextChapterId)}
                className="flex min-w-0 flex-1 items-center justify-end gap-2 rounded-2xl border border-border/65 bg-background/55 px-4 py-3 text-right transition hover:border-primary/35 hover:bg-primary/[0.04] disabled:cursor-not-allowed disabled:opacity-35"
            >
                <span className="min-w-0">
                    <span className="block text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                        下一章
                    </span>
                    <span className="mt-0.5 block truncate text-sm font-medium text-foreground">
                        {nextChapterTitle ||
                            (nextChapterId !== null ? "下一章" : "已是最后一章")}
                    </span>
                </span>
                <ArrowRight className="h-4 w-4 shrink-0 text-primary" />
            </button>
        </div>
    )
}

"use client"

import * as React from "react"
import {
    AlertTriangle,
    BookPlus,
    Check,
    Copy,
    Highlighter,
    NotebookPen,
    Pencil,
    RefreshCw,
    Sparkles,
} from "lucide-react"
import { MarkdownViewer } from "@/components/markdown-viewer"
import {
    saveBlockTranslation,
    type BlockTranslationRead,
    type ReaderAnnotationRead,
    type ReaderBlockRead,
    type ReaderViewMode,
    type TranslationStyle,
} from "@/lib/api"
import { cn } from "@/lib/utils"
import type { BlockTranslationState } from "@/lib/use-viewport-translation"
import {
    ANNOTATION_COLOR_META,
    buildSafeInlineSegments,
} from "./annotation-meta"
import type { AnnotationDraftContext } from "./annotation-editor-popover"

const STYLE_OPTIONS: Array<{ value: TranslationStyle; label: string }> = [
    { value: "standard", label: "标准" },
    { value: "academic", label: "学术" },
    { value: "literal", label: "直译" },
]

export interface BilingualBlockRowProps {
    block: ReaderBlockRead
    mode: ReaderViewMode
    targetLang: string
    style: TranslationStyle
    fontClassName?: string
    highlighted?: boolean
    virtualized?: boolean
    annotations?: ReaderAnnotationRead[]
    translationState?: BlockTranslationState
    onRetranslate: (blockId: number, overrideStyle?: TranslationStyle) => void
    onRetry: (blockId: number) => void
    onEditSaved: (blockId: number, saved: BlockTranslationRead) => void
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

export const BilingualBlockRow = React.memo(function BilingualBlockRow({
    block,
    mode,
    targetLang,
    style,
    fontClassName,
    highlighted = false,
    virtualized = false,
    annotations = [],
    translationState,
    onRetranslate,
    onRetry,
    onEditSaved,
    onAskAI,
    onExcerptToNote,
    onSendToBook,
    onAnnotate,
}: BilingualBlockRowProps) {
    const [styleMenuOpen, setStyleMenuOpen] = React.useState(false)
    const [editing, setEditing] = React.useState(false)
    const [editingText, setEditingText] = React.useState("")
    const [savingEdit, setSavingEdit] = React.useState(false)
    const [editError, setEditError] = React.useState<string | null>(null)
    const [copied, setCopied] = React.useState(false)
    const [copyError, setCopyError] = React.useState(false)
    const copyTimerRef = React.useRef<number | null>(null)

    React.useEffect(() => {
        return () => {
            if (copyTimerRef.current !== null) {
                window.clearTimeout(copyTimerRef.current)
            }
        }
    }, [])

    // A different paragraph or target/style invalidates an in-progress edit.
    React.useEffect(() => {
        setEditing(false)
        setEditingText("")
        setEditError(null)
        setStyleMenuOpen(false)
        setCopied(false)
        setCopyError(false)
    }, [block.id, style, targetLang])

    const isTranslatable = block.translatable !== false
    const isOriginalOnly = mode === "original" || !isTranslatable
    const matchingBlockTranslation =
        block.translation &&
        block.translation.target_lang === targetLang &&
        block.translation.style === style
            ? block.translation
            : undefined
    const resolvedTranslation =
        translationState?.translation ?? matchingBlockTranslation
    const status = !isTranslatable
        ? "idle"
        : (translationState?.status ??
          (matchingBlockTranslation ? "done" : "idle"))
    const translatedText =
        translationState?.text ?? resolvedTranslation?.translated_text ?? ""
    const edited = Boolean(resolvedTranslation?.is_user_edited)
    const showCompanionToolbar = !editing
    const showTranslationToolbar =
        mode !== "original" && isTranslatable && status === "done" && !editing

    const sourceAnnotations = React.useMemo(
        () => annotations.filter((a) => a.target_side === "source"),
        [annotations],
    )
    const matchingTranslationAnnotations = React.useMemo(
        () =>
            annotations.filter(
                (a) =>
                    a.target_side === "translation" &&
                    (!a.target_lang || a.target_lang === targetLang) &&
                    (!a.translation_style || a.translation_style === style),
            ),
        [annotations, targetLang, style],
    )
    const sourceSegments = React.useMemo(
        () => buildSafeInlineSegments(block.source_text, sourceAnnotations),
        [block.source_text, sourceAnnotations],
    )
    const translationSegments = React.useMemo(
        () =>
            buildSafeInlineSegments(
                translatedText,
                matchingTranslationAnnotations,
            ),
        [translatedText, matchingTranslationAnnotations],
    )
    const leadAnnotationColor =
        annotations.length > 0
            ? (ANNOTATION_COLOR_META[annotations[0].color] ??
              ANNOTATION_COLOR_META.amber)
            : null

    const triggerAnnotateFromToolbar = () => {
        if (!onAnnotate) return
        const selectionText =
            typeof window !== "undefined"
                ? (window.getSelection()?.toString() ?? "").trim()
                : ""
        const preferTranslation =
            mode === "translation-only" && Boolean(translatedText.trim())
        const baseText = preferTranslation ? translatedText : block.source_text
        const quote = selectionText || baseText.slice(0, 400)
        const offset =
            selectionText && baseText.includes(selectionText)
                ? baseText.indexOf(selectionText)
                : null
        onAnnotate({
            blockId: block.id,
            targetSide: preferTranslation ? "translation" : "source",
            targetLang: preferTranslation ? targetLang : null,
            translationStyle: preferTranslation ? style : null,
            quoteText: quote,
            startOffset: offset,
            endOffset:
                offset !== null ? offset + selectionText.length : null,
        })
    }

    const originalViewer = sourceSegments ? (
        <div
            className={cn(
                "prose prose-sm max-w-none whitespace-pre-wrap leading-relaxed text-foreground",
                fontClassName,
                block.block_type === "heading" &&
                    "font-display text-2xl font-semibold text-foreground",
            )}
        >
            {sourceSegments.map((seg, idx) =>
                seg.annotation ? (
                    <mark
                        key={`${seg.annotation.id}-${idx}`}
                        title={seg.annotation.note_text || seg.annotation.quote_text}
                        className={
                            (
                                ANNOTATION_COLOR_META[seg.annotation.color] ??
                                ANNOTATION_COLOR_META.amber
                            ).markClass
                        }
                    >
                        {seg.text}
                    </mark>
                ) : (
                    <React.Fragment key={idx}>{seg.text}</React.Fragment>
                ),
            )}
        </div>
    ) : (
        <MarkdownViewer
            content={block.source_text}
            className={cn(
                fontClassName,
                block.block_type === "math" && "overflow-x-auto",
                block.block_type === "heading" &&
                    "font-display text-2xl font-semibold text-foreground",
            )}
        />
    )

    const handleCopyBilingual = async () => {
        const parts = [block.source_text]
        if (translatedText.trim()) parts.push(translatedText)
        try {
            await navigator.clipboard.writeText(parts.join("\n\n"))
            setCopied(true)
            setCopyError(false)
            if (copyTimerRef.current !== null) {
                window.clearTimeout(copyTimerRef.current)
            }
            copyTimerRef.current = window.setTimeout(() => {
                setCopied(false)
                copyTimerRef.current = null
            }, 1600)
        } catch {
            setCopyError(true)
        }
    }

    const startEditing = () => {
        setEditingText(translatedText)
        setEditError(null)
        setEditing(true)
        setStyleMenuOpen(false)
    }

    const handleSaveEdit = async () => {
        if (!editingText.trim()) {
            setEditError("译文不能为空。")
            return
        }
        setSavingEdit(true)
        setEditError(null)
        try {
            const saved = await saveBlockTranslation(block.id, {
                translated_text: editingText,
                target_lang: targetLang,
                style: (resolvedTranslation?.style as TranslationStyle) ?? style,
            })
            onEditSaved(block.id, saved)
            setEditing(false)
            setEditingText("")
        } catch (error: unknown) {
            setEditError(
                error instanceof Error ? error.message : "保存校对失败，请重试。",
            )
        } finally {
            setSavingEdit(false)
        }
    }

    const renderTranslationBody = () => {
        if (editing) {
            return (
                <div className="space-y-2">
                    <textarea
                        value={editingText}
                        onChange={(event) => setEditingText(event.target.value)}
                        aria-label={`校对第 ${block.order_index + 1} 段译文`}
                        className="min-h-[120px] w-full resize-y rounded-2xl border border-primary/30 bg-background/85 px-3 py-2.5 text-sm leading-7 text-foreground shadow-inner outline-none transition focus:border-primary/60 focus:ring-2 focus:ring-primary/15"
                    />
                    {editError && (
                        <p className="text-xs text-destructive">{editError}</p>
                    )}
                    <div className="flex flex-wrap items-center justify-end gap-1.5">
                        <button
                            type="button"
                            onClick={() => {
                                setEditing(false)
                                setEditError(null)
                            }}
                            disabled={savingEdit}
                            className="inline-flex h-7 items-center rounded-full border border-border/70 bg-background/70 px-3 text-[11px] font-semibold text-muted-foreground transition hover:text-foreground disabled:opacity-50"
                        >
                            取消
                        </button>
                        <button
                            type="button"
                            onClick={() => void handleSaveEdit()}
                            disabled={savingEdit || !editingText.trim()}
                            className="inline-flex h-7 items-center gap-1.5 rounded-full bg-primary px-3 text-[11px] font-semibold text-primary-foreground shadow-sm transition hover:bg-primary/90 disabled:opacity-50"
                        >
                            {savingEdit ? (
                                <RefreshCw className="h-3 w-3 animate-spin" />
                            ) : (
                                <Check className="h-3 w-3" />
                            )}
                            {savingEdit ? "保存中…" : "保存校对"}
                        </button>
                    </div>
                </div>
            )
        }
        if (status === "error") {
            return (
                <div className="rounded-2xl border border-destructive/25 bg-destructive/[0.045] px-3.5 py-3">
                    <div className="flex items-start gap-2 text-destructive">
                        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                        <p className="line-clamp-3 min-w-0 flex-1 text-xs leading-5">
                            {translationState?.error ||
                                "本段翻译暂时失败，请稍后重试。"}
                        </p>
                    </div>
                    <button
                        type="button"
                        onClick={() => onRetry(block.id)}
                        className="mt-2 inline-flex h-7 items-center gap-1.5 rounded-full border border-destructive/25 bg-background/70 px-3 text-[11px] font-semibold text-destructive transition hover:bg-destructive/10"
                    >
                        <RefreshCw className="h-3 w-3" />
                        重试
                    </button>
                </div>
            )
        }
        if (status === "streaming") {
            return (
                <div
                    className={cn(
                        "whitespace-pre-wrap break-words text-foreground/90",
                        fontClassName,
                    )}
                    aria-live="polite"
                >
                    {translatedText}
                    <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse rounded-sm bg-primary/55 align-text-bottom" />
                </div>
            )
        }
        if (status === "done" && translatedText) {
            return (
                <div>
                    {edited && (
                        <span className="mb-1.5 inline-flex items-center gap-1 rounded-full border border-primary/20 bg-primary/[0.07] px-2 py-0.5 text-[10px] font-semibold text-primary">
                            <Check className="h-3 w-3" />
                            已校对
                        </span>
                    )}
                    {translationSegments ? (
                        <div
                            className={cn(
                                "prose prose-sm max-w-none whitespace-pre-wrap leading-relaxed text-foreground",
                                fontClassName,
                                block.block_type === "heading" &&
                                    "font-display text-2xl font-semibold text-foreground",
                            )}
                        >
                            {translationSegments.map((seg, idx) =>
                                seg.annotation ? (
                                    <mark
                                        key={`${seg.annotation.id}-${idx}`}
                                        title={
                                            seg.annotation.note_text ||
                                            seg.annotation.quote_text
                                        }
                                        className={
                                            (
                                                ANNOTATION_COLOR_META[
                                                    seg.annotation.color
                                                ] ?? ANNOTATION_COLOR_META.amber
                                            ).markClass
                                        }
                                    >
                                        {seg.text}
                                    </mark>
                                ) : (
                                    <React.Fragment key={idx}>
                                        {seg.text}
                                    </React.Fragment>
                                ),
                            )}
                        </div>
                    ) : (
                        <MarkdownViewer
                            content={translatedText}
                            className={cn(
                                fontClassName,
                                block.block_type === "heading" &&
                                    "font-display text-2xl font-semibold text-foreground",
                            )}
                        />
                    )}
                </div>
            )
        }
        return (
            <div className="flex min-h-7 items-center gap-1.5 text-xs text-muted-foreground/80">
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-primary/55" />
                等待进入视口后翻译…
            </div>
        )
    }

    const toolbar = (
        <div className="absolute -top-3 right-2 z-20 opacity-100 transition md:pointer-events-none md:opacity-0 md:group-hover:pointer-events-auto md:group-hover:opacity-100 md:focus-within:pointer-events-auto md:focus-within:opacity-100">
            <div className="relative flex items-center gap-0.5 whitespace-nowrap rounded-full border border-border/70 bg-popover/95 p-1 shadow-[0_6px_20px_rgba(44,35,26,0.12)] backdrop-blur">
                {onAskAI && (
                    <button
                        type="button"
                        onClick={() => onAskAI(block, resolvedTranslation)}
                        title="就本段问 AI"
                        className="inline-flex h-6 items-center gap-1 rounded-full px-2 text-[10px] font-semibold text-muted-foreground transition hover:bg-primary/10 hover:text-primary"
                    >
                        <Sparkles className="h-3 w-3" />
                        问 AI
                    </button>
                )}
                {onAnnotate && (
                    <button
                        type="button"
                        onClick={triggerAnnotateFromToolbar}
                        title="高亮并批注本段（支持先划词）"
                        className="inline-flex h-6 items-center gap-1 rounded-full px-2 text-[10px] font-semibold text-muted-foreground transition hover:bg-amber-500/15 hover:text-amber-700 dark:hover:text-amber-300"
                    >
                        <Highlighter className="h-3 w-3" />
                        高亮批注
                    </button>
                )}
                {onExcerptToNote && (
                    <button
                        type="button"
                        onClick={() =>
                            onExcerptToNote(block, resolvedTranslation)
                        }
                        title="摘录到阅读笔记"
                        className="inline-flex h-6 items-center gap-1 rounded-full px-2 text-[10px] font-semibold text-muted-foreground transition hover:bg-primary/10 hover:text-primary"
                    >
                        <NotebookPen className="h-3 w-3" />
                        摘录到笔记
                    </button>
                )}
                {onSendToBook && (
                    <button
                        type="button"
                        onClick={() => onSendToBook(block, resolvedTranslation)}
                        title="加入书稿素材箱"
                        aria-label="加入书稿素材"
                        className="inline-flex h-6 items-center gap-1 rounded-full px-2 text-[10px] font-semibold text-muted-foreground transition hover:bg-primary/10 hover:text-primary"
                    >
                        <BookPlus className="h-3 w-3" />
                        加入书稿素材
                    </button>
                )}
                <button
                    type="button"
                    onClick={() => void handleCopyBilingual()}
                    title={
                        translatedText.trim()
                            ? "复制原文与译文"
                            : "复制原文"
                    }
                    className="inline-flex h-6 items-center gap-1 rounded-full px-2 text-[10px] font-semibold text-muted-foreground transition hover:bg-primary/10 hover:text-primary"
                >
                    <Copy className="h-3 w-3" />
                    {copied ? "已复制" : "复制"}
                </button>
                {showTranslationToolbar && (
                    <>
                        <span
                            aria-hidden="true"
                            className="mx-0.5 h-4 w-px bg-border/70"
                        />
                        <button
                            type="button"
                            onClick={() => setStyleMenuOpen((value) => !value)}
                            aria-expanded={styleMenuOpen}
                            title="重译（标准/学术/直译）"
                            className="inline-flex h-6 items-center gap-1 rounded-full px-2 text-[10px] font-semibold text-muted-foreground transition hover:bg-primary/10 hover:text-primary"
                        >
                            <RefreshCw className="h-3 w-3" />
                            重译
                        </button>
                        <button
                            type="button"
                            onClick={startEditing}
                            title="校对编辑译文"
                            className="inline-flex h-6 items-center gap-1 rounded-full px-2 text-[10px] font-semibold text-muted-foreground transition hover:bg-primary/10 hover:text-primary"
                        >
                            <Pencil className="h-3 w-3" />
                            校对编辑
                        </button>
                        {styleMenuOpen && (
                            <div className="absolute right-0 top-full z-30 mt-1 flex items-center gap-0.5 rounded-full border border-border/70 bg-popover p-1 shadow-lg">
                                {STYLE_OPTIONS.map((option) => (
                                    <button
                                        key={option.value}
                                        type="button"
                                        onClick={() => {
                                            setStyleMenuOpen(false)
                                            onRetranslate(
                                                block.id,
                                                option.value,
                                            )
                                        }}
                                        className={cn(
                                            "h-6 rounded-full px-2.5 text-[10px] font-semibold transition",
                                            style === option.value
                                                ? "bg-primary text-primary-foreground"
                                                : "text-muted-foreground hover:bg-primary/10 hover:text-primary",
                                        )}
                                    >
                                        {option.label}
                                    </button>
                                ))}
                            </div>
                        )}
                    </>
                )}
            </div>
            {copyError && (
                <span className="mt-1 block text-right text-[10px] text-destructive">
                    复制失败，请检查浏览器权限
                </span>
            )}
        </div>
    )

    const rowStyle = virtualized
        ? ({
              contentVisibility: "auto",
              containIntrinsicSize: "auto 140px",
          } as React.CSSProperties)
        : undefined

    const annotationBadge =
        annotations.length > 0 ? (
            <div className="mb-1.5 flex items-center gap-1.5">
                <span className="inline-flex items-center gap-1 rounded-full border border-amber-400/50 bg-amber-50/90 px-2 py-0.5 text-[10px] font-medium text-amber-800 dark:bg-amber-500/15 dark:text-amber-200">
                    <Highlighter className="h-2.5 w-2.5" />
                    {annotations.length} 条批注
                </span>
            </div>
        ) : null

    if (isOriginalOnly) {
        return (
            <div
                id={`block-${block.id}`}
                data-block-id={block.id}
                style={rowStyle}
                className={cn(
                    "group relative scroll-mt-28 rounded-2xl bg-transparent transition-colors duration-1000",
                    leadAnnotationColor &&
                        cn("border-l-2 pl-3", leadAnnotationColor.borderClass),
                    highlighted &&
                        "-mx-3 bg-amber-100/80 px-3 py-3 ring-1 ring-amber-300/70 dark:bg-amber-500/15 dark:ring-amber-400/30",
                )}
            >
                {showCompanionToolbar && toolbar}
                {annotationBadge}
                {originalViewer}
            </div>
        )
    }

    const translationContent = (
        <div className="min-w-0">
            {mode === "interleaved" ? (
                <div className="mt-3 rounded-r-xl border-l-2 border-primary/40 bg-muted/35 py-2 pl-3.5 pr-3">
                    {renderTranslationBody()}
                </div>
            ) : (
                renderTranslationBody()
            )}
        </div>
    )

    return (
        <div
            id={`block-${block.id}`}
            data-block-id={block.id}
            style={rowStyle}
            className={cn(
                "group relative scroll-mt-28 rounded-2xl bg-transparent transition-colors duration-300 hover:bg-primary/[0.04] focus-within:bg-primary/[0.04]",
                leadAnnotationColor &&
                    cn("border-l-2 pl-3", leadAnnotationColor.borderClass),
                highlighted &&
                    "-mx-3 bg-amber-100/80 px-3 py-3 ring-1 ring-amber-300/70 duration-1000 dark:bg-amber-500/15 dark:ring-amber-400/30",
            )}
        >
            {showCompanionToolbar && toolbar}
            {annotationBadge}

            {mode === "side-by-side" ? (
                <div className="grid grid-cols-1 items-start gap-6 md:grid-cols-2">
                    <div className="min-w-0">{originalViewer}</div>
                    <div className="min-w-0 border-t border-border/45 pt-3 md:border-l md:border-t-0 md:pl-6 md:pt-0">
                        {translationContent}
                    </div>
                </div>
            ) : mode === "interleaved" ? (
                <div className="min-w-0">
                    {originalViewer}
                    {translationContent}
                </div>
            ) : (
                <div className="min-w-0">{translationContent}</div>
            )}
        </div>
    )
})

"use client";

import * as React from "react";
import { FileText } from "lucide-react";
import { MarkdownViewer } from "@/components/markdown-viewer";
import { cn } from "@/lib/utils";
import type { BeatItem, ChapterStatus } from "@/lib/api/books";
import { BeatSheetCard } from "./beat-sheet-card";
import type { EditorViewMode } from "./book-toolbar";

interface ChapterEditorPaneProps {
    title: string;
    onTitleChange: (value: string) => void;
    content: string;
    onContentChange: (value: string) => void;
    viewMode: EditorViewMode;
    status: string;
    onStatusChange: (status: ChapterStatus) => void;
    targetWordCount: number | null;
    onTargetWordCountChange: (value: number | null) => void;
    outlineBrief: string;
    onOutlineBriefChange: (value: string) => void;
    beats: BeatItem[];
    onBeatsChange: (beats: BeatItem[]) => void;
    beatsExpanded: boolean;
    onToggleBeats: () => void;
    wordCount: number;
    citationCount: number;
    saving: boolean;
    /** v0.4.0 M2: AI selection bar rendered above the editor when text is selected. */
    selectionBar?: React.ReactNode;
    onSelectionChange?: (selection: {
        start: number;
        end: number;
        text: string;
    } | null) => void;
    /** Controlled caret insertion target used by the companion drawer. */
    caretRequest?: { text: string; token: number } | null;
    onCaretHandled?: () => void;
}

export function estimateChapterWords(markdown: string): number {
    if (!markdown) {
        return 0;
    }
    const cleaned = markdown
        .replace(/<!--[\s\S]*?-->/g, "")
        .replace(/^[ \t]*(?:```|~~~)[^\n]*$/gm, "")
        .replace(/\]\([^)]*\)/g, "]")
        .replace(/<(?:https?|mailto|ftp):[^>\s]*>/gi, "");
    const cjk = (cleaned.match(/[\u4e00-\u9fff]/g) ?? []).length;
    const tokens = (
        cleaned
            .replace(/[\u4e00-\u9fff]/g, " ")
            .match(/[A-Za-z0-9_]+(?:[-'][A-Za-z0-9_]+)*/g) ?? []
    ).length;
    return cjk + tokens;
}

export function ChapterEditorPane({
    title,
    onTitleChange,
    content,
    onContentChange,
    viewMode,
    status,
    onStatusChange,
    targetWordCount,
    onTargetWordCountChange,
    outlineBrief,
    onOutlineBriefChange,
    beats,
    onBeatsChange,
    beatsExpanded,
    onToggleBeats,
    wordCount,
    citationCount,
    saving,
    selectionBar,
    onSelectionChange,
    caretRequest,
    onCaretHandled,
}: ChapterEditorPaneProps) {
    const textareaRef = React.useRef<HTMLTextAreaElement | null>(null);

    const emitSelection = React.useCallback(() => {
        const target = textareaRef.current;
        if (!target || !onSelectionChange) {
            return;
        }
        const start = target.selectionStart ?? 0;
        const end = target.selectionEnd ?? 0;
        if (end <= start) {
            onSelectionChange(null);
            return;
        }
        onSelectionChange({
            start,
            end,
            text: content.slice(start, end),
        });
    }, [content, onSelectionChange]);

    React.useEffect(() => {
        if (!caretRequest) {
            return;
        }
        const target = textareaRef.current;
        if (!target) {
            return;
        }
        const start = target.selectionStart ?? content.length;
        const end = target.selectionEnd ?? start;
        const next = `${content.slice(0, start)}${caretRequest.text}${content.slice(end)}`;
        onContentChange(next);
        const caret = start + caretRequest.text.length;
        requestAnimationFrame(() => {
            target.focus();
            target.selectionStart = caret;
            target.selectionEnd = caret;
        });
        onCaretHandled?.();
    }, [caretRequest, content, onCaretHandled, onContentChange]);

    const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
        if (event.key === "Tab") {
            event.preventDefault();
            const target = event.currentTarget;
            const start = target.selectionStart;
            const end = target.selectionEnd;
            const next = `${content.slice(0, start)}  ${content.slice(end)}`;
            onContentChange(next);
            requestAnimationFrame(() => {
                target.selectionStart = start + 2;
                target.selectionEnd = start + 2;
            });
        }
    };

    const editor = (
        <textarea
            ref={textareaRef}
            aria-label="章节正文"
            value={content}
            onChange={(event) => onContentChange(event.target.value)}
            onKeyDown={handleKeyDown}
            onSelect={emitSelection}
            onMouseUp={emitSelection}
            placeholder="从这里开始写作。支持 Markdown、表格与 $$LaTeX$$ 公式。"
            spellCheck={false}
            className="min-h-[24rem] w-full flex-1 resize-none rounded-2xl border border-border/60 bg-background/70 px-4 py-3 font-serif text-[15px] leading-7 text-foreground outline-none transition focus:border-primary/50"
        />
    );

    const preview = (
        <div className="min-h-[24rem] flex-1 overflow-y-auto rounded-2xl border border-border/60 bg-background/70 px-5 py-4">
            {content.trim() ? (
                <MarkdownViewer content={content} />
            ) : (
                <p className="text-sm text-muted-foreground">
                    还没有正文。切换到「编辑」开始写作，右侧会实时呈现排版效果。
                </p>
            )}
        </div>
    );

    return (
        <div className="flex min-h-0 flex-1 flex-col gap-2">
            <div className="flex items-center gap-2">
                <FileText className="h-4 w-4 shrink-0 text-primary" />
                <input
                    aria-label="章节标题"
                    value={title}
                    onChange={(event) => onTitleChange(event.target.value)}
                    className="min-w-0 flex-1 rounded-xl border border-transparent bg-transparent px-1 py-0.5 font-display text-xl text-foreground outline-none focus:border-border/70"
                />
            </div>

            <BeatSheetCard
                expanded={beatsExpanded}
                onToggle={onToggleBeats}
                status={status}
                onStatusChange={onStatusChange}
                targetWordCount={targetWordCount}
                onTargetWordCountChange={onTargetWordCountChange}
                outlineBrief={outlineBrief}
                onOutlineBriefChange={onOutlineBriefChange}
                beats={beats}
                onBeatsChange={onBeatsChange}
            />

            {selectionBar}

            {viewMode === "edit" ? (
                editor
            ) : viewMode === "split" ? (
                <div className="grid min-h-0 flex-1 grid-cols-1 gap-2 lg:grid-cols-2">
                    {editor}
                    {preview}
                </div>
            ) : (
                preview
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 rounded-full border border-border/60 bg-card/40 px-3 py-1.5 text-[11px] text-muted-foreground">
                <div className="flex flex-wrap items-center gap-3">
                    <span>本章字数 {wordCount.toLocaleString("zh-CN")}</span>
                    <span>
                        目标{" "}
                        {targetWordCount
                            ? `${targetWordCount.toLocaleString("zh-CN")} 字`
                            : "未设定"}
                    </span>
                    <span>已引用 {citationCount} 处来源</span>
                </div>
                <span className={cn(saving && "text-primary")}>
                    {saving ? "正在保存…" : "自动保存已开启（停止输入 1.5 秒）"}
                </span>
            </div>
        </div>
    );
}

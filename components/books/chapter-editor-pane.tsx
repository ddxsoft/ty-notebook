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
    /** v0.4.0 M3: material suggestions for the `[@` quick-citation menu. */
    sourceSuggestions?: SourceSuggestion[];
    onDraftChapter?: () => void;
    locateExcerpt?: { text: string; token: number } | null;
    onLocateHandled?: () => void;
}

export interface SourceSuggestion {
    citation_key: string;
    title: string;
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
    sourceSuggestions = [],
    onDraftChapter,
    locateExcerpt,
    onLocateHandled,
}: ChapterEditorPaneProps) {
    const textareaRef = React.useRef<HTMLTextAreaElement | null>(null);
    const [mention, setMention] = React.useState<{
        start: number;
        end: number;
        query: string;
    } | null>(null);
    const [mentionIndex, setMentionIndex] = React.useState(0);

    React.useEffect(() => {
        if (!locateExcerpt) {
            return;
        }
        const target = textareaRef.current;
        if (!target) {
            return;
        }
        const value = target.value || content;
        const index = value.indexOf(locateExcerpt.text);
        if (index < 0) {
            // The chapter body may still be loading; retry on the next render.
            return;
        }
        target.focus();
        target.setSelectionRange(index, index + locateExcerpt.text.length);
        onLocateHandled?.();
    }, [content, locateExcerpt, onLocateHandled]);

    const matches = React.useMemo(() => {
        if (!mention) {
            return [];
        }
        const needle = mention.query.trim().toLowerCase();
        return sourceSuggestions.filter((source) => {
            if (!source.citation_key) {
                return false;
            }
            if (!needle) {
                return true;
            }
            return (
                source.title.toLowerCase().includes(needle) ||
                source.citation_key.toLowerCase().includes(needle)
            );
        });
    }, [mention, sourceSuggestions]);

    const pickSuggestion = React.useCallback(
        (source: SourceSuggestion) => {
            if (!mention) {
                return;
            }
            const target = textareaRef.current;
            const value = target?.value ?? content;
            const handle = `[citation:${source.citation_key}]`;
            const next = `${value.slice(0, mention.start)}${handle}${value.slice(
                mention.end,
            )}`;
            onContentChange(next);
            setMention(null);
            setMentionIndex(0);
            const caret = mention.start + handle.length;
            requestAnimationFrame(() => {
                target?.focus();
                if (target) {
                    target.selectionStart = caret;
                    target.selectionEnd = caret;
                }
            });
        },
        [content, mention, onContentChange],
    );

    const handleContentChange = (
        event: React.ChangeEvent<HTMLTextAreaElement>,
    ) => {
        const value = event.target.value;
        onContentChange(value);
        if (sourceSuggestions.length === 0) {
            setMention(null);
            return;
        }
        let caret =
            event.target.selectionStart === null
                ? value.length
                : event.target.selectionStart;
        // Programmatic value changes (and some IME resets) report caret 0 even
        // though the text now ends at the new value; treat that as end-of-text.
        if (caret === 0 && value.length > 0) {
            caret = value.length;
        }
        const before = value.slice(0, caret);
        const match = /\[@([^\s\]]*)$/.exec(before);
        if (match) {
            setMention({
                start: caret - match[0].length,
                end: caret,
                query: match[1],
            });
            setMentionIndex(0);
        } else {
            setMention(null);
        }
    };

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
        if (mention && matches.length > 0) {
            if (event.key === "ArrowDown") {
                event.preventDefault();
                setMentionIndex((index) => (index + 1) % matches.length);
                return;
            }
            if (event.key === "ArrowUp") {
                event.preventDefault();
                setMentionIndex(
                    (index) => (index - 1 + matches.length) % matches.length,
                );
                return;
            }
            if (event.key === "Enter") {
                event.preventDefault();
                pickSuggestion(matches[mentionIndex] ?? matches[0]);
                return;
            }
            if (event.key === "Escape") {
                event.preventDefault();
                setMention(null);
                return;
            }
        }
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
            onChange={handleContentChange}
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
                onDraftChapter={onDraftChapter}
            />

            {mention && matches.length > 0 ? (
                <div
                    role="listbox"
                    aria-label="引用素材补全"
                    className="z-20 max-h-48 space-y-0.5 overflow-y-auto rounded-2xl border border-border/70 bg-popover p-1 shadow-lg"
                >
                    {matches.map((source, index) => (
                        <button
                            key={source.citation_key}
                            type="button"
                            role="option"
                            aria-selected={index === mentionIndex}
                            onMouseDown={(event) => event.preventDefault()}
                            onClick={() => pickSuggestion(source)}
                            className={cn(
                                "flex w-full items-center justify-between gap-2 rounded-xl px-2 py-1 text-left text-[11px] transition",
                                index === mentionIndex
                                    ? "bg-primary/10 text-primary"
                                    : "text-foreground hover:bg-muted/60",
                            )}
                        >
                            <span className="truncate">{source.title}</span>
                            <span className="shrink-0 font-mono text-[9px] text-muted-foreground">
                                {source.citation_key}
                            </span>
                        </button>
                    ))}
                </div>
            ) : null}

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

"use client";

import * as React from "react";
import { Highlighter, Loader2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type {
    ReaderAnnotationColor,
    ReaderAnnotationKind,
    ReaderAnnotationRead,
} from "@/lib/api";
import {
    ANNOTATION_COLOR_META,
    ANNOTATION_COLOR_ORDER,
    ANNOTATION_KIND_LIST,
} from "./annotation-meta";

export interface AnnotationDraftContext {
    blockId: number;
    targetSide: "source" | "translation";
    targetLang?: string | null;
    translationStyle?: string | null;
    quoteText: string;
    startOffset?: number | null;
    endOffset?: number | null;
    editingAnnotation?: ReaderAnnotationRead | null;
}

export interface AnnotationEditorPopoverProps {
    open: boolean;
    draft: AnnotationDraftContext | null;
    submitting?: boolean;
    error?: string | null;
    onClose: () => void;
    onSubmit: (values: {
        quoteText: string;
        color: ReaderAnnotationColor;
        kind: ReaderAnnotationKind;
        noteText: string;
        tags: string[];
    }) => void | Promise<void>;
}

function parseTags(raw: string): string[] {
    return raw
        .split(/[,，、\n]/)
        .map((item) => item.trim())
        .filter(Boolean);
}

export function AnnotationEditorPopover({
    open,
    draft,
    submitting = false,
    error = null,
    onClose,
    onSubmit,
}: AnnotationEditorPopoverProps) {
    const [quoteText, setQuoteText] = React.useState("");
    const [color, setColor] = React.useState<ReaderAnnotationColor>("amber");
    const [kind, setKind] = React.useState<ReaderAnnotationKind>("note");
    const [noteText, setNoteText] = React.useState("");
    const [tagsRaw, setTagsRaw] = React.useState("");

    React.useEffect(() => {
        if (!open || !draft) return;
        const editing = draft.editingAnnotation;
        setQuoteText(editing?.quote_text ?? draft.quoteText);
        setColor(editing?.color ?? "amber");
        setKind(editing?.kind ?? "note");
        setNoteText(editing?.note_text ?? "");
        setTagsRaw((editing?.tags ?? []).join("，"));
    }, [open, draft]);

    if (!open || !draft) return null;

    const researchKinds = ANNOTATION_KIND_LIST.filter(
        (item) => item.group === "research",
    );
    const creativeKinds = ANNOTATION_KIND_LIST.filter(
        (item) => item.group === "creative",
    );

    const handleSubmit = (event: React.FormEvent) => {
        event.preventDefault();
        if (!quoteText.trim()) return;
        void onSubmit({
            quoteText: quoteText.trim(),
            color,
            kind,
            noteText: noteText.trim(),
            tags: parseTags(tagsRaw),
        });
    };

    return (
        <div
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-[1px]"
            role="dialog"
            aria-modal="true"
            aria-label={draft.editingAnnotation ? "编辑阅读批注" : "新建高亮批注"}
        >
            <form
                onSubmit={handleSubmit}
                className="w-full max-w-lg rounded-2xl border border-border/80 bg-card p-5 shadow-2xl"
            >
                <div className="mb-4 flex items-center justify-between">
                    <div className="flex items-center gap-2">
                        <Highlighter className="h-4 w-4 text-primary" />
                        <h3 className="font-display text-base font-semibold text-foreground">
                            {draft.editingAnnotation
                                ? "编辑阅读批注"
                                : "新建高亮批注"}
                        </h3>
                        <span className="rounded-full border border-border/70 bg-muted px-2 py-0.5 text-[10px] text-muted-foreground">
                            {draft.targetSide === "translation"
                                ? `译文${draft.targetLang ? ` · ${draft.targetLang}` : ""}`
                                : "原文"}
                        </span>
                    </div>
                    <button
                        type="button"
                        onClick={onClose}
                        aria-label="关闭批注弹窗"
                        className="inline-flex h-7 w-7 items-center justify-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground"
                    >
                        <X className="h-4 w-4" />
                    </button>
                </div>

                <div className="space-y-3.5">
                    <div>
                        <label className="mb-1 block text-xs font-medium text-muted-foreground">
                            摘录片段
                        </label>
                        <textarea
                            value={quoteText}
                            onChange={(e) => setQuoteText(e.target.value)}
                            rows={2}
                            required
                            className="w-full rounded-xl border border-border/80 bg-background/70 px-3 py-2 text-xs text-foreground focus:border-primary focus:outline-none"
                        />
                    </div>

                    <div className="flex items-center gap-2">
                        <span className="text-xs font-medium text-muted-foreground">
                            高亮颜色
                        </span>
                        <div className="flex items-center gap-1.5">
                            {ANNOTATION_COLOR_ORDER.map((c) => {
                                const meta = ANNOTATION_COLOR_META[c];
                                return (
                                    <button
                                        key={c}
                                        type="button"
                                        title={meta.label}
                                        aria-label={meta.label}
                                        aria-pressed={color === c}
                                        onClick={() => setColor(c)}
                                        className={cn(
                                            "h-5 w-5 rounded-full transition",
                                            meta.swatchClass,
                                            color === c
                                                ? "ring-2 ring-primary ring-offset-2 ring-offset-card"
                                                : "opacity-70 hover:opacity-100",
                                        )}
                                    />
                                );
                            })}
                        </div>
                    </div>

                    <div className="space-y-2">
                        <span className="block text-xs font-medium text-muted-foreground">
                            分类标签（研学 / 创作双模）
                        </span>
                        <div className="flex flex-wrap gap-1.5">
                            {researchKinds.map((item) => (
                                <button
                                    key={item.key}
                                    type="button"
                                    onClick={() => setKind(item.key)}
                                    className={cn(
                                        "rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition",
                                        kind === item.key
                                            ? "border-primary bg-primary text-primary-foreground"
                                            : "border-border/70 bg-background text-muted-foreground hover:border-primary/40",
                                    )}
                                >
                                    {item.label}
                                </button>
                            ))}
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                            {creativeKinds.map((item) => (
                                <button
                                    key={item.key}
                                    type="button"
                                    onClick={() => setKind(item.key)}
                                    className={cn(
                                        "rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition",
                                        kind === item.key
                                            ? "border-primary bg-primary text-primary-foreground"
                                            : "border-border/70 bg-background text-muted-foreground hover:border-primary/40",
                                    )}
                                >
                                    {item.label}
                                </button>
                            ))}
                        </div>
                    </div>

                    <div>
                        <label className="mb-1 block text-xs font-medium text-muted-foreground">
                            批注思考
                        </label>
                        <textarea
                            value={noteText}
                            onChange={(e) => setNoteText(e.target.value)}
                            rows={3}
                            placeholder="记录你的观点、质疑、关联章节或写作灵感…"
                            className="w-full rounded-xl border border-border/80 bg-background/70 px-3 py-2 text-xs text-foreground focus:border-primary focus:outline-none"
                        />
                    </div>

                    <div>
                        <label className="mb-1 block text-xs font-medium text-muted-foreground">
                            自定义标签（逗号或顿号分隔）
                        </label>
                        <input
                            type="text"
                            value={tagsRaw}
                            onChange={(e) => setTagsRaw(e.target.value)}
                            placeholder="例如：最小作用量，第三章素材"
                            className="w-full rounded-xl border border-border/80 bg-background/70 px-3 py-1.5 text-xs text-foreground focus:border-primary focus:outline-none"
                        />
                    </div>

                    {error && (
                        <p className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-1.5 text-xs text-destructive">
                            {error}
                        </p>
                    )}
                </div>

                <div className="mt-5 flex justify-end gap-2">
                    <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={onClose}
                        disabled={submitting}
                    >
                        取消
                    </Button>
                    <Button
                        type="submit"
                        size="sm"
                        disabled={submitting || !quoteText.trim()}
                    >
                        {submitting && (
                            <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                        )}
                        保存批注
                    </Button>
                </div>
            </form>
        </div>
    );
}

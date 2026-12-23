"use client";

import * as React from "react";
import { Loader2, Sparkles, Square, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { streamBookInlineEdit } from "@/lib/api";
import type {
    InlineDiffSummary,
    InlineEditAction,
} from "@/lib/api/books";

export const INLINE_ACTIONS: Array<{
    key: InlineEditAction;
    label: string;
}> = [
    { key: "expand", label: "扩写" },
    { key: "condense", label: "精简" },
    { key: "rewrite_academic", label: "学术化" },
    { key: "rewrite_accessible", label: "通俗化" },
    { key: "add_evidence", label: "补证据" },
    { key: "de_ai", label: "去 AI 味" },
    { key: "custom", label: "自定义" },
];

export interface InlineAiDiffBarProps {
    bookId: number;
    chapterId: number;
    selectedText: string;
    selectionStart: number;
    selectionEnd: number;
    onAdopt: (payload: {
        replacementText: string;
        actionLabel: string;
        selectionStart: number;
        selectionEnd: number;
        citations?: Record<string, unknown>;
    }) => void;
    onDismiss: () => void;
}

type Phase = "idle" | "streaming" | "done" | "error";

interface InlineResult {
    replacementText: string;
    actionLabel: string;
    diff: InlineDiffSummary;
    citations?: Record<string, unknown>;
}

function wordDelta(original: string, next: string): number {
    const count = (value: string) => Array.from(value.replace(/\s/g, "")).length;
    return count(next) - count(original);
}

export function InlineAiDiffBar({
    bookId,
    chapterId,
    selectedText,
    selectionStart,
    selectionEnd,
    onAdopt,
    onDismiss,
}: InlineAiDiffBarProps) {
    const [phase, setPhase] = React.useState<Phase>("idle");
    const [activeAction, setActiveAction] = React.useState<InlineEditAction | null>(
        null,
    );
    const [customInstruction, setCustomInstruction] = React.useState("");
    const [streamText, setStreamText] = React.useState("");
    const [result, setResult] = React.useState<InlineResult | null>(null);
    const [error, setError] = React.useState<string | null>(null);
    const abortRef = React.useRef<AbortController | null>(null);

    React.useEffect(
        () => () => {
            abortRef.current?.abort();
        },
        [],
    );

    React.useEffect(() => {
        abortRef.current?.abort();
        abortRef.current = null;
        setPhase("idle");
        setActiveAction(null);
        setStreamText("");
        setResult(null);
        setError(null);
    }, [bookId, chapterId, selectedText, selectionStart, selectionEnd]);

    const run = React.useCallback(
        async (action: InlineEditAction) => {
            if (action === "custom" && !customInstruction.trim()) {
                setError("请先填写自定义指令");
                return;
            }
            abortRef.current?.abort();
            const controller = new AbortController();
            abortRef.current = controller;
            setActiveAction(action);
            setPhase("streaming");
            setStreamText("");
            setResult(null);
            setError(null);
            let collectedCitations: Record<string, unknown> = {};
            const label =
                INLINE_ACTIONS.find((item) => item.key === action)?.label ?? "改写";
            try {
                await streamBookInlineEdit(
                    bookId,
                    chapterId,
                    {
                        selected_text: selectedText,
                        action,
                        custom_instruction:
                            action === "custom"
                                ? customInstruction.trim()
                                : undefined,
                    },
                    {
                        onCitationMap: (citations) => {
                            collectedCitations = {
                                ...collectedCitations,
                                ...citations,
                            };
                        },
                        onDelta: (text) =>
                            setStreamText((current) => current + text),
                        onDone: (payload) => {
                            const mergedCitations = {
                                ...collectedCitations,
                                ...(payload.citations ?? {}),
                            };
                            setResult({
                                replacementText: payload.replacement_text,
                                actionLabel: label,
                                diff: payload.diff,
                                citations:
                                    Object.keys(mergedCitations).length > 0
                                        ? mergedCitations
                                        : undefined,
                            });
                            setPhase("done");
                        },
                        onError: (message) => {
                            setError(message);
                            setPhase("error");
                        },
                    },
                    controller.signal,
                );
            } catch (err) {
                if ((err as Error)?.name === "AbortError") {
                    setPhase("idle");
                    return;
                }
                setError(err instanceof Error ? err.message : "改写失败");
                setPhase("error");
            } finally {
                if (abortRef.current === controller) {
                    abortRef.current = null;
                }
            }
        },
        [bookId, chapterId, customInstruction, selectedText],
    );

    const stop = () => {
        abortRef.current?.abort();
        abortRef.current = null;
        setPhase("idle");
    };

    const preview = result?.replacementText ?? streamText;
    const delta = result ? wordDelta(selectedText, result.replacementText) : 0;

    return (
        <div
            role="dialog"
            aria-label="划词 AI 改写"
            data-testid="inline-ai-diff-bar"
            onMouseDown={(event) => event.preventDefault()}
            className="space-y-2 rounded-2xl border border-primary/30 bg-card/95 p-2.5 shadow-lg"
        >
            <div className="flex flex-wrap items-center gap-1">
                <Sparkles className="h-3.5 w-3.5 shrink-0 text-primary" />
                {INLINE_ACTIONS.map((action) => (
                    <button
                        key={action.key}
                        type="button"
                        aria-pressed={activeAction === action.key}
                        disabled={phase === "streaming"}
                        onClick={() => void run(action.key)}
                        className={cn(
                            "rounded-full border px-2 py-0.5 text-[11px] transition disabled:opacity-50",
                            activeAction === action.key
                                ? "border-primary/40 bg-primary/10 font-semibold text-primary"
                                : "border-border/60 bg-background/70 text-muted-foreground hover:border-primary/30",
                        )}
                    >
                        {action.label}
                    </button>
                ))}
                <button
                    type="button"
                    aria-label="放弃划词改写"
                    onClick={onDismiss}
                    className="ml-auto rounded-full p-1 text-muted-foreground transition hover:text-foreground"
                >
                    <X className="h-3.5 w-3.5" />
                </button>
            </div>

            {activeAction === "custom" || phase === "idle" ? (
                <div className="flex items-center gap-1.5">
                    <input
                        aria-label="自定义指令"
                        value={customInstruction}
                        onChange={(event) => setCustomInstruction(event.target.value)}
                        placeholder="自定义指令，如：改写成给高中生看的版本"
                        className="min-w-0 flex-1 rounded-full border border-border/60 bg-background/70 px-2.5 py-1 text-[11px] outline-none focus:border-primary/40"
                    />
                    <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="h-6 shrink-0 rounded-full px-2 text-[10px]"
                        disabled={phase === "streaming"}
                        onClick={() => void run("custom")}
                    >
                        应用自定义
                    </Button>
                </div>
            ) : null}

            {phase === "streaming" ? (
                <div className="flex items-center gap-2 rounded-xl border border-border/60 bg-background/60 px-2.5 py-1.5 text-[11px] text-muted-foreground">
                    <Loader2 className="h-3 w-3 animate-spin text-primary" />
                    正在生成…
                    <span className="min-w-0 flex-1 truncate text-foreground/80">
                        {streamText}
                    </span>
                    <button
                        type="button"
                        aria-label="停止生成"
                        onClick={stop}
                        className="inline-flex items-center gap-1 rounded-full border border-border/60 px-2 py-0.5 text-[10px]"
                    >
                        <Square className="h-2.5 w-2.5" />
                        停止
                    </button>
                </div>
            ) : null}

            {error ? (
                <p role="alert" className="text-[11px] text-destructive">
                    {error}
                </p>
            ) : null}

            {result ? (
                <div className="space-y-1.5">
                    <div className="flex items-center gap-2 text-[10px] text-muted-foreground">
                        <span>红绿差异预览</span>
                        <span
                            className={cn(
                                "rounded-full border px-1.5 py-0 text-[10px]",
                                delta >= 0
                                    ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                                    : "border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300",
                            )}
                        >
                            {delta >= 0 ? `+${delta}` : delta} 字
                        </span>
                        <span>
                            +{result.diff.added_lines} / -{result.diff.removed_lines} 行
                        </span>
                    </div>
                    <div className="max-h-40 space-y-0.5 overflow-y-auto rounded-xl border border-border/60 bg-background/60 p-2 font-mono text-[11px] leading-5">
                        {result.diff.lines.map((line, index) => (
                            <p
                                key={`${line.op}-${index}`}
                                className={cn(
                                    "whitespace-pre-wrap break-words",
                                    line.op === "insert" &&
                                        "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
                                    line.op === "delete" &&
                                        "bg-rose-500/10 text-rose-700 line-through dark:text-rose-300",
                                )}
                            >
                                {line.op === "insert"
                                    ? "+ "
                                    : line.op === "delete"
                                      ? "- "
                                      : "  "}
                                {line.text}
                            </p>
                        ))}
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                        <Button
                            type="button"
                            size="sm"
                            className="h-7 rounded-full px-2.5 text-[11px]"
                            onClick={() =>
                                onAdopt({
                                    replacementText: result.replacementText,
                                    actionLabel: result.actionLabel,
                                    selectionStart,
                                    selectionEnd,
                                    citations: result.citations,
                                })
                            }
                        >
                            采纳（自动留快照）
                        </Button>
                        <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="h-7 rounded-full px-2.5 text-[11px]"
                            onClick={() =>
                                void run(activeAction ?? "de_ai")
                            }
                        >
                            重新生成
                        </Button>
                        <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            className="h-7 rounded-full px-2.5 text-[11px]"
                            onClick={onDismiss}
                        >
                            放弃
                        </Button>
                    </div>
                </div>
            ) : null}

            {preview && !result ? (
                <p className="max-h-24 overflow-y-auto rounded-xl bg-background/60 p-2 text-[11px] leading-5 text-foreground/80">
                    {preview}
                </p>
            ) : null}
        </div>
    );
}

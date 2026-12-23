"use client";

import * as React from "react";
import { Plus, Sparkles, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { updateBook } from "@/lib/api";
import type { BookRead } from "@/lib/api/books";

export interface StyleGuideModalProps {
    book: BookRead;
    open: boolean;
    onClose: () => void;
    onSaved: (book: BookRead) => void;
    onError?: (message: string) => void;
}

interface StyleForm {
    perspective: string;
    tone: string;
    tense: string;
    citationStyle: string;
    formattingRules: string;
    sampleParagraph: string;
    customInstruction: string;
    forbiddenPhrases: string[];
}

function readList(value: unknown): string[] {
    return Array.isArray(value)
        ? value.filter((item): item is string => typeof item === "string")
        : [];
}

function readString(value: unknown): string {
    return typeof value === "string" ? value : "";
}

function toForm(book: BookRead): StyleForm {
    const style = book.style_guide ?? {};
    return {
        perspective: readString(style.pov ?? style.perspective),
        tone: readString(style.tone),
        tense: readString(style.tense),
        citationStyle: readString(style.citation_style),
        formattingRules: readList(style.formatting_rules).join("\n"),
        sampleParagraph: readString(
            style.sample_prose ?? style.sample_paragraph,
        ),
        customInstruction: readString(
            style.custom_instructions ?? style.custom_instruction,
        ),
        forbiddenPhrases: readList(style.forbidden_phrases),
    };
}

export function StyleGuideModal({
    book,
    open,
    onClose,
    onSaved,
    onError,
}: StyleGuideModalProps) {
    const [form, setForm] = React.useState<StyleForm>(() => toForm(book));
    const [phrase, setPhrase] = React.useState("");
    const [saving, setSaving] = React.useState(false);
    const [error, setError] = React.useState<string | null>(null);

    React.useEffect(() => {
        if (open) {
            setForm(toForm(book));
            setPhrase("");
            setError(null);
        }
    }, [book, open]);

    const update = <K extends keyof StyleForm>(key: K, value: StyleForm[K]) =>
        setForm((current) => ({ ...current, [key]: value }));

    const addPhrase = () => {
        const value = phrase.trim();
        if (!value) {
            return;
        }
        setForm((current) =>
            current.forbiddenPhrases.includes(value)
                ? current
                : {
                      ...current,
                      forbiddenPhrases: [...current.forbiddenPhrases, value],
                  },
        );
        setPhrase("");
    };

    const removePhrase = (value: string) =>
        setForm((current) => ({
            ...current,
            forbiddenPhrases: current.forbiddenPhrases.filter(
                (item) => item !== value,
            ),
        }));

    const submit = async (event: React.FormEvent) => {
        event.preventDefault();
        setSaving(true);
        setError(null);
        try {
            const nextStyle: Record<string, unknown> = {
                ...book.style_guide,
                pov: form.perspective.trim(),
                tone: form.tone.trim(),
                tense: form.tense.trim(),
                citation_style: form.citationStyle.trim(),
                formatting_rules: form.formattingRules
                    .split(/\n+/)
                    .map((item) => item.trim())
                    .filter(Boolean),
                sample_prose: form.sampleParagraph.trim(),
                custom_instructions: form.customInstruction.trim(),
                forbidden_phrases: form.forbiddenPhrases,
            };
            delete nextStyle.perspective;
            delete nextStyle.sample_paragraph;
            delete nextStyle.custom_instruction;
            const updated = await updateBook(book.id, {
                style_guide: nextStyle,
            });
            onSaved(updated);
            onClose();
        } catch (err) {
            const message =
                err instanceof Error ? err.message : "保存文风指南失败";
            setError(message);
            onError?.(message);
        } finally {
            setSaving(false);
        }
    };

    if (!open) {
        return null;
    }

    const fieldClass =
        "w-full rounded-xl border border-border/70 bg-background px-3 py-1.5 text-sm outline-none focus:border-primary/50";

    return (
        <div
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm"
            onClick={onClose}
        >
            <form
                role="dialog"
                aria-modal="true"
                aria-label="文风指南"
                onSubmit={submit}
                onClick={(event) => event.stopPropagation()}
                className="max-h-[88vh] w-full max-w-2xl space-y-3 overflow-y-auto rounded-3xl border border-border/70 bg-background p-5 shadow-2xl"
            >
                <div className="flex items-center justify-between">
                    <h2 className="flex items-center gap-1.5 font-display text-lg text-foreground">
                        <Sparkles className="h-4 w-4 text-primary" />
                        文风指南
                    </h2>
                    <button type="button" aria-label="关闭文风指南" onClick={onClose}>
                        <X className="h-4 w-4 text-muted-foreground" />
                    </button>
                </div>
                <p className="text-[11px] leading-5 text-muted-foreground">
                    这些约束会注入每一次 AI 起草、改写与伴写，禁用词将被逐条检查。
                </p>

                <div className="grid gap-2.5 sm:grid-cols-2">
                    <label className="block space-y-1">
                        <span className="text-[11px] font-semibold text-muted-foreground">
                            视角
                        </span>
                        <input
                            aria-label="视角"
                            value={form.perspective}
                            onChange={(event) =>
                                update("perspective", event.target.value)
                            }
                            placeholder="第一人称 / 第三人称限知"
                            className={fieldClass}
                        />
                    </label>
                    <label className="block space-y-1">
                        <span className="text-[11px] font-semibold text-muted-foreground">
                            语气
                        </span>
                        <input
                            aria-label="语气"
                            value={form.tone}
                            onChange={(event) => update("tone", event.target.value)}
                            placeholder="克制、清晰、论证严密"
                            className={fieldClass}
                        />
                    </label>
                    <label className="block space-y-1">
                        <span className="text-[11px] font-semibold text-muted-foreground">
                            时态
                        </span>
                        <input
                            aria-label="时态"
                            value={form.tense}
                            onChange={(event) => update("tense", event.target.value)}
                            placeholder="现在时 / 过去时"
                            className={fieldClass}
                        />
                    </label>
                    <label className="block space-y-1">
                        <span className="text-[11px] font-semibold text-muted-foreground">
                            引用风格
                        </span>
                        <input
                            aria-label="引用风格"
                            value={form.citationStyle}
                            onChange={(event) =>
                                update("citationStyle", event.target.value)
                            }
                            placeholder="脚注 / 作者-年份 / GB-T 7714"
                            className={fieldClass}
                        />
                    </label>
                </div>

                <label className="block space-y-1">
                    <span className="text-[11px] font-semibold text-muted-foreground">
                        排版规则（每行一条）
                    </span>
                    <textarea
                        aria-label="排版规则"
                        value={form.formattingRules}
                        onChange={(event) =>
                            update("formattingRules", event.target.value)
                        }
                        rows={2}
                        className={cn(fieldClass, "resize-none")}
                    />
                </label>

                <div className="space-y-1.5">
                    <span className="text-[11px] font-semibold text-muted-foreground">
                        禁用 AI 高频词
                    </span>
                    <div className="flex gap-1.5">
                        <input
                            aria-label="禁用词"
                            value={phrase}
                            onChange={(event) => setPhrase(event.target.value)}
                            onKeyDown={(event) => {
                                if (event.key === "Enter") {
                                    event.preventDefault();
                                    addPhrase();
                                }
                            }}
                            placeholder="如：总而言之"
                            className={fieldClass}
                        />
                        <Button
                            type="button"
                            variant="outline"
                            className="shrink-0 gap-1 rounded-full"
                            onClick={addPhrase}
                        >
                            <Plus className="h-3 w-3" />
                            添加
                        </Button>
                    </div>
                    <div className="flex flex-wrap gap-1">
                        {form.forbiddenPhrases.length === 0 ? (
                            <span className="text-[11px] text-muted-foreground">
                                暂无禁用词
                            </span>
                        ) : (
                            form.forbiddenPhrases.map((item) => (
                                <span
                                    key={item}
                                    className="inline-flex items-center gap-1 rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-800 dark:text-amber-200"
                                >
                                    {item}
                                    <button
                                        type="button"
                                        aria-label={`移除禁用词 ${item}`}
                                        onClick={() => removePhrase(item)}
                                    >
                                        <X className="h-3 w-3" />
                                    </button>
                                </span>
                            ))
                        )}
                    </div>
                </div>

                <label className="block space-y-1">
                    <span className="text-[11px] font-semibold text-muted-foreground">
                        样例段落（AI 模仿此语感）
                    </span>
                    <textarea
                        aria-label="样例段落"
                        value={form.sampleParagraph}
                        onChange={(event) =>
                            update("sampleParagraph", event.target.value)
                        }
                        rows={3}
                        className={cn(fieldClass, "resize-none")}
                    />
                </label>

                <label className="block space-y-1">
                    <span className="text-[11px] font-semibold text-muted-foreground">
                        自定义指令
                    </span>
                    <textarea
                        aria-label="自定义指令"
                        value={form.customInstruction}
                        onChange={(event) =>
                            update("customInstruction", event.target.value)
                        }
                        rows={2}
                        className={cn(fieldClass, "resize-none")}
                    />
                </label>

                {error ? (
                    <p role="alert" className="text-[11px] text-destructive">
                        {error}
                    </p>
                ) : null}

                <div className="flex justify-end gap-2 pt-1">
                    <Button
                        type="button"
                        variant="outline"
                        className="rounded-full"
                        onClick={onClose}
                    >
                        取消
                    </Button>
                    <Button type="submit" className="rounded-full" disabled={saving}>
                        {saving ? "保存中…" : "保存文风指南"}
                    </Button>
                </div>
            </form>
        </div>
    );
}

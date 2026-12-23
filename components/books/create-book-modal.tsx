"use client";

import * as React from "react";
import { BookPlus, Check, Loader2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
    createBook,
    type BookRead,
    type BookTemplate,
    type BookType,
} from "@/lib/api";
import { BOOK_TYPE_META, bookTypeMeta } from "./book-meta";

interface CreateBookModalProps {
    open: boolean;
    searchSpaceId: number | null;
    templates: BookTemplate[];
    onClose: () => void;
    onCreated: (book: BookRead) => void;
}

interface FormState {
    title: string;
    subtitle: string;
    author: string;
    targetAudience: string;
    targetWordCount: string;
    initializeFromTemplate: boolean;
}

const EMPTY_FORM: FormState = {
    title: "",
    subtitle: "",
    author: "",
    targetAudience: "",
    targetWordCount: "",
    initializeFromTemplate: true,
};

function templateDefaultWords(
    templates: BookTemplate[],
    bookType: BookType,
): number {
    const spec = templates.find((template) => template.key === bookType);
    return spec?.default_target_word_count ?? 50000;
}

export function CreateBookModal({
    open,
    searchSpaceId,
    templates,
    onClose,
    onCreated,
}: CreateBookModalProps) {
    const [selected, setSelected] = React.useState<BookType>("nonfiction");
    const [form, setForm] = React.useState<FormState>(EMPTY_FORM);
    const [submitting, setSubmitting] = React.useState(false);
    const [error, setError] = React.useState<string | null>(null);

    React.useEffect(() => {
        if (!open) {
            return;
        }
        setSelected("nonfiction");
        setForm(EMPTY_FORM);
        setError(null);
        setSubmitting(false);
    }, [open]);

    React.useEffect(() => {
        if (!open) {
            return;
        }
        setForm((current) => ({
            ...current,
            targetWordCount: String(
                templateDefaultWords(templates, selected),
            ),
        }));
    }, [open, selected, templates]);

    React.useEffect(() => {
        if (!open) {
            return;
        }
        const handleKeyDown = (event: KeyboardEvent) => {
            if (event.key === "Escape") {
                onClose();
            }
        };
        window.addEventListener("keydown", handleKeyDown);
        return () => window.removeEventListener("keydown", handleKeyDown);
    }, [open, onClose]);

    if (!open) {
        return null;
    }

    const selectedMeta = bookTypeMeta(selected);

    const handleChange =
        (field: keyof FormState) =>
        (
            event: React.ChangeEvent<
                HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement
            >,
        ) => {
            const target = event.target;
            const value =
                target instanceof HTMLInputElement &&
                target.type === "checkbox"
                    ? target.checked
                    : target.value;
            setForm((current) => ({ ...current, [field]: value }));
        };

    const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
        event.preventDefault();
        if (submitting || searchSpaceId === null) {
            return;
        }
        const title = form.title.trim();
        if (!title) {
            setError("请先填写书名");
            return;
        }
        const words = Number.parseInt(form.targetWordCount, 10);
        if (!Number.isFinite(words) || words <= 0) {
            setError("目标字数必须是正整数");
            return;
        }
        setSubmitting(true);
        setError(null);
        try {
            const created = await createBook({
                search_space_id: searchSpaceId,
                title,
                subtitle: form.subtitle.trim() || null,
                author: form.author.trim() || null,
                book_type: selected,
                target_audience: form.targetAudience.trim() || null,
                target_word_count: words,
                initialize_from_template: form.initializeFromTemplate,
            });
            onCreated(created);
        } catch (err) {
            setError(err instanceof Error ? err.message : "创建书籍失败");
        } finally {
            setSubmitting(false);
        }
    };

    return (
        <div
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm"
            onClick={onClose}
        >
            <div
                role="dialog"
                aria-modal="true"
                aria-label="新建书籍"
                className="flex max-h-[88vh] w-full max-w-2xl flex-col overflow-hidden rounded-3xl border border-border/70 bg-background shadow-2xl"
                onClick={(event) => event.stopPropagation()}
            >
                <div className="flex items-start justify-between gap-3 border-b border-border/70 px-6 py-4">
                    <div>
                        <p className="text-[10px] font-semibold uppercase tracking-[0.2em] text-primary">
                            New Book
                        </p>
                        <h2 className="mt-0.5 flex items-center gap-2 font-display text-xl text-foreground">
                            <BookPlus className="h-5 w-5 text-primary" />
                            新建书籍
                        </h2>
                    </div>
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8 rounded-full"
                        onClick={onClose}
                        aria-label="关闭新建书籍弹窗"
                    >
                        <X className="h-4 w-4" />
                    </Button>
                </div>

                <form
                    onSubmit={handleSubmit}
                    className="flex min-h-0 flex-1 flex-col"
                >
                    <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5">
                        <section className="space-y-2.5">
                            <h3 className="text-xs font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                                选择书型模板
                            </h3>
                            <div className="grid gap-2.5 sm:grid-cols-2">
                                {templates.length === 0 ? (
                                    <p className="rounded-2xl border border-dashed border-border/70 bg-card/50 p-4 text-xs text-muted-foreground">
                                        正在读取模板…
                                    </p>
                                ) : (
                                    templates.map((template) => {
                                        const meta =
                                            BOOK_TYPE_META[template.key] ??
                                            selectedMeta;
                                        const active =
                                            template.key === selected;
                                        return (
                                            <button
                                                key={template.key}
                                                type="button"
                                                aria-pressed={active}
                                                onClick={() =>
                                                    setSelected(template.key)
                                                }
                                                className={cn(
                                                    "flex h-full flex-col items-start gap-2 rounded-2xl border p-3.5 text-left transition",
                                                    active
                                                        ? "border-primary bg-primary/10 shadow-sm"
                                                        : "border-border/70 bg-card/50 hover:border-primary/40 hover:bg-muted/40",
                                                )}
                                            >
                                                <div className="flex w-full items-center justify-between gap-2">
                                                    <span
                                                        className={cn(
                                                            "rounded-full border px-2 py-0.5 text-[11px] font-semibold",
                                                            meta.badgeClass,
                                                        )}
                                                    >
                                                        {template.name}
                                                    </span>
                                                    {active ? (
                                                        <Check className="h-4 w-4 shrink-0 text-primary" />
                                                    ) : null}
                                                </div>
                                                <p className="text-[11px] leading-4 text-muted-foreground">
                                                    {template.description}
                                                </p>
                                                <div className="flex flex-wrap gap-1">
                                                    {(
                                                        template.enabled_entity_types ??
                                                        []
                                                    ).map((entity) => (
                                                        <span
                                                            key={entity}
                                                            className="rounded-full bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground"
                                                        >
                                                            {entity}
                                                        </span>
                                                    ))}
                                                </div>
                                                <p className="text-[10px] text-muted-foreground/80">
                                                    建议目标{" "}
                                                    {template.default_target_word_count.toLocaleString(
                                                        "zh-CN",
                                                    )}{" "}
                                                    字
                                                </p>
                                            </button>
                                        );
                                    })
                                )}
                            </div>
                        </section>

                        <section className="grid gap-3 border-t border-border/60 pt-4 sm:grid-cols-2">
                            <div className="space-y-1.5 sm:col-span-2">
                                <label
                                    htmlFor="book-title"
                                    className="text-xs font-semibold text-muted-foreground"
                                >
                                    书名
                                </label>
                                <input
                                    id="book-title"
                                    value={form.title}
                                    onChange={handleChange("title")}
                                    placeholder="例如：研究方法论"
                                    className="w-full rounded-2xl border border-border/70 bg-background px-3.5 py-2 text-sm outline-none focus:border-primary/60"
                                    required
                                />
                            </div>
                            <div className="space-y-1.5">
                                <label
                                    htmlFor="book-subtitle"
                                    className="text-xs font-semibold text-muted-foreground"
                                >
                                    副标题
                                </label>
                                <input
                                    id="book-subtitle"
                                    value={form.subtitle}
                                    onChange={handleChange("subtitle")}
                                    className="w-full rounded-2xl border border-border/70 bg-background px-3.5 py-2 text-sm outline-none focus:border-primary/60"
                                />
                            </div>
                            <div className="space-y-1.5">
                                <label
                                    htmlFor="book-author"
                                    className="text-xs font-semibold text-muted-foreground"
                                >
                                    作者署名
                                </label>
                                <input
                                    id="book-author"
                                    value={form.author}
                                    onChange={handleChange("author")}
                                    className="w-full rounded-2xl border border-border/70 bg-background px-3.5 py-2 text-sm outline-none focus:border-primary/60"
                                />
                            </div>
                            <div className="space-y-1.5">
                                <label
                                    htmlFor="book-target-audience"
                                    className="text-xs font-semibold text-muted-foreground"
                                >
                                    目标读者
                                </label>
                                <input
                                    id="book-target-audience"
                                    value={form.targetAudience}
                                    onChange={handleChange("targetAudience")}
                                    placeholder="例如：研究生 / 工程师"
                                    className="w-full rounded-2xl border border-border/70 bg-background px-3.5 py-2 text-sm outline-none focus:border-primary/60"
                                />
                            </div>
                            <div className="space-y-1.5">
                                <label
                                    htmlFor="book-target-words"
                                    className="text-xs font-semibold text-muted-foreground"
                                >
                                    目标字数
                                </label>
                                <input
                                    id="book-target-words"
                                    type="number"
                                    min={1000}
                                    step={1000}
                                    value={form.targetWordCount}
                                    onChange={handleChange("targetWordCount")}
                                    className="w-full rounded-2xl border border-border/70 bg-background px-3.5 py-2 text-sm outline-none focus:border-primary/60"
                                />
                            </div>
                            <label className="flex items-center gap-2 rounded-2xl border border-border/70 bg-card/50 px-3.5 py-2.5 text-sm sm:col-span-2">
                                <input
                                    type="checkbox"
                                    checked={form.initializeFromTemplate}
                                    onChange={handleChange(
                                        "initializeFromTemplate",
                                    )}
                                    className="h-4 w-4 rounded border-border"
                                />
                                使用模板初始化初始章节大纲
                            </label>
                        </section>

                        {error ? (
                            <p
                                role="alert"
                                className="rounded-2xl border border-destructive/30 bg-destructive/10 px-3.5 py-2 text-xs text-destructive"
                            >
                                {error}
                            </p>
                        ) : null}
                    </div>

                    <div className="flex items-center justify-between gap-2 border-t border-border/70 px-6 py-3">
                        <p className="text-[11px] text-muted-foreground">
                            已选：{selectedMeta.label} · 建议{" "}
                            {templateDefaultWords(
                                templates,
                                selected,
                            ).toLocaleString("zh-CN")}{" "}
                            字
                        </p>
                        <div className="flex items-center gap-2">
                            <Button
                                type="button"
                                variant="outline"
                                className="rounded-full"
                                onClick={onClose}
                            >
                                取消
                            </Button>
                            <Button
                                type="submit"
                                className="rounded-full"
                                disabled={submitting || searchSpaceId === null}
                            >
                                {submitting ? (
                                    <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                                ) : null}
                                创建书籍
                            </Button>
                        </div>
                    </div>
                </form>
            </div>
        </div>
    );
}

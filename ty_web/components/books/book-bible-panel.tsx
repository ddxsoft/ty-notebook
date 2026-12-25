"use client";

import * as React from "react";
import {
    Check,
    Clock,
    GitBranch,
    List,
    Loader2,
    Maximize2,
    Pencil,
    Plus,
    Search,
    Settings2,
    Sparkles,
    Trash2,
    X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { BookBibleGraph } from "./book-bible-graph";
import { BookBibleTimeline } from "./book-bible-timeline";
import {
    createBookEntity,
    deleteBookEntity,
    getBookEntities,
    getBookMergedGlossary,
    updateBook,
    updateBookEntity,
} from "@/lib/api";
import type {
    BookEntityRead,
    BookRead,
    EntityType,
    MergedGlossaryTerm,
} from "@/lib/api/books";
import {
    ENTITY_TYPE_META,
    ENTITY_TYPE_ORDER,
    enabledEntityTypes,
    entityTypeMeta,
} from "./book-meta";

export interface BookBiblePanelProps {
    book: BookRead;
    onBookUpdated: (book: BookRead) => void;
    onOpenStyleGuide: () => void;
    onError?: (message: string) => void;
}

interface EntityDraft {
    name: string;
    aliases: string;
    summary: string;
    isAlwaysInject: boolean;
    attributes: Record<string, string>;
}

const EMPTY_DRAFT: EntityDraft = {
    name: "",
    aliases: "",
    summary: "",
    isAlwaysInject: false,
    attributes: {},
};

function splitAliases(value: string): string[] {
    return value
        .split(/[,，、\n]/)
        .map((item) => item.trim())
        .filter(Boolean);
}

function attributeList(value: string): string[] {
    return value
        .split(/[,，、\n]/)
        .map((item) => item.trim())
        .filter(Boolean);
}

function toAttributes(
    entityType: EntityType,
    values: Record<string, string>,
): Record<string, unknown> {
    const meta = ENTITY_TYPE_META[entityType];
    const result: Record<string, unknown> = {};
    for (const field of meta.fields) {
        const raw = (values[field.key] ?? "").trim();
        if (!raw) {
            continue;
        }
        result[field.key] = field.list ? attributeList(raw) : raw;
    }
    return result;
}

function fromEntity(entity: BookEntityRead): EntityDraft {
    const attributes: Record<string, string> = {};
    const meta = entityTypeMeta(entity.entity_type);
    for (const field of meta.fields) {
        const value = entity.attributes?.[field.key];
        if (value == null) {
            continue;
        }
        attributes[field.key] = Array.isArray(value)
            ? value.join("、")
            : String(value);
    }
    return {
        name: entity.name,
        aliases: (entity.aliases ?? []).join("、"),
        summary: entity.summary ?? "",
        isAlwaysInject: entity.is_always_inject,
        attributes,
    };
}

export function BookBiblePanel({
    book,
    onBookUpdated,
    onOpenStyleGuide,
    onError,
}: BookBiblePanelProps) {
    const [enabledTypes, setEnabledTypes] = React.useState<EntityType[]>(() =>
        enabledEntityTypes(book),
    );
    const [activeType, setActiveType] = React.useState<EntityType>(
        enabledTypes[0] ?? "glossary",
    );
    const [entities, setEntities] = React.useState<BookEntityRead[]>([]);
    const [glossary, setGlossary] = React.useState<MergedGlossaryTerm[]>([]);
    const [loading, setLoading] = React.useState(true);
    const [busy, setBusy] = React.useState(false);
    const [query, setQuery] = React.useState("");
    const [dimensionsOpen, setDimensionsOpen] = React.useState(false);
    const [viewMode, setViewMode] = React.useState<
        "list" | "graph" | "timeline"
    >("list");
    const [expandedOpen, setExpandedOpen] = React.useState(false);
    const [editorOpen, setEditorOpen] = React.useState(false);
    const [editingId, setEditingId] = React.useState<number | null>(null);
    const [draft, setDraft] = React.useState<EntityDraft>(EMPTY_DRAFT);
    const [error, setError] = React.useState<string | null>(null);

    const report = React.useCallback(
        (message: string) => {
            setError(message);
            onError?.(message);
        },
        [onError],
    );

    React.useEffect(() => {
        setEnabledTypes(enabledEntityTypes(book));
    }, [book]);

    React.useEffect(() => {
        if (!enabledTypes.includes(activeType)) {
            setActiveType(enabledTypes[0] ?? "glossary");
        }
    }, [activeType, enabledTypes]);

    const reload = React.useCallback(async () => {
        setLoading(true);
        try {
            const [nextEntities, nextGlossary] = await Promise.all([
                getBookEntities(book.id),
                getBookMergedGlossary(book.id).catch(() => []),
            ]);
            setEntities(nextEntities);
            setGlossary(nextGlossary);
            setError(null);
        } catch (err) {
            setError(err instanceof Error ? err.message : "无法读取真相库");
        } finally {
            setLoading(false);
        }
    }, [book.id]);

    React.useEffect(() => {
        void reload();
    }, [reload]);

    const filtered = React.useMemo(() => {
        const needle = query.trim().toLowerCase();
        return entities.filter((entity) => {
            if (entity.entity_type !== activeType) {
                return false;
            }
            if (!needle) {
                return true;
            }
            const haystack = [
                entity.name,
                entity.summary,
                ...(entity.aliases ?? []),
            ]
                .join(" ")
                .toLowerCase();
            return haystack.includes(needle);
        });
    }, [activeType, entities, query]);

    const spaceTerms = React.useMemo(
        () => glossary.filter((term) => term.scope === "space"),
        [glossary],
    );
    const bookTerms = React.useMemo(
        () => glossary.filter((term) => term.scope === "book"),
        [glossary],
    );

    const openCreate = React.useCallback(() => {
        setEditingId(null);
        setDraft(EMPTY_DRAFT);
        setEditorOpen(true);
    }, []);

    const openEdit = React.useCallback((entity: BookEntityRead) => {
        setEditingId(entity.id);
        setDraft(fromEntity(entity));
        setEditorOpen(true);
    }, []);

    const submitEntity = React.useCallback(async () => {
        const name = draft.name.trim();
        if (!name) {
            report("实体名称不能为空");
            return;
        }
        setBusy(true);
        try {
            const payload = {
                entity_type: activeType,
                name,
                aliases: splitAliases(draft.aliases),
                summary: draft.summary.trim(),
                attributes: toAttributes(activeType, draft.attributes),
                is_always_inject: draft.isAlwaysInject,
            };
            if (editingId == null) {
                await createBookEntity(book.id, payload);
            } else {
                await updateBookEntity(book.id, editingId, payload);
            }
            setEditorOpen(false);
            await reload();
        } catch (err) {
            report(err instanceof Error ? err.message : "保存设定卡失败");
        } finally {
            setBusy(false);
        }
    }, [activeType, book.id, draft, editingId, reload, report]);

    const removeEntity = React.useCallback(
        async (entity: BookEntityRead) => {
            setBusy(true);
            try {
                await deleteBookEntity(book.id, entity.id);
                await reload();
            } catch (err) {
                report(err instanceof Error ? err.message : "删除设定卡失败");
            } finally {
                setBusy(false);
            }
        },
        [book.id, reload, report],
    );

    const toggleDimension = React.useCallback(
        async (entityType: EntityType) => {
            const next = enabledTypes.includes(entityType)
                ? enabledTypes.filter((item) => item !== entityType)
                : [...enabledTypes, entityType];
            if (next.length === 0) {
                report("至少需要保留一个真相库维度");
                return;
            }
            const ordered = ENTITY_TYPE_ORDER.filter((item) => next.includes(item));
            setEnabledTypes(ordered);
            setBusy(true);
            try {
                const updated = await updateBook(book.id, {
                    style_guide: {
                        ...book.style_guide,
                        enabled_entity_types: ordered,
                    },
                });
                onBookUpdated(updated);
            } catch (err) {
                setEnabledTypes(enabledEntityTypes(book));
                report(err instanceof Error ? err.message : "更新真相库维度失败");
            } finally {
                setBusy(false);
            }
        },
        [book, enabledTypes, onBookUpdated, report],
    );

    const overrideSpaceTerm = React.useCallback(
        async (term: MergedGlossaryTerm) => {
            setBusy(true);
            try {
                await createBookEntity(book.id, {
                    entity_type: "glossary",
                    name: term.source_term,
                    summary: term.notes ?? "",
                    attributes: {
                        target_term: term.target_term,
                    },
                });
                await reload();
            } catch (err) {
                report(err instanceof Error ? err.message : "创建本书术语失败");
            } finally {
                setBusy(false);
            }
        },
        [book.id, reload, report],
    );

    const activeMeta = entityTypeMeta(activeType);

    return (
        <div className="flex min-h-0 flex-1 flex-col gap-2" data-testid="book-bible-panel">
            <div
                role="tablist"
                aria-label="真相库视图切换"
                className="flex items-center gap-1 rounded-full border border-border/60 bg-background/60 p-0.5 text-[11px]"
            >
                {(
                    [
                        { id: "list", label: "列表", icon: List },
                        { id: "graph", label: "关系图", icon: GitBranch },
                        { id: "timeline", label: "时间轴", icon: Clock },
                    ] as const
                ).map((item) => {
                    const Icon = item.icon;
                    return (
                        <button
                            key={item.id}
                            type="button"
                            role="tab"
                            aria-selected={viewMode === item.id}
                            onClick={() => setViewMode(item.id)}
                            className={cn(
                                "flex flex-1 items-center justify-center gap-1 rounded-full py-1 font-medium transition",
                                viewMode === item.id
                                    ? "bg-primary text-primary-foreground shadow-sm"
                                    : "text-muted-foreground hover:text-foreground",
                            )}
                        >
                            <Icon className="h-3 w-3" />
                            {item.label}
                        </button>
                    );
                })}
                {viewMode !== "list" && (
                    <button
                        type="button"
                        aria-label="展开大视图"
                        title="展开宽屏大视图"
                        onClick={() => setExpandedOpen(true)}
                        className="inline-flex h-6 w-6 items-center justify-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground"
                    >
                        <Maximize2 className="h-3 w-3" />
                    </button>
                )}
            </div>

            {viewMode === "graph" ? (
                <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
                    <BookBibleGraph
                        bookId={book.id}
                        bookType={book.book_type}
                        entities={entities}
                        onEntitiesChanged={() => void reload()}
                        onError={report}
                    />
                </div>
            ) : viewMode === "timeline" ? (
                <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
                    <BookBibleTimeline
                        bookId={book.id}
                        bookType={book.book_type}
                        entities={entities}
                        onEntitiesChanged={() => void reload()}
                        onError={report}
                    />
                </div>
            ) : (
                <>
            <div className="flex flex-wrap items-center gap-1.5">
                <div className="flex flex-wrap gap-1">
                    {enabledTypes.map((entityType) => {
                        const meta = ENTITY_TYPE_META[entityType];
                        const active = entityType === activeType;
                        return (
                            <button
                                key={entityType}
                                type="button"
                                aria-pressed={active}
                                onClick={() => setActiveType(entityType)}
                                className={cn(
                                    "rounded-full border px-2.5 py-1 text-[11px] transition",
                                    active
                                        ? "border-primary/40 bg-primary/10 font-semibold text-primary"
                                        : "border-border/60 bg-card/40 text-muted-foreground hover:border-primary/30",
                                )}
                            >
                                {meta.label}
                            </button>
                        );
                    })}
                </div>
                <button
                    type="button"
                    aria-label="自定义维度"
                    title="自定义维度"
                    onClick={() => setDimensionsOpen(true)}
                    className="ml-auto rounded-full border border-border/60 bg-card/40 p-1.5 text-muted-foreground transition hover:border-primary/40 hover:text-primary"
                >
                    <Settings2 className="h-3.5 w-3.5" />
                </button>
            </div>

            <div className="flex items-center gap-1.5">
                <div className="relative flex min-w-0 flex-1 items-center">
                    <Search className="pointer-events-none absolute left-2 h-3.5 w-3.5 text-muted-foreground" />
                    <input
                        value={query}
                        onChange={(event) => setQuery(event.target.value)}
                        aria-label="搜索真相库"
                        placeholder={`搜索${activeMeta.label}`}
                        className="w-full rounded-full border border-border/60 bg-background/70 py-1 pl-7 pr-3 text-[12px] outline-none focus:border-primary/40"
                    />
                </div>
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-7 shrink-0 gap-1 rounded-full px-2 text-[11px]"
                    onClick={onOpenStyleGuide}
                >
                    <Sparkles className="h-3 w-3" />
                    文风指南
                </Button>
                <Button
                    type="button"
                    size="sm"
                    className="h-7 shrink-0 gap-1 rounded-full px-2 text-[11px]"
                    onClick={openCreate}
                >
                    <Plus className="h-3 w-3" />
                    新增实体
                </Button>
            </div>

            {error ? (
                <p role="alert" className="rounded-xl bg-destructive/10 px-2 py-1 text-[11px] text-destructive">
                    {error}
                </p>
            ) : null}

            <div className="min-h-0 flex-1 space-y-1.5 overflow-y-auto pr-0.5">
                {loading ? (
                    <p className="flex items-center gap-1.5 px-1 py-2 text-[11px] text-muted-foreground">
                        <Loader2 className="h-3 w-3 animate-spin" />
                        正在读取真相库…
                    </p>
                ) : filtered.length === 0 ? (
                    <p className="px-1 py-2 text-[11px] text-muted-foreground">
                        还没有{activeMeta.label}。{activeMeta.hint}。
                    </p>
                ) : (
                    filtered.map((entity) => {
                        const meta = entityTypeMeta(entity.entity_type);
                        const targetTerm =
                            typeof entity.attributes?.target_term === "string"
                                ? entity.attributes.target_term
                                : null;
                        return (
                            <div
                                key={entity.id}
                                className="rounded-xl border border-border/60 bg-card/40 px-2.5 py-1.5"
                            >
                                <div className="flex items-start gap-1.5">
                                    <div className="min-w-0 flex-1">
                                        <div className="flex flex-wrap items-center gap-1">
                                            <span className="truncate text-[12px] font-semibold text-foreground">
                                                {entity.name}
                                            </span>
                                            {entity.is_always_inject ? (
                                                <span className="rounded-full border border-primary/40 bg-primary/10 px-1.5 py-0 text-[9px] text-primary">
                                                    强制注入
                                                </span>
                                            ) : null}
                                            {targetTerm ? (
                                                <span className="text-[10px] text-muted-foreground">
                                                    → {targetTerm}
                                                </span>
                                            ) : null}
                                        </div>
                                        {entity.summary ? (
                                            <p className="mt-0.5 line-clamp-2 text-[10px] leading-4 text-muted-foreground">
                                                {entity.summary}
                                            </p>
                                        ) : null}
                                        {(entity.aliases ?? []).length > 0 ? (
                                            <p className="mt-0.5 truncate text-[10px] text-muted-foreground/80">
                                                别名：{(entity.aliases ?? []).join("、")}
                                            </p>
                                        ) : null}
                                        <span className="sr-only">{meta.label}</span>
                                    </div>
                                    <button
                                        type="button"
                                        aria-label={`编辑 ${entity.name}`}
                                        onClick={() => openEdit(entity)}
                                        className="rounded-full p-1 text-muted-foreground transition hover:text-primary"
                                    >
                                        <Pencil className="h-3 w-3" />
                                    </button>
                                    <button
                                        type="button"
                                        aria-label={`删除 ${entity.name}`}
                                        disabled={busy}
                                        onClick={() => void removeEntity(entity)}
                                        className="rounded-full p-1 text-muted-foreground transition hover:text-destructive"
                                    >
                                        <Trash2 className="h-3 w-3" />
                                    </button>
                                </div>
                            </div>
                        );
                    })
                )}

                {activeType === "glossary" ? (
                    <div className="mt-2 space-y-1.5 border-t border-border/60 pt-2">
                        <p className="px-1 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                            空间继承术语（reader_glossary_terms）
                        </p>
                        {spaceTerms.length === 0 ? (
                            <p className="px-1 text-[10px] text-muted-foreground">
                                当前空间没有全局术语。
                            </p>
                        ) : (
                            spaceTerms.map((term) => (
                                <div
                                    key={`space-${term.source_term}`}
                                    className="flex items-center gap-1.5 rounded-xl border border-dashed border-border/60 px-2.5 py-1"
                                >
                                    <div className="min-w-0 flex-1">
                                        <p className="truncate text-[11px] text-foreground">
                                            {term.source_term} → {term.target_term}
                                        </p>
                                        <p className="text-[9px] text-muted-foreground">
                                            空间继承
                                        </p>
                                    </div>
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant="ghost"
                                        className="h-6 rounded-full px-2 text-[10px]"
                                        aria-label={`本书覆盖 ${term.source_term}`}
                                        onClick={() => void overrideSpaceTerm(term)}
                                    >
                                        本书覆盖
                                    </Button>
                                </div>
                            ))
                        )}
                        {bookTerms.some((term) => term.overrides_space) ? (
                            <p className="px-1 text-[10px] text-primary">
                                <Check className="mr-1 inline h-3 w-3" />
                                已在本书覆盖部分空间术语。
                            </p>
                        ) : null}
                    </div>
                ) : null}
            </div>

            {dimensionsOpen ? (
                <div
                    className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm"
                    onClick={() => setDimensionsOpen(false)}
                >
                    <div
                        role="dialog"
                        aria-modal="true"
                        aria-label="自定义真相库维度"
                        onClick={(event) => event.stopPropagation()}
                        className="w-full max-w-md space-y-3 rounded-3xl border border-border/70 bg-background p-5 shadow-2xl"
                    >
                        <div className="flex items-center justify-between">
                            <h2 className="font-display text-base text-foreground">
                                自定义真相库维度
                            </h2>
                            <button
                                type="button"
                                aria-label="关闭维度设置"
                                onClick={() => setDimensionsOpen(false)}
                            >
                                <X className="h-4 w-4 text-muted-foreground" />
                            </button>
                        </div>
                        <p className="text-[11px] leading-5 text-muted-foreground">
                            非虚构书也可以开启人物与时间线，用于叙事型科普或案例故事。
                        </p>
                        <div className="grid grid-cols-2 gap-1.5">
                            {ENTITY_TYPE_ORDER.map((entityType) => {
                                const meta = ENTITY_TYPE_META[entityType];
                                const on = enabledTypes.includes(entityType);
                                return (
                                    <button
                                        key={entityType}
                                        type="button"
                                        aria-pressed={on}
                                        disabled={busy}
                                        onClick={() => void toggleDimension(entityType)}
                                        className={cn(
                                            "flex items-center justify-between rounded-xl border px-2.5 py-1.5 text-[11px] transition",
                                            on
                                                ? "border-primary/40 bg-primary/10 text-primary"
                                                : "border-border/60 bg-card/40 text-muted-foreground",
                                        )}
                                    >
                                        {meta.label}
                                        {on ? <Check className="h-3 w-3" /> : null}
                                    </button>
                                );
                            })}
                        </div>
                    </div>
                </div>
            ) : null}

            {editorOpen ? (
                <div
                    className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm"
                    onClick={() => setEditorOpen(false)}
                >
                    <form
                        role="dialog"
                        aria-modal="true"
                        aria-label={editingId == null ? "新增实体" : "编辑实体"}
                        onClick={(event) => event.stopPropagation()}
                        onSubmit={(event) => {
                            event.preventDefault();
                            void submitEntity();
                        }}
                        className="max-h-[85vh] w-full max-w-lg space-y-2.5 overflow-y-auto rounded-3xl border border-border/70 bg-background p-5 shadow-2xl"
                    >
                        <div className="flex items-center justify-between">
                            <h2 className="font-display text-base text-foreground">
                                {editingId == null ? "新增" : "编辑"}
                                {activeMeta.label}
                            </h2>
                            <button
                                type="button"
                                aria-label="关闭实体编辑"
                                onClick={() => setEditorOpen(false)}
                            >
                                <X className="h-4 w-4 text-muted-foreground" />
                            </button>
                        </div>
                        <label className="block space-y-1">
                            <span className="text-[11px] font-semibold text-muted-foreground">
                                名称
                            </span>
                            <input
                                aria-label="实体名称"
                                value={draft.name}
                                onChange={(event) =>
                                    setDraft((current) => ({
                                        ...current,
                                        name: event.target.value,
                                    }))
                                }
                                className="w-full rounded-xl border border-border/70 bg-background px-3 py-1.5 text-sm"
                            />
                        </label>
                        <label className="block space-y-1">
                            <span className="text-[11px] font-semibold text-muted-foreground">
                                别名（逗号分隔）
                            </span>
                            <input
                                aria-label="别名"
                                value={draft.aliases}
                                onChange={(event) =>
                                    setDraft((current) => ({
                                        ...current,
                                        aliases: event.target.value,
                                    }))
                                }
                                className="w-full rounded-xl border border-border/70 bg-background px-3 py-1.5 text-sm"
                            />
                        </label>
                        {activeMeta.fields.map((field) => (
                            <label key={field.key} className="block space-y-1">
                                <span className="text-[11px] font-semibold text-muted-foreground">
                                    {field.label}
                                </span>
                                {field.multiline ? (
                                    <textarea
                                        aria-label={field.label}
                                        value={draft.attributes[field.key] ?? ""}
                                        onChange={(event) =>
                                            setDraft((current) => ({
                                                ...current,
                                                attributes: {
                                                    ...current.attributes,
                                                    [field.key]: event.target.value,
                                                },
                                            }))
                                        }
                                        rows={2}
                                        className="w-full resize-none rounded-xl border border-border/70 bg-background px-3 py-1.5 text-sm"
                                    />
                                ) : (
                                    <input
                                        aria-label={field.label}
                                        placeholder={field.placeholder}
                                        value={draft.attributes[field.key] ?? ""}
                                        onChange={(event) =>
                                            setDraft((current) => ({
                                                ...current,
                                                attributes: {
                                                    ...current.attributes,
                                                    [field.key]: event.target.value,
                                                },
                                            }))
                                        }
                                        className="w-full rounded-xl border border-border/70 bg-background px-3 py-1.5 text-sm"
                                    />
                                )}
                            </label>
                        ))}
                        <label className="block space-y-1">
                            <span className="text-[11px] font-semibold text-muted-foreground">
                                摘要
                            </span>
                            <textarea
                                aria-label="实体摘要"
                                value={draft.summary}
                                onChange={(event) =>
                                    setDraft((current) => ({
                                        ...current,
                                        summary: event.target.value,
                                    }))
                                }
                                rows={2}
                                className="w-full resize-none rounded-xl border border-border/70 bg-background px-3 py-1.5 text-sm"
                            />
                        </label>
                        <label className="flex items-center gap-2 text-[11px] text-foreground">
                            <input
                                type="checkbox"
                                aria-label="强制注入"
                                checked={draft.isAlwaysInject}
                                onChange={(event) =>
                                    setDraft((current) => ({
                                        ...current,
                                        isAlwaysInject: event.target.checked,
                                    }))
                                }
                            />
                            每章强制注入（核心主干设定）
                        </label>
                        <div className="flex justify-end gap-2 pt-1">
                            <Button
                                type="button"
                                variant="outline"
                                className="rounded-full"
                                onClick={() => setEditorOpen(false)}
                            >
                                取消
                            </Button>
                            <Button
                                type="submit"
                                className="rounded-full"
                                disabled={busy}
                            >
                                {busy ? "保存中…" : "保存"}
                            </Button>
                        </div>
                    </form>
                </div>
            ) : null}
                </>
            )}

            {expandedOpen && viewMode !== "list" && (
                <div
                    className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-6 backdrop-blur-[1px]"
                    role="dialog"
                    aria-modal="true"
                    aria-label="真相库宽屏视图"
                >
                    <div className="flex max-h-[88vh] w-full max-w-4xl flex-col rounded-2xl border border-border/80 bg-card p-5 shadow-2xl">
                        <div className="mb-3 flex items-center justify-between">
                            <h3 className="font-display text-base font-semibold text-foreground">
                                {book.title} ·{" "}
                                {viewMode === "graph"
                                    ? "真相库关系图谱"
                                    : "真相库时间线"}
                            </h3>
                            <button
                                type="button"
                                aria-label="关闭宽屏视图"
                                onClick={() => setExpandedOpen(false)}
                                className="inline-flex h-7 w-7 items-center justify-center rounded-full text-muted-foreground hover:bg-muted"
                            >
                                <X className="h-4 w-4" />
                            </button>
                        </div>
                        <div className="min-h-0 flex-1 overflow-y-auto">
                            {viewMode === "graph" ? (
                                <BookBibleGraph
                                    bookId={book.id}
                                    bookType={book.book_type}
                                    entities={entities}
                                    expanded={true}
                                    onEntitiesChanged={() => void reload()}
                                    onError={report}
                                />
                            ) : (
                                <BookBibleTimeline
                                    bookId={book.id}
                                    bookType={book.book_type}
                                    entities={entities}
                                    onEntitiesChanged={() => void reload()}
                                    onError={report}
                                />
                            )}
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
}
